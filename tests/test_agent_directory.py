"""The bounded <active_agents> block and the owner check on new agent names."""

from __future__ import annotations

import json

import pytest

from server.agents.execution_agent.agent import ExecutionAgent
from server.agents.interaction_agent.directory import render_agent_directory
from server.agents.interaction_agent.runtime import InteractionAgentRuntime
from server.agents.interaction_agent.tools import begin_turn, end_turn, handle_tool_call
from server.services.execution import get_agent_roster, get_execution_agent_logs
from server.services.triggers import get_trigger_service

from .conftest import LLMCall, completion, drain, tool_call


def _padding(n: int) -> None:
    roster = get_agent_roster()
    for i in range(n):
        roster.ensure(f"Invoice follow-up {i}", purpose=f"Chase invoice #{i} with the vendor.")
        ExecutionAgent(f"Invoice follow-up {i}").record_response(f"Invoice #{i} chased.")


def test_small_roster_renders_like_upstream(isolated_data):
    roster = get_agent_roster()
    for name in ("Flight Receipts Search", "Dentist"):
        roster.ensure(name)
    assert render_agent_directory("hi") == '<agent name="Flight Receipts Search" />\n<agent name="Dentist" />'


def test_names_render_without_html_entities(isolated_data):
    get_agent_roster().ensure("Mom's birthday")
    assert render_agent_directory("hi") == "<agent name=\"Mom's birthday\" />"


def test_hidden_agent_resurfaces_when_its_contact_is_mentioned(isolated_data, settings):
    roster = get_agent_roster()
    roster.ensure("Vercel Job Offer", purpose="Find the Vercel offer email and tell me the deadline.")
    ExecutionAgent("Vercel Job Offer").record_response("Offer from Priya Nair (priya.nair@vercel.com): due Dec 9.")
    _padding(settings.agent_directory_limit + 50)  # pushes it out of the recent list

    assert 'name="Vercel Job Offer"' not in render_agent_directory("any news on the invoices?")
    block = render_agent_directory("what time did priya want to do the call?")
    assert '<agent name="Vercel Job Offer">priya.nair@vercel.com' in block
    assert f'<hidden_agents count="{51}" />' in block  # limit - 1 recent + 1 match shown


def test_open_drafts_and_active_reminders_get_cards(isolated_data):
    roster = get_agent_roster()
    roster.ensure("Morning routine", purpose="Remind me to go to the gym every weekday at 6:30am.")
    trigger = get_trigger_service().create_trigger(
        agent_name="Morning routine", payload="Remind the user: gym time.",
        recurrence_rule="FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", start_time="2026-11-02T06:30:00")
    roster.ensure("Weekly Report")
    ExecutionAgent("Weekly Report").record_tool_execution(
        "gmail_create_draft", json.dumps({"recipient_email": "dana@company.com", "subject": "Weekly status"}),
        json.dumps({"successful": True, "data": {"id": "r-91bc44"}}))

    block = render_agent_directory("hi")
    assert (f'<agent name="Morning routine">reminder {trigger.id}: Remind the user: gym time. '
            "(repeats WEEKLY;BYDAY=MO,TU,WE,TH,FR)</agent>") in block
    assert '<agent name="Weekly Report">open draft r-91bc44 to dana@company.com · Weekly status</agent>' in block

    get_trigger_service().update_trigger(trigger.id, agent_name="Morning routine", status="paused")
    assert '<agent name="Morning routine" />' in render_agent_directory("hi")


def _send(**arguments):
    return handle_tool_call("send_message_to_agent", arguments)


async def test_similar_new_name_is_held_once_then_created(isolated_data, captured_dispatches):
    get_agent_roster().ensure("Email to Sam Lee")
    turn = begin_turn()
    try:
        held = _send(agent_name="Reply to Sam Lee", instructions="say Thursday works")
        assert held.payload["status"] == "needs_confirmation"
        assert [a["agent_name"] for a in held.payload["existing_agents"]] == ["Email to Sam Lee"]
        assert get_agent_roster().get_agents() == ["Email to Sam Lee"]  # nothing created, nothing sent
        assert get_execution_agent_logs().list_agents() == []

        again = _send(agent_name="Reply to Sam Lee", instructions="say Thursday works")  # the IA insists
        assert again.payload["status"] == "submitted" and again.payload["new_agent_created"] is True
    finally:
        end_turn(turn)
    await drain()
    assert captured_dispatches == [("Reply to Sam Lee", "say Thursday works")]


@pytest.mark.parametrize("create_new", ["false", "", None, False])
async def test_create_new_must_really_be_true(isolated_data, captured_dispatches, create_new):
    get_agent_roster().ensure("Email to Sam Lee")
    result = _send(agent_name="Reply to Sam Lee", instructions="hi", create_new=create_new)
    assert result.payload["status"] == "needs_confirmation"  # bool("false") would have skipped the check
    created = _send(agent_name="Reply to Sam Lee", instructions="hi", create_new=True)
    assert created.payload["new_agent_created"] is True
    await drain()


async def test_different_people_are_not_held(isolated_data, captured_dispatches):
    get_agent_roster().ensure("Email to Sam Lee")
    result = _send(agent_name="Email to Sam Park", instructions="ask about the contract")
    assert result.payload["status"] == "submitted"
    await drain()


