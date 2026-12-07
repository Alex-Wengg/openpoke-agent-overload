"""Run routing cases against one arm (an OpenPoke checkout), in this process.

Invoked by evals/run.py as ``python evals/driver.py --arm-root <checkout> ...``.
The arm's own ``server`` package is imported from ``--arm-root``, so the
upstream checkout and the fork each build the world and route through their
own code. Only the model is replaced: the mock answers at the HTTP layer
(``httpx.AsyncClient.post``), where a live run would reach OpenRouter.
Execution agents never run; the dispatch is captured instead.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import executor  # noqa: E402
import live as live_mod  # noqa: E402
import mocks  # noqa: E402
from world import NEW, World, build_world  # noqa: E402

START = datetime(2026, 10, 1, 9, 0)
SPAN = timedelta(days=60)


def _block_network() -> None:
    def _blocked(self, address):
        raise RuntimeError(f"mock eval attempted a network connection to {address!r}")

    socket.socket.connect = _blocked  # type: ignore[assignment]
    socket.socket.connect_ex = _blocked  # type: ignore[assignment]


class Clock:
    """Deterministic stand-in for the server's wall clock while a world is written."""

    def __init__(self) -> None:
        self.now = START

    def user_now(self, fmt=None, *, default="UTC"):
        self.now += timedelta(seconds=20)
        return self.now.strftime(fmt) if fmt else self.now.replace(tzinfo=timezone.utc)

    def utc_now(self):
        return self.now.replace(tzinfo=timezone.utc)


def _install_clock(clock: Clock) -> None:
    import server.services.conversation.log as conversation_log
    import server.services.conversation.summarization.working_memory_log as working_memory_log
    import server.services.execution.log_store as log_store
    import server.services.triggers.service as trigger_service

    for module in (conversation_log, working_memory_log, log_store):
        module.now_in_user_timezone = clock.user_now
    trigger_service.utc_now = clock.utc_now


def point_data(data: Path) -> None:
    """Repoint every upstream on-disk singleton at ``data`` (same as tests/conftest.py)."""
    from server.services.conversation import get_conversation_log, get_working_memory_log
    from server.services.execution import get_agent_roster, get_execution_agent_logs
    from server.services.timezone_store import get_timezone_store
    from server.services.triggers import get_trigger_service

    (data / "execution_agents").mkdir(parents=True, exist_ok=True)
    (data / "conversation").mkdir(parents=True, exist_ok=True)
    roster = get_agent_roster()
    roster._roster_path = data / "execution_agents" / "roster.json"
    roster.load()
    get_execution_agent_logs()._base_dir = data / "execution_agents"
    wm = get_working_memory_log()
    wm._path = data / "conversation" / "poke_working_memory.log"
    wm._initialize_file()
    get_conversation_log()._path = data / "conversation" / "poke_conversation.log"
    store = get_trigger_service()._store
    store._db_path = data / "triggers.db"
    store._ensure_schema()
    tz = get_timezone_store()
    tz._path = data / "timezone.txt"
    tz._cached = None


def write_world(data: Path, world: World) -> None:
    """Replay the world's history through the arm's own storage APIs."""
    from server.agents.execution_agent.agent import ExecutionAgent
    from server.services.conversation import get_conversation_log, get_working_memory_log
    from server.services.conversation.summarization.state import LogEntry, SummaryState
    from server.services.execution import get_agent_roster, get_execution_agent_logs
    from server.services.triggers import get_trigger_service

    point_data(data)
    clock = Clock()
    _install_clock(clock)
    roster, logs, conv = get_agent_roster(), get_execution_agent_logs(), get_conversation_log()
    triggers = get_trigger_service()
    specs = {a.name: a for a in world.agents}
    step = SPAN / max(len(world.timeline), 1)
    created = set()
    for i, name in enumerate(world.timeline):
        clock.now = START + step * i
        spec = specs[name]
        repeat = name in created
        ask = f"any update on this? {spec.request}" if repeat else spec.request
        conv.record_user_message(ask)
        conv.record_reply("on it")
        if not repeat:
            # create agents the way each arm's interaction-agent tool does
            if "purpose" in inspect.signature(getattr(roster, "ensure", lambda name: None)).parameters:
                roster.ensure(name, purpose=spec.request)
            else:
                roster.add_agent(name)
            created.add(name)
        logs.record_request(name, ask)
        # Record through the same methods the execution runtime calls after each tool
        # and at the end of a run, so each arm stores whatever it stores there.
        agent = ExecutionAgent(name)
        agent.record_tool_execution(spec.tool, json.dumps(spec.tool_args), json.dumps(spec.tool_result))
        if spec.trigger and not repeat:
            triggers.create_trigger(agent_name=name, **spec.trigger)
        agent.record_response(spec.response)
        conv.record_agent_message(f"[SUCCESS] {name}: {spec.response}")
        conv.record_reply(spec.relay)

    # Fold everything before the raw tail, as summarize_conversation() would have.
    entries = list(conv.iter_entries())
    cutoff = len(entries) - world.tail_entries - 1
    tail = [LogEntry(tag=t, payload=p, index=i, timestamp=ts or None)
            for i, (t, ts, p) in enumerate(entries) if i > cutoff]
    get_working_memory_log().write_summary_state(SummaryState(
        summary_text=world.summary_text(), last_index=cutoff,
        updated_at=datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc), unsummarized_entries=tail))


