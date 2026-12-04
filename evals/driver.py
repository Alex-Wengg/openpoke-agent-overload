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


class MockModel:
    def __init__(self) -> None:
        self.policy = ""
        self.keys: tuple = ()
        self.hints: tuple = ()
        self.calls: List[int] = []  # payload sizes in characters
        self.first_payload: Dict = {}

    def install(self) -> None:
        import httpx

        mock = self

        async def post(client, url, *args, **kwargs):
            payload = kwargs.get("json") or {}
            first = (payload.get("messages") or [{}])[0]
            if not str(first.get("content", "")).startswith("You are OpenPoke"):
                raise AssertionError("mock eval only expects interaction-agent calls")
            if not mock.calls:
                mock.first_payload = json.loads(json.dumps(payload))
            mock.calls.append(len(json.dumps(payload)))
            body = mocks.respond(mock.policy, payload, mock.keys, mock.hints)
            return httpx.Response(200, json=body, request=httpx.Request("POST", url))

        httpx.AsyncClient.post = post  # type: ignore[assignment]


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


async def run_cases(templates: Dict, policies: List[str], scratch: Path, arm: str) -> List[Dict]:
    from server.agents.interaction_agent import tools as ia_tools
    from server.agents.interaction_agent.runtime import InteractionAgentRuntime
    from server.services.execution import get_agent_roster
    from server.services.execution.log_store import _slugify

    model = MockModel()
    model.install()
    rows = []
    for (n_agents, condition), (template, world) in templates.items():
        for case in world.cases:
            for policy in policies:
                case_dir = scratch / "case"
                if case_dir.exists():
                    shutil.rmtree(case_dir)
                subprocess.run(["cp", "-cR", str(template), str(case_dir)], check=True)
                point_data(case_dir)
                before = get_agent_roster().get_agents()
                capture = Capture()
                ia_tools._EXECUTION_BATCH_MANAGER = capture
                model.policy, model.keys, model.hints, model.calls = policy, case.keys, case.hints, []

                result = await InteractionAgentRuntime().execute(case.message)
                await _drain()

                roster = get_agent_roster()
                roster.load()
                after = roster.get_agents()
                dispatched = [d["agent_name"] for d in capture.dispatches]
                rows.append({
                    "arm": arm, "policy": policy, "n_agents": n_agents, "condition": condition,
                    "case": case.id, "category": case.category, "gold": list(case.gold),
                    "dispatched": dispatched, "created": [a for a in after if a not in before],
                    "outcome": classify(case.gold, dispatched, before, _slugify),
                    "gold_visible": mocks.gold_visible(model.first_payload, case.gold, case.keys),
                    "turn_ok": result.success, "ia_calls": len(model.calls),
                    "first_call_chars": model.calls[0] if model.calls else 0,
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
    args = parser.parse_args()

    # Settings() reads env at import; a repo .env never overrides variables already set.
    os.environ["OPENROUTER_API_KEY"] = "mock-key-not-real"
    os.environ["COMPOSIO_API_KEY"] = "mock-key-not-real"
    sys.path.insert(0, str(Path(args.arm_root).resolve()))
    _block_network()
    logging.disable(logging.INFO)
    import server.app  # noqa: F401  (whole graph, like uvicorn)

    with tempfile.TemporaryDirectory(prefix=f"openpoke-eval-{args.arm}-") as tmp:
        scratch = Path(tmp)
        templates = {}
        for n in (int(s) for s in args.sizes.split(",")):
            for condition in args.conditions.split(","):
                world = build_world(n, condition)
                template = scratch / f"world-{n}-{condition}"
                write_world(template, world)
                templates[(n, condition)] = (template, world)
        rows = asyncio.run(run_cases(templates, args.policies.split(","), scratch, args.arm))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"{args.arm}: {len(rows)} decisions -> {out}")


if __name__ == "__main__":
    main()
