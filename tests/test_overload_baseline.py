"""Characterisation tests: measure today's agent-overload behaviour (offline, no LLM).

These pin the *current* numbers so a fix can be shown to change them.
"""

from __future__ import annotations

import re

import pytest

from server.agents.execution_agent.agent import ExecutionAgent
from server.agents.interaction_agent.runtime import InteractionAgentRuntime
from server.services.execution import get_agent_roster, get_execution_agent_logs

from .conftest import LLMCall, completion, drain, tool_call

TOPICS = ["Flight", "Invoice", "Recruiter", "Dentist", "Landlord", "Newsletter", "Birthday", "Taxes"]


def _seed_roster(n: int) -> None:
    roster = get_agent_roster()
    for i in range(n):
        roster.add_agent(f"{TOPICS[i % len(TOPICS)]} follow-up #{i}")


def _ack_only(call: LLMCall):
    if call.tool_results:
        return completion("")
    return completion("", [tool_call("send_message_to_user", "c1", message="ok")])


@pytest.mark.parametrize("n_agents", [0, 10, 100, 500])
async def test_agent_directory_is_bounded(isolated_data, fake_llm, fresh_batch_manager, settings, n_agents):
    # upstream listed all n agents on every IA call; the directory now stops at the limit
    _seed_roster(n_agents)
    fake_llm.interaction = _ack_only

    result = await InteractionAgentRuntime().execute("what's on my plate today?")
    await drain()
    assert result.success

    ia_calls = fake_llm.by_role("interaction")
    assert len(ia_calls) == 2  # tool call + finish
    limit = settings.agent_directory_limit
    for call in ia_calls:
        block = re.search(r"<active_agents>(.*?)</active_agents>", call.messages[0]["content"], re.S).group(1)
        assert block.count("<agent name=") == min(n_agents, limit)
        if n_agents > limit:
            assert f'<hidden_agents count="{n_agents - limit}" />' in block
    print(f"\nn_agents={n_agents} first_call_prompt_chars={ia_calls[0].prompt_chars}")


async def test_execution_agent_history_is_bounded(isolated_data, settings):
    # upstream never passed conversation_limit, so every past request was replayed forever
    from server.agents.execution_agent.runtime import ExecutionAgentRuntime

    logs = get_execution_agent_logs()
    name = "Flight follow-up"
    sizes = []
    for i in range(30):
        logs.record_request(name, f"check flight UA{i} status and tell me the gate")
        logs.record_agent_response(name, f"UA{i} departs from gate B{i} at 17:{i:02d}")
        sizes.append(len(ExecutionAgentRuntime(name).agent.build_system_prompt_with_history()))
    limit = settings.execution_history_requests
    assert sizes[limit - 1] < sizes[limit + 5]  # grows until the cap...
    assert max(sizes[limit + 5:]) - min(sizes[limit + 5:]) < 20  # ...then stays flat


async def test_gmail_actions_are_logged_under_a_phantom_agent(isolated_data, fake_gmail):
    from server.agents.execution_agent.tools import get_tool_registry

    registry = get_tool_registry(agent_name="Email to Bob")
    registry["gmail_create_draft"](recipient_email="b@example.com", subject="s", body="b")
    # tools/gmail.py:11 logs to "gmail-execution-agent", not the calling agent
    assert "gmail-execution-agent" in get_execution_agent_logs().list_agents()
    assert "gmail-execution-agent" not in get_agent_roster().get_agents()
