"""End-to-end, in-process smoke test of the IA -> execution agent -> IA round trip."""

from __future__ import annotations

import json

from server.agents.interaction_agent.runtime import InteractionAgentRuntime
from server.services.conversation import get_conversation_log
from server.services.execution import get_agent_roster, get_execution_agent_logs

from .conftest import REPO_ROOT, LLMCall, completion, drain, tool_call

AGENT = "Email to Bob"


def ia_policy(call: LLMCall):
    """Scripted interaction agent."""
    last = call.last_user_content
    if call.tool_results:  # tools already ran this turn -> finish the loop
        return completion("")
    if "<new_user_message>" in last:
        return completion(
            "",
            [
                tool_call("send_message_to_user", "c1", message="on it"),
                tool_call(
                    "send_message_to_agent",
                    "c2",
                    agent_name=AGENT,
                    instructions="Draft an email to bob@example.com saying the demo moved to Friday.",
                ),
            ],
        )
    if "<new_agent_message>" in last:
        return completion("", [tool_call("send_message_to_user", "c3", message="draft's ready for bob")])
    raise AssertionError(f"unexpected IA input: {last[:200]}")


def exec_policy(call: LLMCall):
    """Scripted execution agent: one Gmail tool call, then a final answer."""
    if not call.tool_results:
        return completion(
            "Creating the draft.",
            [
                tool_call(
                    "gmail_create_draft",
                    "e1",
                    recipient_email="bob@example.com",
                    subject="Demo moved",
                    body="Hi Bob, the demo moved to Friday.",
                )
            ],
        )
    return completion("Draft created (id d-1). To: bob@example.com | Subject: Demo moved")


async def test_ia_dispatches_new_agent_and_receives_batch_result(
    isolated_data, fake_llm, fake_gmail, fresh_batch_manager
):
    fake_llm.interaction = ia_policy
    fake_llm.execution = exec_policy
    fake_gmail.handlers["GMAIL_CREATE_EMAIL_DRAFT"] = lambda args: {
        "successful": True,
        "data": {"id": "d-1"},
        "error": None,
    }

    repo_data = REPO_ROOT / "server" / "data"
    before = {p: p.stat().st_mtime_ns for p in repo_data.rglob("*") if p.is_file()}

    assert get_agent_roster().get_agents() == []

    result = await InteractionAgentRuntime().execute("tell bob the demo moved to friday")
    assert result.success, result.error
    assert result.response == "on it"
    assert result.execution_agents_used == 1

    await drain()

    # 1. roster gained the agent, persisted to the tmp data dir
    assert get_agent_roster().get_agents() == [AGENT]
    assert json.loads((isolated_data / "execution_agents" / "roster.json").read_text()) == [AGENT]

    # 2. execution agent ran its tool through the fake Composio client
    assert [t[0] for t in fake_gmail.executed] == ["GMAIL_CREATE_EMAIL_DRAFT"]
    tags = [tag for tag, _, _ in get_execution_agent_logs().iter_entries(AGENT)]
    assert tags == ["agent_request", "agent_action", "tool_response", "agent_response"]

    # 3. the batch result reached the IA a second time, as an agent message
    ia_calls = fake_llm.by_role("interaction")
    agent_turns = [c for c in ia_calls if "<new_agent_message>" in c.last_user_content]
    assert len(agent_turns) >= 1
    assert f"[SUCCESS] {AGENT}: Draft created (id d-1)" in agent_turns[0].last_user_content
    # the draft the execution agent created is now on that agent's card, then its purpose
    assert f'<agent name="{AGENT}">open draft d-1 to bob@example.com · Demo moved · Draft an email' in (
        agent_turns[0].last_user_content
    )

    # 4. both user-visible replies landed in the conversation log
    replies = [m.content for m in get_conversation_log().to_chat_messages() if m.role == "assistant"]
    assert replies == ["on it", "draft's ready for bob"]

    # call accounting: 2 IA calls per turn x 2 turns + 2 execution calls
    assert len(ia_calls) == 4
    assert len(fake_llm.by_role("execution")) == 2
    assert fake_llm.by_role("other") == []

    # 5. nothing written to the repo's own server/data during the test
    after = {p: p.stat().st_mtime_ns for p in repo_data.rglob("*") if p.is_file()}
    assert after == before
