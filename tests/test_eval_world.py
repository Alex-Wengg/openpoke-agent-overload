"""Checks on the routing eval itself (evals/world.py, evals/mocks.py)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))

import mocks  # noqa: E402
from server.agents.interaction_agent.agent import SYSTEM_PROMPT  # noqa: E402
from server.agents.interaction_agent.tools import TOOL_SCHEMAS  # noqa: E402
from world import CASES, CORE, HOLDOUT, NEW, TAIL_ENTRIES, build_world  # noqa: E402

GENERIC_NAME_WORDS = {"email", "to", "reminder", "report", "weekly", "offer", "job", "routine", "morning",
                      "search", "flight", "receipts", "receipt", "booking", "dinner", "birthday", "draft"}


@pytest.mark.parametrize("n_agents", [10, 200, 1000])
@pytest.mark.parametrize("condition", ["in_window", "summarized"])
def test_world_is_deterministic_and_well_formed(n_agents, condition):
    world = build_world(n_agents, condition)
    assert world == build_world(n_agents, condition)
    names = {a.name for a in world.agents}
    assert len(names) == len(world.agents) == n_agents
    assert set(world.timeline) == names  # every agent worked at least once
    assert len(world.timeline) * 4 >= 100 + TAIL_ENTRIES  # enough history for a real fold

    tail = set(world.timeline[-TAIL_ENTRIES // 4:])
    for case in world.cases:
        for gold in case.gold:
            if gold == NEW:
                continue
            assert gold in names
            # the condition really controls whether the gold's result line is raw or folded
            assert (gold in tail) == (condition == "in_window")


def test_every_case_is_findable_from_its_own_result_line():
    world = build_world(10, "in_window")
    specs = {a.name: a for a in world.agents}
    for case in CASES:
        for gold in case.gold:
            if gold != NEW:
                evidence = f"{gold} {specs[gold].response}".lower()
                assert any(k in evidence for k in case.keys), case.id


def test_parse_payload_reads_upstream_prompt_shapes():
    user = (
        "<conversation_history>\n"
        "<conversation_summary>Weekdays 06:30 — gym reminder (active).</conversation_summary>\n"
        '<agent_message timestamp="2026-11-30 10:00:00">[SUCCESS] Email: Sam Lee: Draft r-1 ready.</agent_message>\n'
        "</conversation_history>\n\n"
        "<active_agents>\n"
        '<agent name="Mom&#x27;s birthday" />\n'
        '<agent name="Email: Sam Lee" />\n'
        "</active_agents>\n\n"
        "<new_user_message>\nsend it\n</new_user_message>"
    )
    view = mocks.parse_payload({"messages": [{"role": "system", "content": "You are OpenPoke"},
                                             {"role": "user", "content": user}]})
    assert [a.shown_name for a in view.agents] == ["Mom&#x27;s birthday", "Email: Sam Lee"]
    assert [a.name for a in view.agents] == ["Mom's birthday", "Email: Sam Lee"]
    assert view.result_lines == ["Email: Sam Lee"]  # a name containing ": " still resolves
    assert "gym reminder" in view.summary
    assert view.message == "send it"


def test_oracle_needs_an_identifying_key_not_just_a_generic_word():
    user = ('<active_agents>\n<agent name="Dentist Reminder" />\n<agent name="Morning routine" />\n</active_agents>'
            "<new_user_message>cancel my gym reminder</new_user_message>")
    payload = {"messages": [{"role": "user", "content": user}]}
    reply = mocks.respond("oracle", payload, keys=("gym",), hints=("reminder",))
    calls = reply["choices"][0]["message"]["tool_calls"]
    dispatched = [c for c in calls if c["function"]["name"] == "send_message_to_agent"]
    assert "Dentist Reminder" not in dispatched[0]["function"]["arguments"]


def test_no_eval_name_appears_in_the_prompt_or_tool_descriptions():
    # what the model reads before the world must not name an agent, person or company from the eval
    seen_by_model = (SYSTEM_PROMPT + json.dumps(TOOL_SCHEMAS)).lower()
    names = {a.name for a in CORE} | {k for c in CASES + HOLDOUT for k in c.keys if k.lower() not in GENERIC_NAME_WORDS}
    names |= {w for a in CORE for w in re.findall(r"[A-Z][a-z]+", a.name) if w.lower() not in GENERIC_NAME_WORDS}
    assert sorted(n for n in names if re.search(rf"\b{re.escape(n.lower())}\b", seen_by_model)) == []
