"""Smaller upstream bugs fixed alongside the overload work."""

from __future__ import annotations

import re
import time

from server.agents.interaction_agent.agent import SYSTEM_PROMPT
from server.agents.interaction_agent.runtime import InteractionAgentRuntime
from server.agents.interaction_agent.tools import TOOL_SCHEMAS
from server.services.conversation import get_conversation_log
from server.services.gmail import importance_watcher

from .conftest import LLMCall, completion, drain, tool_call


async def test_wait_ends_the_turn_without_a_visible_reply(isolated_data, fake_llm, fresh_batch_manager):
    def ia(call: LLMCall):
        if call.tool_results:  # upstream asked the model again after wait...
            return completion("Still here if you need anything!")
        return completion("Draft was already shown, nothing to add.",
                          [tool_call("wait", "w1", reason="draft already shown")])

    fake_llm.interaction = ia
    result = await InteractionAgentRuntime().execute("ok")
    await drain()
    assert len(fake_llm.by_role("interaction")) == 1
    assert result.response == ""  # ...and recorded its next text as a reply the user saw
    assert [m.role for m in get_conversation_log().to_chat_messages()] == ["user"]


async def test_watcher_asks_gmail_for_minutes_not_months(monkeypatch, tmp_path):
    seen = {}

    def fetch(tool_name, user_id, *, arguments):
        seen.update(arguments)
        return {"successful": True, "data": {"messages": []}}

    monkeypatch.setattr(importance_watcher, "execute_gmail_tool", fetch)
    monkeypatch.setattr(importance_watcher, "get_active_gmail_user_id", lambda: "user-1")
    store = importance_watcher.GmailSeenStore(tmp_path / "seen.json", 100)
    watcher = importance_watcher.ImportantEmailWatcher(lookback_minutes=10, seen_store=store)
    await watcher._poll_once()

    match = re.fullmatch(r"label:INBOX after:(\d+)", seen["query"])  # upstream: newer_than:10m, i.e. 10 months
    assert match
    assert abs(time.time() - int(match.group(1)) - 600) < 5


def test_prompt_only_names_tools_that_exist():
    tools = {schema["function"]["name"] for schema in TOOL_SCHEMAS}
    assert "reacttomessage" not in SYSTEM_PROMPT  # upstream told the IA to use a tool it never had
    for name in ("send_message_to_agent", "send_message_to_user", "send_draft", "wait"):
        assert f"`{name}" in SYSTEM_PROMPT and name in tools


async def test_text_from_before_a_wait_still_reaches_the_user(isolated_data, fake_llm, captured_dispatches):
    from server.services.execution import get_agent_roster

    get_agent_roster().ensure("Email to Sam")

    def ia(call: LLMCall):
        if len(fake_llm.by_role("interaction")) == 1:
            return completion("Checking with Sam's thread now.",
                              [tool_call("send_message_to_agent", "a1", agent_name="Email to Sam", instructions="check")])
        return completion("(nothing new to say)", [tool_call("wait", "w1", reason="already told the user")])

    fake_llm.interaction = ia
    result = await InteractionAgentRuntime().execute("any news from sam?")
    await drain()
    assert result.response == "Checking with Sam's thread now."  # only the wait turn's own text is hidden
