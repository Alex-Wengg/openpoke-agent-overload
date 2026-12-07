"""The ``<active_agents>`` block: which execution agents the interaction agent sees.

Upstream listed every agent by bare name on every call, oldest first. Here the
list is bounded and ordered by activity (newest last), and the agents that
matter for this turn carry a short card of what they own:

* agents whose names or facts match the incoming message, up to
  ``agent_directory_matches`` (how an older, unlisted agent resurfaces);
* agents that own something open (an unsent draft, an active reminder), up
  to ``agent_directory_open_cards`` of the most recently active ones;
* then the most recently active agents by bare name, up to
  ``agent_directory_limit`` agents in total.

Everything comes from the roster's own records and the trigger store; no
model calls. ``owner_candidates`` reuses the same records to check, before a
new agent is created, whether an existing one already owns what it is about.
"""

from __future__ import annotations

import math
import re
from html import escape
from typing import Dict, List, Sequence, Tuple

from ...config import get_settings
from ...logging_config import logger
from ...services.execution import get_agent_roster
from ...services.execution.facts import Fact, describe as _describe, describe_reminder as _reminder, from_text
from ...services.execution.roster import AgentRecord, agent_key, plain_name
from ...services.triggers import get_trigger_service

_TERM = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "the and for you your with what when did does have has had can could would should will this that there "
    "their they them then than from into about over after before again just also any all some more need want "
    "get got let make know take send sent please thanks thank hey okay yes com net org www".split()
)
# words too common in agent names to make two names "the same agent"
_GENERIC_NAME_TERMS = frozenset(
    "email emails mail reply follow followup check update task search draft find request question note thread "
    "message reminder".split()
)
_DRAFT_ID = re.compile(r"\br-[0-9a-z]+\b", re.I)
_NOTE_CHARS = 100
_NOTES_PER_CARD = 4


def _terms(text: str) -> set:
    """Lowercase word terms, with plurals folded ("receipts" matches "receipt")."""
    terms = set()
    for t in _TERM.findall(text.lower()):
        if len(t) >= 5 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        if len(t) >= 3 and t not in _STOP:
            terms.add(t)
    return terms


def _attr(name: str) -> str:
    # Escape only what would break the attribute. Apostrophes stay as written, and a
    # name an older checkout stored escaped is shown plain, so what the model copies
    # back resolves to the agent.
    return escape(plain_name(name), quote=False).replace('"', "&quot;")


def _active_reminders(records: Sequence[AgentRecord]) -> Dict[str, List[str]]:
    names = {r.key: r.name for r in records}
    out: Dict[str, List[str]] = {}
    for trigger in get_trigger_service().list_active():
        owner = names.get(agent_key(trigger.agent_name))  # triggers are stored under the exact name
        if owner:
            out.setdefault(owner, []).append(_reminder(trigger))
    return out


def _match(text: str, records: Sequence[AgentRecord], facts: Dict[str, List[Fact]],
           reminders: Dict[str, List[str]], limit: int) -> Dict[str, List[str]]:
    """Agents whose names or facts share terms with ``text``, best first, with the matching notes."""
    terms = _terms(text)
    if not terms or limit <= 0:
        return {}
    docs: Dict[str, List[Tuple[set, str]]] = {}
    for record in records:
        parts = [(_terms(record.name), ""), (_terms(record.purpose), record.purpose)]
        parts += [(_terms(f"{f.value} {f.label}"), _describe(f)) for f in facts.get(record.name, [])]
        parts += [(_terms(note), note) for note in reminders.get(record.name, [])]
        docs[record.name] = parts
    # document frequency across agents, so rare terms ("priya") outweigh common ones ("reply")
    df: Dict[str, int] = {}
    for parts in docs.values():
        for term in set().union(*(p for p, _ in parts)) & terms:
            df[term] = df.get(term, 0) + 1
    scored = []
    for record in records:
        hit, notes = set(), []
        for part_terms, note in docs[record.name]:
            found = part_terms & terms
            if found:
                hit |= found
                if note and note not in notes:
                    notes.append(note)
        if hit:
            score = sum(math.log(1 + len(records) / df[t]) for t in hit)
            scored.append((score, record.last_seq, record.name, notes))
    scored.sort(reverse=True)
    return {name: notes for _, _, name, notes in scored[:limit]}


