"""Routing eval: upstream OpenPoke vs this fork, same worlds, same model.

    python evals/run.py                                          # mock models: no network, no cost
    python evals/run.py --live anthropic:claude-haiku-5-5        # one real model for both arms
    python evals/run.py --live anthropic:claude-haiku-5-5 --replay   # recorded responses, no key

Live runs read ANTHROPIC_API_KEY / OPENROUTER_API_KEY from the environment or
the repo's .env, cap real requests per arm (--max-requests), and record every
response under evals/results/live/<model>/ so a replay needs no key.

The upstream arm is a git worktree pinned at BASELINE_SHA under .arms/, so the
baseline is the literal upstream code, not a flag inside the fork.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE_SHA = "5b5f635935a64ab37884c025d70abb0ed731c094"
ARMS = ROOT / ".arms"
RESULTS = ROOT / "evals" / "results"


def ensure_upstream() -> Path:
    path = ARMS / "upstream"
    if not path.exists():
        subprocess.run(["git", "-C", str(ROOT), "worktree", "add", "--detach", str(path), BASELINE_SHA],
                       check=True, capture_output=True)
    head = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(path), "status", "--porcelain", "--untracked-files=no"],
                           check=True, capture_output=True, text=True).stdout.strip()
    if head != BASELINE_SHA or dirty:
        sys.exit(f"{path} must be a clean checkout of {BASELINE_SHA} (HEAD {head}, dirty={bool(dirty)})")
    return path


# USD per million tokens (input, output, cache read, cache write), OpenRouter listing 2026-12-02
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-sonnet-4-6": (3.0, 15.0, 0.30, 3.75),
}


def _dotenv_keys() -> dict:
    keys = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY") and value.strip():
                keys[name.strip()] = value.strip().strip("'\"")
    return keys


def run_arm(arm: str, root: Path, args, out: Path, cassette: Path = None) -> None:
    cmd = [sys.executable, str(ROOT / "evals" / "driver.py"), "--arm", arm, "--arm-root", str(root),
           "--sizes", args.sizes, "--conditions", args.conditions, "--policies", args.policies, "--out", str(out),
           "--cases", args.cases] + (["--e2e"] if args.e2e else [])
    env = dict(os.environ)
    if arm == "fork":  # fork settings for an ablation, e.g. OPENPOKE_AGENT_OWNER_CHECK=0
        env.update(dict(kv.split("=", 1) for kv in args.fork_env.split(",") if kv))
    if args.live:
        cmd += ["--live", args.live, "--cassette", str(cassette), "--max-requests", str(args.max_requests),
                "--min-interval", str(args.min_interval), "--repeats", str(args.repeats)]
        if args.replay:
            cmd.append("--replay-only")
        for name, value in _dotenv_keys().items():
            env.setdefault(name, value)
    subprocess.run(cmd, check=True, env=env)


HARMFUL = {"wrong_reuse", "false_create", "split_identity"}


def mcnemar_p(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value for b vs c discordant pairs."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def summarize_live(rows: list, model: str) -> str:
    by_key = defaultdict(dict)
    for r in rows:
        by_key[(r["repeat"], r["n_agents"], r["condition"], r["case"])][r["arm"]] = r
    pairs = [v for v in by_key.values() if "upstream" in v and "fork" in v]
    lines = [f"Model: {model}. Paired cases (same world, case and repeat on both arms): {len(pairs)}.", "",
             "Harmful = sent to the wrong agent or created a duplicate (wrong_reuse, false_create, "
             "split_identity); a confirmation or clarifying question is a miss but not harmful.", "",
             "| history | agents | upstream correct | fork correct | only upstream right | only fork right "
             "| McNemar p | upstream harmful | fork harmful | upstream misses | fork misses |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    cells = defaultdict(list)
    for pair in pairs:
        u = pair["upstream"]
        cells[(u["condition"], u["n_agents"])].append(pair)
        cells[("all", "all")].append(pair)
    for (condition, n), group in sorted(cells.items(), key=lambda kv: (kv[0][0] == "all", str(kv[0]))):
        up = [p["upstream"]["outcome"] == "correct" for p in group]
        fk = [p["fork"]["outcome"] == "correct" for p in group]
        b = sum(u and not f for u, f in zip(up, fk))
        c = sum(f and not u for u, f in zip(up, fk))
        miss = lambda arm: ", ".join(f"{k} {v}" for k, v in sorted(Counter(
            p[arm]["outcome"] for p in group if p[arm]["outcome"] != "correct").items())) or "-"
        harm = lambda arm: sum(p[arm]["outcome"] in HARMFUL for p in group)
        lines.append(f"| {condition} | {n} | {sum(up)}/{len(up)} | {sum(fk)}/{len(fk)} | {b} | {c} | "
                     f"{mcnemar_p(b, c):.3f} | {harm('upstream')} | {harm('fork')} | {miss('upstream')} | {miss('fork')} |")
    price = PRICES.get(model.split("/")[-1].replace(".", "-"))
    lines += ["", "| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |",
              "|---|---|---|---|---|"]
    for arm in ("upstream", "fork"):
        for n in sorted({r["n_agents"] for r in rows}):
            rs = [r for r in rows if r["arm"] == arm and r["n_agents"] == n]
            if not rs:
                continue
            calls = sum(r["ia_calls"] for r in rs) / len(rs)
            tokens = sum(r["usage"].get("input_tokens", 0) + r["usage"].get("cache_read_input_tokens", 0)
                         + r["usage"].get("cache_creation_input_tokens", 0) for r in rs) / len(rs)
            cost = "-"
            if price:
                usd = sum(r["usage"].get("input_tokens", 0) * price[0] + r["usage"].get("output_tokens", 0) * price[1]
                          + r["usage"].get("cache_read_input_tokens", 0) * price[2]
                          + r["usage"].get("cache_creation_input_tokens", 0) * price[3] for r in rs) / 1e6
                cost = f"{100 * usd / len(rs):.3f}"
            lines.append(f"| {arm} | {n} | {calls:.2f} | {tokens:,.0f} | {cost} |")
    return "\n".join(lines)


def summarize_e2e(rows: list) -> str:
    """Task actually done (reminder changed, exact draft sent), for cases with an end-to-end action."""
    cells = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r.get("e2e") is not None:
            cells[(r["policy"], r["condition"], r["n_agents"])][r["arm"]].append(r["e2e"]["done"])
    if not cells:
        return ""
    lines = ["", "End to end: the dispatched agent ran with real tools; did the reminder actually change, "
             "or the exact draft get sent?", "",
             "| model | history | agents | upstream done | fork done |", "|---|---|---|---|---|"]
    for (policy, condition, n), arms in sorted(cells.items(), key=lambda kv: (kv[0][0] != "oracle", kv[0])):
        done = lambda arm: f"{sum(arms[arm])}/{len(arms[arm])}" if arms.get(arm) else "-"
        lines.append(f"| {policy} | {condition} | {n} | {done('upstream')} | {done('fork')} |")
    return "\n".join(lines)


def summarize(rows: list) -> str:
    cells = defaultdict(list)
    for r in rows:
        cells[(r["policy"], r["condition"], r["n_agents"], r["arm"])].append(r)
    policies = sorted({r["policy"] for r in rows}, key=lambda p: (p != "oracle", p))
    sizes = sorted({r["n_agents"] for r in rows})
    lines = ["| model | history | agents | upstream correct | fork correct | upstream misses |",
             "|---|---|---|---|---|---|"]
    for policy in policies:
        for condition in ("in_window", "summarized"):
            for n in sizes:
                up, fk = cells.get((policy, condition, n, "upstream"), []), cells.get((policy, condition, n, "fork"), [])
                if not up and not fk:
                    continue
                score = lambda rs: f"{sum(r['outcome'] == 'correct' for r in rs)}/{len(rs)}" if rs else "-"
                misses = Counter(r["outcome"] for r in up if r["outcome"] != "correct")
                lines.append(f"| {policy} | {condition} | {n} | {score(up)} | {score(fk)} | "
                             f"{', '.join(f'{k} {v}' for k, v in sorted(misses.items())) or '-'} |")
    sizes_line = ["", "| agents | upstream first-call chars | fork first-call chars |", "|---|---|---|"]
    for n in sizes:
        med = lambda arm: sorted(r["first_call_chars"] for r in rows if r["arm"] == arm and r["n_agents"] == n
                                 and r["condition"] == "summarized")
        up, fk = med("upstream"), med("fork")
        sizes_line.append(f"| {n} | {up[len(up) // 2] if up else '-'} | {fk[len(fk) // 2] if fk else '-'} |")
    return "\n".join(lines + sizes_line)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", default="10,200,1000")
    parser.add_argument("--conditions", default="in_window,summarized")
    parser.add_argument("--policies", default="oracle,name_match,history_copier,most_recent,always_new")
    parser.add_argument("--live", default="", help="provider:model, e.g. anthropic:claude-haiku-5-5")
    parser.add_argument("--replay", action="store_true", help="use recorded responses only (no key, no cost)")
    parser.add_argument("--max-requests", type=int, default=150, help="hard cap on real model calls per arm")
    parser.add_argument("--min-interval", type=float, default=0.0, help="seconds between real calls")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--cases", default="main", help="case set: main or holdout")
    parser.add_argument("--variant", default="", help="name for this run's results folder (ablations, holdout)")
    parser.add_argument("--e2e", action="store_true",
                        help="let dispatched execution agents run (scripted model) and check the end state")
    parser.add_argument("--fork-env", default="", help="comma-separated settings for the fork arm only")
    parser.add_argument("--prune", action="store_true",
                        help="after a full live or replay run, drop recorded responses no arm needed")
    args = parser.parse_args()

    upstream = ensure_upstream()
    if args.live:
        out_dir = RESULTS / "live" / re.sub(r"[^A-Za-z0-9._-]+", "_", args.live.split(":", 1)[1])
    else:
        out_dir = RESULTS / "mock"
    if args.variant:
        base = out_dir
        out_dir = out_dir / args.variant
        # seed with the nearest recording above this variant (holdout/e2e starts from holdout's):
        # identical requests are free
        seed = next((d / "cassette.jsonl" for d in [out_dir.parent, *out_dir.parent.parents]
                     if (d / "cassette.jsonl").exists() and base in [d, *d.parents]), None)
        if args.live and seed and not (out_dir / "cassette.jsonl").exists():
            out_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy(seed, out_dir / "cassette.jsonl")
    rows = []
    for arm, root in (("upstream", upstream), ("fork", ROOT)):
        out = out_dir / f"{arm}.jsonl"
        run_arm(arm, root, args, out, out_dir / "cassette.jsonl")
        rows += [json.loads(line) for line in out.read_text().splitlines()]
    if args.live:
        used_files = [out_dir / f"{arm}.used" for arm in ("upstream", "fork")]
        if args.prune and all(f.exists() for f in used_files):
            sys.path.insert(0, str(ROOT / "evals"))
            from live import LiveModel

            keep = set().union(*(set(f.read_text().split()) for f in used_files))
            print(f"pruned {LiveModel.prune(out_dir / 'cassette.jsonl', keep)} unused recorded responses")
        for f in used_files:
            f.unlink(missing_ok=True)
    table = summarize_live(rows, args.live.split(":", 1)[1]) if args.live else summarize(rows)
    table += "\n" + summarize_e2e(rows) if args.e2e else ""
    (out_dir / "summary.md").write_text(table + "\n")
    print(table)


if __name__ == "__main__":
    main()