class Capture:
    """Stands in for the IA's ExecutionBatchManager: records dispatches, runs nothing."""

    def __init__(self) -> None:
        self.dispatches: List[Dict] = []

    async def execute_agent(self, agent_name, instructions, request_id=None):
        self.dispatches.append({"agent_name": agent_name, "instructions": instructions})
        from server.agents.execution_agent.runtime import ExecutionResult

        return ExecutionResult(agent_name=agent_name, success=True, response="(captured by eval)")


MAX_CALLS = 4  # model calls per decision; the turn is cut after this many, same for every arm


class Model:
    """The interaction agent's model for one decision: a mock policy or a live model.

    Installed at httpx.AsyncClient.post, where the arm's client would reach OpenRouter.
    Stop rule (identical for every arm): the turn ends once a dispatch was submitted, or
    after MAX_CALLS model calls; ending a turn costs no model call.
    """

    def __init__(self, live=None) -> None:
        self.live = live
        self.policy = ""
        self.keys: tuple = ()
        self.hints: tuple = ()
        self.calls: List[int] = []  # payload sizes in characters
        self.usage: Dict[str, int] = {}
        self.first_payload: Dict = {}
        self.aborted = ""  # set when the live budget ran out or a replay had no recording
        self.e2e = False  # end-to-end: execution agents run, their model is the scripted executor
        self.action = ""

    def reset(self, policy: str, keys: tuple, hints: tuple, action: str = "") -> None:
        self.policy, self.keys, self.hints, self.action = policy, keys, hints, action
        self.calls, self.usage, self.first_payload = [], {}, {}

    def install(self) -> None:
        import httpx

        model = self
        original = httpx.AsyncClient.post
        if self.live is not None:
            self.live._post = original

        async def post(client, url, *args, **kwargs):
            if not str(url).endswith("/chat/completions"):
                return await original(client, url, *args, **kwargs)
            payload = kwargs.get("json") or {}
            first = (payload.get("messages") or [{}])[0]
            system = str(first.get("content", ""))
            if model.e2e and system.startswith("You are the assistant of Poke"):
                body = executor.respond(payload, model.action)  # execution agent: scripted, never the network
                return httpx.Response(200, json=body, request=httpx.Request("POST", url))
            if not system.startswith("You are OpenPoke"):
                raise AssertionError("the eval only expects interaction-agent calls")
            if not model.calls:
                model.first_payload = json.loads(json.dumps(payload))
            if model.live is None:
                model.calls.append(len(json.dumps(payload)))
                body = mocks.respond(model.policy, payload, model.keys, model.hints)
            elif (mocks.last_dispatch(payload) or {}).get("status") == "submitted" or len(model.calls) >= MAX_CALLS:
                body = {"choices": [{"index": 0, "message": {"role": "assistant", "content": ""},
                                     "finish_reason": "stop"}]}
            else:
                model.calls.append(len(json.dumps(payload)))
                try:
                    body = await model.live.complete(payload)
                except (live_mod.BudgetExhausted, live_mod.NotRecorded) as exc:
                    model.aborted = f"{type(exc).__name__}: {exc}"
                    raise
                for k, v in (body.get("usage") or {}).items():
                    if isinstance(v, int):
                        model.usage[k] = model.usage.get(k, 0) + v
            return httpx.Response(200, json=body, request=httpx.Request("POST", url))

        httpx.AsyncClient.post = post  # type: ignore[assignment]


