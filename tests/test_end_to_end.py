"""End to end: the routed execution agent really runs, and the reminder really changes.

The interaction agent and the execution agent are scripted; everything between them
is OpenPoke's real code: the IA runtime, send_message_to_agent, the batch manager,
the execution runtime, the trigger tools and the SQLite trigger store.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from server.agents.execution_agent.batch_manager import ExecutionBatchManager
from server.agents.interaction_agent.runtime import InteractionAgentRuntime
from server.services.execution import get_agent_roster
from server.services.triggers import get_trigger_service

from .conftest import LLMCall, completion, drain, tool_call

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))
import executor  # noqa: E402  (the scripted execution agent the eval uses)


def _scripted_executor(action: str):
    def respond(call: LLMCall):
        return executor.respond({"messages": [{"role": "system", "content": call.system}, *call.messages]}, action)
    return respond


def _route_by_cards(call: LLMCall):
    if call.tool_results or "<new_agent_message>" in call.last_user_content:
        return completion("")
    block = re.search(r"<active_agents>(.*?)</active_agents>", call.messages[0]["content"], re.S).group(1)
    owner = re.search(r'<agent name="([^"]+)">[^<]*gym', block).group(1)
    return completion("", [tool_call("send_message_to_agent", "c1", agent_name=owner,
                                     instructions="cancel the gym reminder")])


def _gym_world():
    get_agent_roster().ensure("Morning routine", purpose="Help me plan my mornings.")
    return get_trigger_service().create_trigger(
        agent_name="Morning routine", payload="Remind the user: gym time.",
        recurrence_rule="FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", start_time="2026-12-07T06:30:00")


async def test_cancel_reaches_the_owner_and_the_reminder_is_paused(isolated_data, fake_llm, fresh_batch_manager):
    _gym_world()
    fake_llm.interaction = _route_by_cards
    fake_llm.execution = _scripted_executor("pause:gym")

    await InteractionAgentRuntime().execute("cancel my gym reminder")
    await drain()

    assert get_trigger_service().list_triggers(agent_name="Morning routine")[0].status == "paused"
    assert get_agent_roster().get_agents() == ["Morning routine"]


async def test_a_duplicate_agent_cannot_touch_the_owners_reminder(isolated_data, fake_llm, monkeypatch):
    # What upstream's misroute does: the same work sent to a new "Gym reminder routine" agent.
    # Trigger tools are scoped to the calling agent, so it finds nothing and the reminder keeps firing.
    from server.agents.execution_agent import batch_manager

    async def _no_callback(self, payload):
        return None

    monkeypatch.setattr(batch_manager.ExecutionBatchManager, "_dispatch_to_interaction_agent", _no_callback)
    _gym_world()
    get_agent_roster().ensure("Gym reminder routine")
    fake_llm.execution = _scripted_executor("pause:gym")

    result = await ExecutionBatchManager().execute_agent("Gym reminder routine", "cancel the gym reminder")
    await drain()

    assert "don't have a reminder about gym" in result.response
    assert get_trigger_service().list_triggers(agent_name="Morning routine")[0].status == "active"
