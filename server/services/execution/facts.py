"""What an execution agent owns or has seen, read from its tool calls and answers.

Pure functions; the roster stores the results. Ownership comes from writes (a
draft the agent created, a thread it replied on). "Seen" facts come from what
the agent reported back: contacts and threads named in its final answer.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, List, Optional

_WRITE_TOOLS = frozenset({"gmail_create_draft", "gmail_execute_draft", "gmail_delete_draft",
                          "gmail_reply_to_thread", "gmail_forward_email"})
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_GMAIL_ID = re.compile(r"\b[0-9a-f]{16}\b")


@dataclass(frozen=True)
class Fact:
    kind: str  # "draft" | "thread" | "contact"
    value: str  # draft id, thread id or email address
    label: str = ""  # short context, e.g. "to sam@acme.com · Re: Walkthrough"
    status: str = ""  # drafts only: "open" | "sent" | "deleted"
    source: str = "write"  # "write": the agent acted on it; "seen": named in its answer


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _find(obj: Any, *keys: str) -> Optional[str]:
    """First non-empty value under any of ``keys``, depth-first (Composio shapes vary)."""
    if isinstance(obj, dict):
        for key in keys:
            value = obj.get(key)
            if isinstance(value, (str, int)) and str(value):
                return str(value)
        for value in obj.values():
            found = _find(value, *keys)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find(item, *keys)
            if found:
                return found
    return None


def from_tool_call(tool: str, arguments: str, result: str) -> List[Fact]:
    """Facts from one successful tool call (arguments and result as the runtime logs them)."""
    if tool not in _WRITE_TOOLS:
        return []  # reads and triggers own nothing here; triggers are read live from their store
    args = _json(arguments)
    res = _json(result)
    if not isinstance(args, dict) or res is None:
        return []  # failed tools are logged with an error string, not JSON
    if isinstance(res, dict) and (res.get("successful") is False or (res.get("error") and not res.get("data"))):
        return []

    to = str(args.get("recipient_email") or "").strip()
    subject = str(args.get("subject") or "").strip()
    thread = _find(res, "threadId", "thread_id") or str(args.get("thread_id") or "").strip()
    facts: List[Fact] = []
    if tool == "gmail_create_draft":
        draft = _find(res, "draft_id", "id")
        label = " · ".join(part for part in (f"to {to}" if to else "", subject) if part)
        if draft:
            facts.append(Fact("draft", draft, label, "open"))
    elif tool in ("gmail_execute_draft", "gmail_delete_draft"):
        draft = str(args.get("draft_id") or "").strip()
        if draft:
            facts.append(Fact("draft", draft, status="sent" if tool == "gmail_execute_draft" else "deleted"))
    if thread:
        facts.append(Fact("thread", thread, subject))
    if to:
        facts.append(Fact("contact", to.lower()))
    return facts


def describe(fact: Fact) -> str:
    """One-line description of a fact, as shown to models."""
    if fact.kind == "draft":
        return f"{fact.status} draft {fact.value}" + (f" {fact.label}" if fact.label else "")
    if fact.kind == "thread":
        return f"thread {fact.value}" + (f" · {fact.label}" if fact.label else "")
    return fact.value


def describe_reminder(trigger) -> str:
    """One-line description of an active trigger (a TriggerRecord)."""
    # stored rules look like "DTSTART:...\nRRULE:FREQ=WEEKLY;BYDAY=MO"; the RRULE line is what matters
    rule = (trigger.recurrence_rule or "").split("RRULE:")[-1].strip().splitlines()
    rule = rule[0].replace("FREQ=", "") if rule else ""
    when = f"repeats {rule}" if rule else f"next {(trigger.next_trigger or '')[:16]}"
    return f"reminder {trigger.id}: {trigger.payload[:60]} ({when})"


def from_text(text: str) -> List[Fact]:
    """Contacts and Gmail thread/message ids an agent named in its answer."""
    facts = [Fact("contact", email.lower(), source="seen") for email in _EMAIL.findall(text or "")]
    facts += [Fact("thread", gmail_id, source="seen") for gmail_id in _GMAIL_ID.findall(text or "")]
    return list(dict.fromkeys(facts))


__all__ = ["Fact", "describe", "describe_reminder", "from_text", "from_tool_call"]
