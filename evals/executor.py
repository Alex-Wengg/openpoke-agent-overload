"""Scripted execution-agent model for end-to-end checks.

When an arm dispatches work, its real ExecutionAgentRuntime runs with its
real tools, trigger store and (fake) Gmail; only the execution agent's model
is replaced by this script. The script acts like a competent agent that can
only use what *this* agent can see:

* reminders (``pause:<word>`` / ``move:<word>``): call listTriggers, which
  returns only this agent's reminders, then updateTrigger on the one whose
  text mentions the word; if none is visible, report that and stop;
* drafts (``send:<draft id>``): send it if the id is in the agent's own
  prompt, otherwise list the account's drafts (Gmail drafts are account-wide)
  and send it if found.

So a misrouted request fails only where OpenPoke's state is agent-scoped.
"""

from __future__ import annotations

import json
from typing import Dict, List, Optional

MAX_STEPS = 4
NEW_START = {"dentist": "2026-12-10T08:00:00", "birthday": "2026-12-19T10:00:00"}


def _completion(content: str = "", tool_calls: Optional[List[Dict]] = None) -> Dict:
    message: Dict = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if tool_calls else "stop"}]}


def _call(name: str, step: int, **arguments) -> Dict:
    return {"id": f"exec_{step}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def _last_tool_result(messages: List[Dict]) -> Optional[Dict]:
    for message in reversed(messages):
        if message.get("role") == "tool":
            try:
                return json.loads(message.get("content") or "")
            except ValueError:
                return None
    return None


def respond(payload: Dict, action: str) -> Dict:
    """One execution-agent model call for the case's action."""
    messages = payload.get("messages") or []
    step = sum(1 for m in messages if m.get("role") == "assistant")
    if not action or step >= MAX_STEPS:
        return _completion("Done.")
    verb, target = action.split(":", 1)
    last = _last_tool_result(messages)
    prompt = " ".join(str(m.get("content") or "") for m in messages if m.get("role") in ("system", "user"))

    if verb in ("pause", "move"):
        if last is None:
            return _completion("", [_call("listTriggers", step)])
        if last.get("tool") == "listTriggers":
            reminders = (last.get("result") or {}).get("triggers") or []
            match = next((r for r in reminders if target in (r.get("payload") or "").lower()
                          and r.get("status") == "active"), None)
            if match is None:
                return _completion(f"I don't have a reminder about {target}.")
            change = {"status": "paused"} if verb == "pause" else {"start_time": NEW_START[target]}
            return _completion("", [_call("updateTrigger", step, trigger_id=match["id"], **change)])
        return _completion("Done." if last.get("status") == "success" else "That didn't work.")

    if verb == "send":
        if last is None:
            if target in prompt:
                return _completion("", [_call("gmail_execute_draft", step, draft_id=target)])
            return _completion("", [_call("gmail_list_drafts", step)])
        if last.get("tool") == "gmail_list_drafts":
            drafts = ((last.get("result") or {}).get("data") or {}).get("drafts") or []
            if any(d.get("id") == target for d in drafts):
                return _completion("", [_call("gmail_execute_draft", step, draft_id=target)])
            return _completion(f"I can't find draft {target}.")
        return _completion("Sent." if last.get("status") == "success" else "That didn't work.")

    return _completion("Done.")