def render_agent_directory(latest_text: str) -> str:
    """The <active_agents> block; if the records can't be read, recent names only, like upstream."""
    try:
        return _render(latest_text)
    except Exception as exc:  # a directory problem must not fail the user's turn
        logger.warning(f"agent directory unavailable, listing recent names only: {exc}")
        names = get_agent_roster().get_agents()[-get_settings().agent_directory_limit:]
        return "\n".join(f'<agent name="{_attr(name)}" />' for name in names) or "None"


def _render(latest_text: str) -> str:
    roster = get_agent_roster()
    roster.load()
    records = roster.records()
    if not records:
        return "None"
    settings = get_settings()
    facts = roster.facts()
    reminders = _active_reminders(records)
    open_items: Dict[str, List[str]] = {}
    for name, items in facts.items():
        drafts = [_describe(f) for f in items if f.kind == "draft" and f.status == "open"]
        if drafts:
            open_items[name] = drafts
    for name, items in reminders.items():
        open_items.setdefault(name, []).extend(items)

    by_activity = sorted(records, key=lambda r: r.last_seq)  # oldest .. newest
    matches = _match(latest_text, by_activity, facts, reminders, settings.agent_directory_matches)
    cards = settings.agent_directory_open_cards
    open_cards = [r.name for r in by_activity if r.name in open_items][-cards:] if cards > 0 else []
    pinned = set(matches) | set(open_cards)
    room = max(settings.agent_directory_limit - len(pinned), 0)
    recent = [r.name for r in by_activity if r.name not in pinned][-room:] if room else []
    shown = pinned | set(recent)

    lines = []
    for record in by_activity:
        name = record.name
        if name not in shown:
            continue
        notes = list(open_items.get(name, [])) if name in pinned else []
        notes += [m for m in matches.get(name, []) if not any(m in n for n in notes)]
        if notes:
            body = " · ".join(note[:_NOTE_CHARS] for note in notes[:_NOTES_PER_CARD])
            lines.append(f'<agent name="{_attr(name)}">{escape(body, quote=False)}</agent>')
        else:
            lines.append(f'<agent name="{_attr(name)}" />')
    hidden = len(records) - len(shown)
    if hidden:
        lines.append(f'<hidden_agents count="{hidden}" />')
    return "\n".join(lines)


def owner_candidates(agent_name: str, instructions: str, limit: int = 3) -> List[Tuple[str, List[str]]]:
    """Existing agents a new agent would duplicate: (name, notes) pairs, strongest first.

    Two signals, both from the roster's records: an exact draft, thread or
    contact in the request that an existing agent has acted on, or a new name
    sharing at least two terms (and half its terms) with an existing name.
    People's names in free text never count on their own.
    """
    roster = get_agent_roster()
    text = f"{agent_name}\n{instructions}"
    found: Dict[str, List[str]] = {}
    for draft in _DRAFT_ID.findall(text):
        for owner in roster.owners("draft", draft):
            found.setdefault(owner, []).append(f"owns draft {draft}")
    for fact in from_text(text):
        for owner in roster.owners(fact.kind, fact.value):
            found.setdefault(owner, []).append(f"has written to {fact.value}" if fact.kind == "contact"
                                               else f"acted on thread {fact.value}")
    new_terms = _terms(agent_name) - _GENERIC_NAME_TERMS
    for record in roster.records():
        old_terms = _terms(record.name) - _GENERIC_NAME_TERMS
        shared = new_terms & old_terms
        if len(shared) >= 2 and len(shared) * 2 >= len(new_terms | old_terms):
            found.setdefault(record.name, []).append(f"similar name ({', '.join(sorted(shared))})")
    return list(found.items())[:limit]


__all__ = ["owner_candidates", "render_agent_directory"]
