"""One identity per agent, legacy roster.json import, and ownership facts."""

from __future__ import annotations

import json

import pytest

from server.agents.execution_agent.agent import ExecutionAgent
from server.services.execution import get_agent_roster, get_execution_agent_logs


def test_name_variants_resolve_to_one_agent(isolated_data):
    roster = get_agent_roster()
    assert roster.ensure("Email to Sharanjeet") == ("Email to Sharanjeet", True)
    for variant in ("email to sharanjeet", "Email: To Sharanjeet!", "Email-to-Sharanjeet "):
        assert roster.ensure(variant) == ("Email to Sharanjeet", False)
    assert roster.get_agents() == ["Email to Sharanjeet"]


def test_html_escaped_name_resolves_to_the_real_agent(isolated_data):
    # upstream rendered names with escape(quote=True); a model copying "Mom&#x27;s birthday"
    # created a second agent whose journal slug differed from the original's
    roster = get_agent_roster()
    roster.ensure("Mom's birthday")
    assert roster.resolve("Mom&#x27;s birthday") == "Mom's birthday"
    assert roster.ensure("Mom&#x27;s birthday") == ("Mom's birthday", False)


def test_reserved_and_empty_names_cannot_become_agents(isolated_data):
    roster = get_agent_roster()
    for name in ("???", "gmail-execution-agent", "Task_Email_Search"):
        with pytest.raises(ValueError):
            roster.ensure(name)
    assert roster.get_agents() == []


def test_legacy_roster_json_is_imported_once(isolated_data):
    path = isolated_data / "execution_agents" / "roster.json"
    path.write_text(json.dumps(["Email to Sam", "email to sam", "Dentist"]))
    get_execution_agent_logs().record_request("Dentist", "Remind me about the dentist on Dec 10.")

    roster = get_agent_roster()
    roster.load()
    # slug twins already shared one journal upstream; they fold into the first spelling
    assert roster.get_agents() == ["Email to Sam", "Dentist"]
    assert json.loads(path.read_text()) == ["Email to Sam", "Dentist"]
    assert {r.name: r.purpose for r in roster.records()}["Dentist"] == "Remind me about the dentist on Dec 10."

    roster.load()  # idempotent
    assert roster.get_agents() == ["Email to Sam", "Dentist"]


def test_unreadable_roster_json_is_quarantined_not_reset(isolated_data):
    roster = get_agent_roster()
    roster.ensure("Email to Sam")
    roster.ensure("Dentist")
    path = isolated_data / "execution_agents" / "roster.json"
    path.write_text('["Email to Sam", "Dent')  # torn write

    roster.load()
    assert roster.get_agents() == ["Email to Sam", "Dentist"]  # upstream reset this to []
    assert (isolated_data / "execution_agents" / "roster.json.corrupt").exists()
    assert json.loads(path.read_text()) == ["Email to Sam", "Dentist"]


def _draft_result(draft_id: str, thread: str) -> str:
    return json.dumps({"successful": True, "data": {"id": draft_id, "message": {"threadId": thread}}, "error": None})


def test_drafts_open_on_create_and_close_on_send(isolated_data):
    roster = get_agent_roster()
    roster.ensure("Weekly Report")
    agent = ExecutionAgent("Weekly Report")
    agent.record_tool_execution(
        "gmail_create_draft",
        json.dumps({"recipient_email": "dana@company.com", "subject": "Weekly status", "body": "..."}),
        _draft_result("r-91bc44", "18c2e5f6a7b8c9d0"),
    )
    facts = {(f.kind, f.value): f for f in roster.facts()["Weekly Report"]}
    assert facts[("draft", "r-91bc44")].status == "open"
    assert facts[("draft", "r-91bc44")].label == "to dana@company.com · Weekly status"
    assert ("thread", "18c2e5f6a7b8c9d0") in facts and ("contact", "dana@company.com") in facts
    assert roster.owners("draft", "r-91bc44") == ["Weekly Report"]

    agent.record_tool_execution("gmail_execute_draft", json.dumps({"draft_id": "r-91bc44"}), json.dumps({"successful": True}))
    facts = {(f.kind, f.value): f for f in roster.facts()["Weekly Report"]}
    assert facts[("draft", "r-91bc44")].status == "sent"


def test_failed_tools_and_reads_own_nothing(isolated_data):
    roster = get_agent_roster()
    roster.ensure("Inbox")
    agent = ExecutionAgent("Inbox")
    agent.record_tool_execution("gmail_create_draft", json.dumps({"recipient_email": "x@y.com"}), "Composio timeout")
    agent.record_tool_execution("task_email_search", json.dumps({"query": "offer"}),
                                json.dumps({"emails": [{"id": "18c2c41a9b0e7f12", "from": "priya@vercel.com"}]}))
    assert roster.facts().get("Inbox") is None


def test_what_an_agent_reports_is_seen_not_owned(isolated_data):
    roster = get_agent_roster()
    roster.ensure("Vercel Job Offer")
    before = {r.name: r.last_seq for r in roster.records()}["Vercel Job Offer"]
    ExecutionAgent("Vercel Job Offer").record_response(
        "Offer from Priya Nair (priya.nair@vercel.com), thread 18c2c41a9b0e7f12: decision due Dec 9.")
    facts = {(f.kind, f.value): f.source for f in roster.facts()["Vercel Job Offer"]}
    assert facts == {("contact", "priya.nair@vercel.com"): "seen", ("thread", "18c2c41a9b0e7f12"): "seen"}
    assert roster.owners("contact", "priya.nair@vercel.com") == []  # seen facts never gate creation
    record = {r.name: r for r in roster.records()}["Vercel Job Offer"]
    assert record.last_seq > before and record.runs == 1


def test_old_open_drafts_go_stale(isolated_data, monkeypatch, settings):
    # a draft sent or deleted in Gmail itself never reaches the agent's tools
    from server.agents.interaction_agent.directory import render_agent_directory
    from server.services.execution import roster as roster_module

    clock = [1_000_000.0]
    monkeypatch.setattr(roster_module, "_now", lambda: clock[0])
    get_agent_roster().ensure("Weekly Report")
    agent = ExecutionAgent("Weekly Report")
    agent.record_tool_execution("gmail_create_draft", json.dumps({"recipient_email": "dana@company.com"}),
                                json.dumps({"successful": True, "data": {"id": "r-1"}}))
    assert render_agent_directory("hi").startswith('<agent name="Weekly Report">open draft r-1')

    clock[0] += (settings.agent_open_draft_days + 1) * 86400
    assert render_agent_directory("hi") == '<agent name="Weekly Report" />'
    assert not any("r-1" in item for item in agent.open_items())


def test_saving_leaves_no_temp_files(isolated_data):
    roster = get_agent_roster()
    roster.ensure("Dentist")
    roster.ensure("Email to Sam")
    assert not list((isolated_data / "execution_agents").glob(".roster.json*.tmp"))


def test_open_items_find_reminders_under_another_spelling(isolated_data):
    from server.services.triggers import get_trigger_service

    get_agent_roster().ensure("Email to Sam")
    trigger = get_trigger_service().create_trigger(agent_name="email to sam", payload="Follow up with Sam",
                                                   start_time="2026-12-20T09:00:00")
    items = ExecutionAgent("Email to Sam").open_items()
    assert any(item.startswith(f"reminder {trigger.id}: Follow up with Sam") for item in items)