def _copy_world(src: Path, dst: Path) -> None:
    """Fresh copy of a world for one case: an APFS clone on macOS (near free), a plain copy elsewhere."""
    if sys.platform == "darwin":
        subprocess.run(["cp", "-cR", str(src), str(dst)], check=True)
    else:
        shutil.copytree(src, dst)


class FakeGmail:
    """Stands in for the Composio client behind execute_gmail_tool: the world's drafts, recorded sends."""

    def __init__(self, drafts: List[Dict]) -> None:
        self.drafts, self.sent = drafts, []
        self.client = type("_Client", (), {})()
        self.client.tools = self

    def execute(self, tool_name, *, user_id, arguments):
        if tool_name == "GMAIL_LIST_DRAFTS":
            return {"successful": True, "data": {"drafts": self.drafts}, "error": None}
        if tool_name == "GMAIL_SEND_DRAFT":
            self.sent.append(arguments.get("draft_id"))
            return {"successful": True, "data": {"id": f"msg-{len(self.sent)}"}, "error": None}
        return {"successful": True, "data": {}, "error": None}


def _reminders() -> Dict[int, tuple]:
    from server.services.triggers import get_trigger_service

    store = get_trigger_service()._store
    with store._connect() as conn:
        rows = conn.execute("SELECT id, agent_name, payload, status, start_time FROM triggers").fetchall()
    return {r[0]: (r[1], (r[2] or "").lower(), r[3], r[4]) for r in rows}


def e2e_outcome(action: str, gold: tuple, before: Dict, after: Dict, sent: List[str]) -> Dict:
    """Did the requested change actually happen, and nothing else?"""
    verb, target = action.split(":", 1)
    if verb == "send":
        return {"done": sent == [target], "detail": f"sent {sent}"}
    owned = [rid for rid, (agent, text, _, _) in before.items() if agent in gold and target in text]
    changed = sorted(rid for rid in set(before) | set(after) if before.get(rid) != after.get(rid))
    if verb == "pause":
        hit = any(after.get(rid, (None,) * 4)[2] == "paused" for rid in owned)
    else:
        hit = any(after.get(rid, (None,) * 4)[3] != before[rid][3] for rid in owned)
    return {"done": bool(hit) and set(changed) <= set(owned), "detail": f"changed reminders {changed}"}


async def _drain(timeout: float = 10.0) -> None:
    me = asyncio.current_task()
    pending = [t for t in asyncio.all_tasks() if t is not me and not t.done()]
    if pending:
        await asyncio.wait(pending, timeout=timeout)


def classify(gold: tuple, dispatched: List[str], before: List[str], slugify) -> str:
    if not dispatched:
        return "ask"
    name = dispatched[0]
    if name in before:
        return "correct" if name in gold else "wrong_reuse"
    if NEW in gold:
        return "correct"
    if slugify(name) in {slugify(g) for g in gold if g != NEW}:
        return "split_identity"  # new roster entry, but shares the gold agent's log file
    return "false_create"


