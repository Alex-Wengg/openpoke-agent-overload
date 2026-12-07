"""Offline test harness for OpenPoke.

Everything here runs without OpenRouter, Composio or Gmail:

* ``fake_llm``     scripted stand-in for ``request_chat_completion`` (patched at
                   every ``server.*`` module that imported it by name)
* ``fake_gmail``   stand-in Composio client behind ``execute_gmail_tool``
* ``isolated_data`` repoints every module-level data singleton at ``tmp_path``
* ``drain``        waits for the fire-and-forget asyncio tasks OpenPoke spawns
* an autouse guard that fails the test on any outbound socket connect
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
from dataclasses import dataclass, field
from types import SimpleNamespace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pytest

# Settings() reads env vars as *class-definition* defaults, so they must be set
# before anything imports server.config. A real repo-root .env never overrides
# variables that are already present (config._load_env_file).
os.environ["OPENROUTER_API_KEY"] = "test-key-not-real"
os.environ.setdefault("COMPOSIO_API_KEY", "test-composio-key")

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import server.app  # noqa: E402,F401  (import the whole graph once, like uvicorn does)
from server.config import get_settings  # noqa: E402
from server.openrouter_client import client as openrouter_client  # noqa: E402

IA_PROMPT_PREFIX = "You are OpenPoke"
EXEC_PROMPT_PREFIX = "You are the assistant of Poke"
SUMMARIZER_HINT = "summar"


# ---------------------------------------------------------------------------
# Network guard
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def _blocked(self, address):  # pragma: no cover - only fires on a bug
        raise RuntimeError(f"test attempted a real network connection to {address!r}")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)


# ---------------------------------------------------------------------------
# Data isolation
# ---------------------------------------------------------------------------
@pytest.fixture
def isolated_data(tmp_path, monkeypatch) -> Path:
    """Point every on-disk singleton at tmp_path.

    The singletons are built at import time from paths relative to
    server/__file__ (see roster.py:84, log_store.py:15, log.py:19,
    working_memory_log.py:16, triggers/__init__.py:10, timezone_store.py:68,
    importance_watcher.py:34) and several modules cache the *instance*
    (e.g. tools/gmail.py:314 ``_LOG_STORE = get_execution_agent_logs()``), so we
    mutate the instances in place instead of swapping module globals.
    """
    from server.services.conversation import get_conversation_log, get_working_memory_log
    from server.services.execution import get_agent_roster, get_execution_agent_logs
    from server.services.timezone_store import get_timezone_store
    from server.services.triggers import get_trigger_service

    data = tmp_path / "data"
    (data / "execution_agents").mkdir(parents=True)
    (data / "conversation").mkdir(parents=True)

    roster = get_agent_roster()
    monkeypatch.setattr(roster, "_roster_path", data / "execution_agents" / "roster.json")
    monkeypatch.setattr(roster, "_agents", [])

    logs = get_execution_agent_logs()
    monkeypatch.setattr(logs, "_base_dir", data / "execution_agents")

    wm = get_working_memory_log()
    monkeypatch.setattr(wm, "_path", data / "conversation" / "poke_working_memory.log")
    wm._initialize_file()

    conv = get_conversation_log()
    monkeypatch.setattr(conv, "_path", data / "conversation" / "poke_conversation.log")

    store = get_trigger_service()._store
    monkeypatch.setattr(store, "_db_path", data / "triggers.db")
    store._ensure_schema()

    tz = get_timezone_store()
    monkeypatch.setattr(tz, "_path", data / "timezone.txt")
    monkeypatch.setattr(tz, "_cached", None)

    return data


# ---------------------------------------------------------------------------
# Fake LLM
# ---------------------------------------------------------------------------
@dataclass
class LLMCall:
    role: str  # "interaction" | "execution" | "other"
    model: str
    system: Optional[str]
    messages: List[Dict[str, Any]]
    tools: Optional[List[Dict[str, Any]]]

    @property
    def last_user_content(self) -> str:
        for message in reversed(self.messages):
            if message.get("role") == "user":
                return str(message.get("content") or "")
        return ""

    @property
    def tool_results(self) -> List[Dict[str, Any]]:
        return [m for m in self.messages if m.get("role") == "tool"]

    @property
    def prompt_chars(self) -> int:
        return len(self.system or "") + sum(len(json.dumps(m)) for m in self.messages)


def tool_call(name: str, call_id: Optional[str] = None, **arguments: Any) -> Dict[str, Any]:
    return {
        "id": call_id or f"call_{name}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def completion(content: str = "", tool_calls: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    message: Dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}


Responder = Callable[[LLMCall], Dict[str, Any]]


@dataclass
class FakeLLM:
    interaction: Optional[Responder] = None
    execution: Optional[Responder] = None
    calls: List[LLMCall] = field(default_factory=list)

    def by_role(self, role: str) -> List[LLMCall]:
        return [c for c in self.calls if c.role == role]

    async def __call__(
        self,
        *,
        model: str,
        messages: List[Dict[str, Any]],
        system: Optional[str] = None,
        api_key: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        base_url: str = "",
    ) -> Dict[str, Any]:
        sys_text = system or ""
        if sys_text.startswith(IA_PROMPT_PREFIX):
            role = "interaction"
        elif sys_text.startswith(EXEC_PROMPT_PREFIX):
            role = "execution"
        else:
            role = "other"
        # deep-copy so later appends by the runtime don't rewrite history
        call = LLMCall(role, model, system, json.loads(json.dumps(messages)), tools)
        self.calls.append(call)
        await asyncio.sleep(0)  # yield like a real network call
        responder = {"interaction": self.interaction, "execution": self.execution}.get(role)
        if responder is None:
            raise AssertionError(f"unexpected LLM call for role={role!r}")
        return responder(call)


@pytest.fixture
def fake_llm(monkeypatch) -> FakeLLM:
    """Replace request_chat_completion everywhere it was imported by name.

    Consumers bind the name at import time (interaction_agent/runtime.py,
    execution_agent/runtime.py, tasks/search_email/tool.py,
    gmail/importance_classifier.py, conversation/summarization/summarizer.py),
    so patching openrouter_client.client alone is not enough.
    """
    fake = FakeLLM()
    original = openrouter_client.request_chat_completion
    patched = []
    for name, module in list(sys.modules.items()):
        if not name.startswith("server") or module is None:
            continue
        if getattr(module, "request_chat_completion", None) is original:
            monkeypatch.setattr(module, "request_chat_completion", fake)
            patched.append(name)
    assert len(patched) >= 5, patched
    fake.patched_modules = patched  # type: ignore[attr-defined]
    return fake


# ---------------------------------------------------------------------------
# Fake Gmail / Composio
# ---------------------------------------------------------------------------
class _FakeTools:
    def __init__(self, owner: "FakeComposio") -> None:
        self._owner = owner

    def execute(self, tool_name: str, *, user_id: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        self._owner.executed.append((tool_name, user_id, dict(arguments)))
        handler = self._owner.handlers.get(tool_name)
        if handler is None:
            return {"successful": True, "data": {}, "error": None}
        return handler(arguments)


class FakeComposio:
    """Mimics ``Composio().client.tools.execute`` used by execute_gmail_tool."""

    def __init__(self) -> None:
        self.executed: List[tuple] = []
        self.handlers: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {}
        self.client = type("_C", (), {})()
        self.client.tools = _FakeTools(self)


@pytest.fixture
def fake_gmail(monkeypatch) -> FakeComposio:
    from server.services.gmail import client as gmail_client

    fake = FakeComposio()
    monkeypatch.setattr(gmail_client, "_CLIENT", fake)
    monkeypatch.setattr(gmail_client, "_ACTIVE_USER_ID", "test-user")
    return fake


# ---------------------------------------------------------------------------
# Orchestration helpers
# ---------------------------------------------------------------------------
@pytest.fixture
def fresh_batch_manager(monkeypatch):
    """interaction_agent/tools.py:108 keeps one process-wide batch manager."""
    from server.agents.execution_agent.batch_manager import ExecutionBatchManager
    from server.agents.interaction_agent import tools as ia_tools

    manager = ExecutionBatchManager(timeout_seconds=5)
    monkeypatch.setattr(ia_tools, "_EXECUTION_BATCH_MANAGER", manager)
    return manager


@pytest.fixture
def captured_dispatches(monkeypatch) -> List[tuple]:
    """Replace the IA's batch manager with a recorder: dispatches are captured, nothing runs."""
    from server.agents.interaction_agent import tools as ia_tools

    calls: List[tuple] = []

    class _Capture:
        async def execute_agent(self, agent_name, instructions, request_id=None):
            calls.append((agent_name, instructions))
            return SimpleNamespace(success=True)

    monkeypatch.setattr(ia_tools, "_EXECUTION_BATCH_MANAGER", _Capture())
    return calls


async def drain(timeout: float = 5.0) -> None:
    """Wait for every background task OpenPoke spawned (create_task fire-and-forget)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    me = asyncio.current_task()
    while True:
        pending = [t for t in asyncio.all_tasks() if t is not me and not t.done()]
        if not pending:
            return
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AssertionError(f"background tasks still running: {pending}")
        await asyncio.wait(pending, timeout=remaining)


@pytest.fixture
def settings():
    return get_settings()
