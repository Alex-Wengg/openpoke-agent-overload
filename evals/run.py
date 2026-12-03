"""Routing eval: upstream OpenPoke vs this fork, same worlds, same model.

    python evals/run.py                 # mock models: no network, no cost
    python evals/run.py --sizes 10,200  # smaller sweep

The upstream arm is a git worktree pinned at BASELINE_SHA under .arms/, so the
baseline is the literal upstream code, not a flag inside the fork.
"""

from __future__ import annotations

import argparse
import json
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


def run_arm(arm: str, root: Path, args, out: Path) -> None:
    cmd = [sys.executable, str(ROOT / "evals" / "driver.py"), "--arm", arm, "--arm-root", str(root),
           "--sizes", args.sizes, "--conditions", args.conditions, "--policies", args.policies, "--out", str(out)]
    subprocess.run(cmd, check=True)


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
    args = parser.parse_args()

    upstream = ensure_upstream()
    out_dir = RESULTS / "mock"
    rows = []
    for arm, root in (("upstream", upstream), ("fork", ROOT)):
        out = out_dir / f"{arm}.jsonl"
        run_arm(arm, root, args, out)
        rows += [json.loads(line) for line in out.read_text().splitlines()]
    table = summarize(rows)
    (out_dir / "summary.md").write_text(table + "\n")
    print(table)


if __name__ == "__main__":
    main()