async def test_a_draft_id_points_to_the_agent_that_owns_it(isolated_data, captured_dispatches):
    roster = get_agent_roster()
    roster.ensure("Weekly Report")
    ExecutionAgent("Weekly Report").record_tool_execution(
        "gmail_create_draft", json.dumps({"recipient_email": "dana@company.com"}),
        json.dumps({"successful": True, "data": {"id": "r-91bc44"}}))
    result = _send(agent_name="Send status", instructions="send draft r-91bc44 now")
    assert result.payload["existing_agents"] == [{"agent_name": "Weekly Report", "why": ["owns draft r-91bc44"]}]
    await drain()


async def test_escaped_name_from_the_model_reaches_the_real_agent(isolated_data, fake_llm, captured_dispatches):
    get_agent_roster().ensure("Mom's birthday")

    def ia(call: LLMCall):
        if call.tool_results:
            return completion("")
        return completion("", [tool_call("send_message_to_agent", "c1", agent_name="Mom&#x27;s birthday",
                                         instructions="push the reminder to the 19th")])

    fake_llm.interaction = ia
    result = await InteractionAgentRuntime().execute("push mom's birthday reminder to the 19th")
    await drain()
    assert result.success
    assert captured_dispatches == [("Mom's birthday", "push the reminder to the 19th")]
    assert get_agent_roster().get_agents() == ["Mom's birthday"]
    assert "mom-x27-s-birthday" not in get_execution_agent_logs().list_agents()  # upstream's stray journal


def test_directory_falls_back_to_names_when_records_fail(isolated_data, monkeypatch):
    import sqlite3

    roster = get_agent_roster()
    roster.ensure("Dentist")
    roster.ensure("Email to Sam")

    def locked():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(roster, "records", locked)
    assert render_agent_directory("hi") == '<agent name="Dentist" />\n<agent name="Email to Sam" />'


def test_zero_open_cards_shows_none(isolated_data, monkeypatch, settings):
    monkeypatch.setattr(settings, "agent_directory_open_cards", 0)  # [-0:] would have shown every one
    get_agent_roster().ensure("Weekly Report")
    ExecutionAgent("Weekly Report").record_tool_execution(
        "gmail_create_draft", json.dumps({"recipient_email": "dana@company.com"}),
        json.dumps({"successful": True, "data": {"id": "r-91bc44"}}))
    assert render_agent_directory("hi") == '<agent name="Weekly Report" />'


async def test_agents_used_counts_real_dispatches(isolated_data, fake_llm, captured_dispatches):
    get_agent_roster().ensure("Email to Sam Lee")

    def ia(call: LLMCall):
        n = len(fake_llm.by_role("interaction"))
        if n == 1:  # a near-duplicate name: held, nothing sent
            return completion("", [tool_call("send_message_to_agent", "a1", agent_name="Reply to Sam Lee",
                                             instructions="thursday works")])
        if n == 2:
            return completion("", [tool_call("send_message_to_agent", "a2", agent_name="email to sam lee",
                                             instructions="thursday works")])
        return completion("")

    fake_llm.interaction = ia
    result = await InteractionAgentRuntime().execute("tell sam lee thursday works")
    await drain()
    assert captured_dispatches == [("Email to Sam Lee", "thursday works")]
    assert result.execution_agents_used == 1


async def test_routing_follows_reminder_ownership_when_it_moves(isolated_data, fake_llm, captured_dispatches):
    # Same request, same agent names and histories; only which agent owns the reminder changes.
    # Neither name mentions the gym, so the reminder on the card is the only evidence of ownership.
    import re

    roster = get_agent_roster()
    roster.ensure("Morning routine", purpose="Help me plan my mornings.")
    roster.ensure("Evening routine", purpose="Help me plan my evenings.")
    triggers = get_trigger_service()

    def card_reader(call: LLMCall):  # stands in for a model that routes on what the cards show
        if call.tool_results:
            return completion("")
        block = re.search(r"<active_agents>(.*?)</active_agents>", call.messages[0]["content"], re.S).group(1)
        owner = re.search(r'<agent name="([^"]+)">[^<]*gym', block).group(1)
        return completion("", [tool_call("send_message_to_agent", "c1", agent_name=owner,
                                         instructions="cancel the gym reminder")])

    fake_llm.interaction = card_reader
    first = triggers.create_trigger(agent_name="Morning routine", payload="Remind the user: gym time.",
                                    recurrence_rule="FREQ=WEEKLY;BYDAY=MO,WE,FR", start_time="2026-12-07T06:30:00")
    await InteractionAgentRuntime().execute("cancel my gym reminder")
    await drain()

    triggers.update_trigger(first.id, agent_name="Morning routine", status="paused")  # ownership moves
    triggers.create_trigger(agent_name="Evening routine", payload="Remind the user: gym time.",
                            recurrence_rule="FREQ=WEEKLY;BYDAY=MO,WE,FR", start_time="2026-12-07T18:30:00")
    await InteractionAgentRuntime().execute("cancel my gym reminder")
    await drain()

    assert [agent for agent, _ in captured_dispatches] == ["Morning routine", "Evening routine"]
    assert get_agent_roster().get_agents() == ["Morning routine", "Evening routine"]  # no duplicate created