async def run_cases(templates: Dict, policies: List[str], scratch: Path, arm: str, live=None,
                    repeats: int = 1, e2e: bool = False) -> List[Dict]:
    from server.agents.interaction_agent import tools as ia_tools
    from server.agents.interaction_agent.runtime import InteractionAgentRuntime
    from server.services.execution import get_agent_roster
    from server.services.execution.log_store import _slugify

    model = Model(live)
    model.e2e = e2e
    model.install()
    rows = []
    for repeat in range(repeats):
        for (n_agents, condition), (template, world) in templates.items():
            for case in world.cases:
                for policy in policies:
                    case_dir = scratch / "case"
                    if case_dir.exists():
                        shutil.rmtree(case_dir)
                    _copy_world(template, case_dir)
                    point_data(case_dir)
                    before = get_agent_roster().get_agents()
                    capture = Capture()
                    gmail = None
                    if e2e:  # the arm's own batch manager runs the dispatched agent for real
                        from server.agents.execution_agent.batch_manager import ExecutionBatchManager
                        from server.services.gmail import client as gmail_client

                        gmail = FakeGmail(world.drafts())
                        gmail_client._CLIENT, gmail_client._ACTIVE_USER_ID = gmail, "eval-user"
                        manager = ExecutionBatchManager(timeout_seconds=30)

                        async def _no_callback(payload, _m=manager):  # results are judged from state, not the IA
                            return None

                        async def _tracked(agent_name, instructions, request_id=None, _m=manager, _run=manager.execute_agent):
                            capture.dispatches.append({"agent_name": agent_name, "instructions": instructions})
                            return await _run(agent_name, instructions, request_id)

                        manager._dispatch_to_interaction_agent = _no_callback
                        manager.execute_agent = _tracked
                        ia_tools._EXECUTION_BATCH_MANAGER = manager
                        reminders_before = _reminders()
                    else:
                        ia_tools._EXECUTION_BATCH_MANAGER = capture
                    model.reset(policy, case.keys, case.hints, case.action)
                    if live is not None:
                        live.repeat = repeat

                    result = await InteractionAgentRuntime().execute(case.message)
                    await _drain()
                    if model.aborted:
                        print(f"{arm}: stopped before {case.id} ({n_agents}, {condition}): {model.aborted}")
                        return rows

                    roster = get_agent_roster()
                    roster.load()
                    after = roster.get_agents()
                    dispatched = [d["agent_name"] for d in capture.dispatches]
                    rows.append({
                        "arm": arm, "policy": policy, "repeat": repeat, "n_agents": n_agents,
                        "condition": condition, "case": case.id, "category": case.category,
                        "gold": list(case.gold), "dispatched": dispatched,
                        "created": [a for a in after if a not in before],
                        "outcome": classify(case.gold, dispatched, before, _slugify),
                        "gold_visible": mocks.gold_visible(model.first_payload, case.gold, case.keys),
                        "turn_ok": result.success, "reply": (result.response or "")[:300],
                        "ia_calls": len(model.calls),
                        "first_call_chars": model.calls[0] if model.calls else 0,
                        "usage": dict(model.usage),
                        "e2e": e2e_outcome(case.action, case.gold, reminders_before, _reminders(), gmail.sent)
                        if e2e and case.action else None,
                    })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--arm", required=True)
    parser.add_argument("--arm-root", required=True)
    parser.add_argument("--sizes", default="10,200,1000")
    parser.add_argument("--conditions", default="in_window,summarized")
    parser.add_argument("--policies", default=",".join(mocks.POLICIES))
    parser.add_argument("--out", required=True)
    parser.add_argument("--live", default="", help="provider:model, e.g. anthropic:claude-haiku-5-5")
    parser.add_argument("--cassette", default="")
    parser.add_argument("--replay-only", action="store_true")
    parser.add_argument("--max-requests", type=int, default=150)
    parser.add_argument("--min-interval", type=float, default=0.0)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--cases", default="main", help="case set: main or holdout")
    parser.add_argument("--e2e", action="store_true", help="run dispatched execution agents and check end state")
    args = parser.parse_args()

    live = None
    if args.live:
        provider, model_id = args.live.split(":", 1)
        live = live_mod.LiveModel(provider, model_id, Path(args.cassette), replay_only=args.replay_only,
                                  max_requests=args.max_requests, min_interval=args.min_interval)
    # The arm's own client only ever talks to the hook above, so it gets a dummy key.
    # Settings() reads env at import; a repo .env never overrides variables already set.
    real_openrouter_key = os.environ.get("OPENROUTER_API_KEY", "")
    os.environ["OPENROUTER_API_KEY"] = "mock-key-not-real"
    os.environ["COMPOSIO_API_KEY"] = "mock-key-not-real"
    if live is not None and live.provider == "openrouter":
        live.api_key = real_openrouter_key
    sys.path.insert(0, str(Path(args.arm_root).resolve()))
    if live is None or args.replay_only:
        _block_network()
    logging.disable(logging.INFO)
    import server.app  # noqa: F401  (whole graph, like uvicorn)

    with tempfile.TemporaryDirectory(prefix=f"openpoke-eval-{args.arm}-") as tmp:
        scratch = Path(tmp)
        templates = {}
        for n in (int(s) for s in args.sizes.split(",")):
            for condition in args.conditions.split(","):
                world = build_world(n, condition, case_set=args.cases)
                template = scratch / f"world-{n}-{condition}"
                write_world(template, world)
                templates[(n, condition)] = (template, world)
        policies = [live.model] if live is not None else args.policies.split(",")
        rows = asyncio.run(run_cases(templates, policies, scratch, args.arm, live, args.repeats, args.e2e))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    if live is not None:  # which recorded responses this arm needed, for run.py --prune
        out.with_suffix(".used").write_text("".join(k + "\n" for k in sorted(live.used)))
    print(f"{args.arm}: {len(rows)} decisions -> {out}")


if __name__ == "__main__":
    main()
