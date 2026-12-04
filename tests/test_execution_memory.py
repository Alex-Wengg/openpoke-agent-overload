"""Execution-agent memory: capped history, open items kept, each instruction sent once."""

from __future__ import annotations

import json

from server.agents.execution_agent.batch_manager import ExecutionBatchManager
from server.agents.execution_agent.runtime import ExecutionAgentRuntime
from server.services.execution import get_agent_roster, get_execution_agent_logs
from server.services.triggers import get_trigger_service

from .conftest import LLMCall, completion, drain, tool_call


def _finish(call: LLMCall):
    return completion("done")


async def test_capped_history_keeps_open_items(isolated_data, fake_llm, settings):
    roster = get_agent_roster()
    roster.ensure("Weekly Report")
    runtime = ExecutionAgentRuntime("Weekly Report")
    runtime.agent.record_request("Draft the weekly status to Dana.")
    runtime.agent.record_tool_execution(
        "gmail_create_draft", json.dumps({"recipient_email": "dana@company.com", "subject": "Weekly status"}),
        json.dumps({"successful": True, "data": {"id": "r-first", "message": {"threadId": "18c2e5f6a7b8c9d0"}}}))
    runtime.agent.record_response("Draft r-first ready.")
    trigger = get_trigger_service().create_trigger(agent_name="Weekly Report", payload="Nudge the user about the report",
                                                   recurrence_rule="FREQ=WEEKLY;BYDAY=FR", start_time="2026-12-04T09:00:00")
    for i in range(40):
        runtime.agent.record_request(f"tweak paragraph {i}")
        runtime.agent.record_response(f"paragraph {i} tweaked")

    prompt = ExecutionAgentRuntime("Weekly Report").agent.build_system_prompt_with_history()
    history = prompt.split("# Execution History", 1)[1]
    assert history.count("<agent_request") == settings.execution_history_requests
    assert "Draft the weekly status to Dana." not in history  # the first run was trimmed...
    open_items = prompt.split("# Open items", 1)[1].split("# Execution History", 1)[0]
    assert "open draft r-first to dana@company.com · Weekly status" in open_items  # ...its draft was not
    assert f"reminder {trigger.id}: Nudge the user about the report (repeats WEEKLY;BYDAY=FR)" in open_items
    assert "thread 18c2e5f6a7b8c9d0" in open_items
    assert f"({41 - settings.execution_history_requests} earlier requests not shown.)" in history


async def test_each_instruction_is_sent_once(isolated_data, fake_llm):
    get_agent_roster().ensure("Email to Bob")
    fake_llm.execution = _finish
    await ExecutionAgentRuntime("Email to Bob").execute("ping bob about the demo, token=Q7X")
    call = fake_llm.by_role("execution")[0]
    assert "token=Q7X" not in call.system  # upstream logged it first, so it also appeared as history
    assert call.messages == [{"role": "user", "content": "ping bob about the demo, token=Q7X"}]
    tags = [tag for tag, _, _ in get_execution_agent_logs().iter_entries("Email to Bob")]
    assert tags == ["agent_request", "agent_response"]


async def test_trigger_fired_runs_log_their_request(isolated_data, fake_llm, monkeypatch):
    # the scheduler calls the batch manager directly; upstream logged requests only in the IA tool
    from server.agents.execution_agent import batch_manager

    async def _no_dispatch(self, payload):
        return None

    monkeypatch.setattr(batch_manager.ExecutionBatchManager, "_dispatch_to_interaction_agent", _no_dispatch)
    get_agent_roster().ensure("Morning routine")
    fake_llm.execution = _finish
    await ExecutionBatchManager().execute_agent("Morning routine", "Trigger fired: gym time")
    await drain()
    entries = list(get_execution_agent_logs().iter_entries("Morning routine"))
    assert entries[0][0] == "agent_request" and entries[0][2] == "Trigger fired: gym time"
