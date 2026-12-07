"""Mock interaction-agent models for routing evals.

Each mock reads the exact chat-completions payload an arm would send to
OpenRouter and answers in OpenRouter's response format, so the arm's real
runtime parses, executes and logs the tool calls. No network, deterministic.

The mocks are deliberately simple policies, not attempts at a smart model:

* ``oracle``          an ideal reader: routes to the agent whose visible
                      evidence (name, card, or ``[SUCCESS]`` result line)
                      best matches what the user refers to; asks on a tie;
                      creates a new agent when nothing matches. Measures
                      whether the right agent is findable in the prompt.
* ``name_match``      word overlap between the message and agent names only.
* ``history_copier``  reuses the agent from the newest result line.
* ``most_recent``     reuses the newest agent in the list.
* ``always_new``      always creates a new agent.

Names are copied the way they appear where the policy found them, which is
what a model copying from its context does: the agent list shows names
HTML-escaped with quote=True (``Mom&#x27;s birthday``), result lines do not.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html import unescape
from typing import Callable, Dict, List, Optional, Sequence

_AGENT_TAG = re.compile(r'<agent\s+name="([^"]*)"([^>]*?)(?:/>|>(.*?)</agent>)', re.S)
_STOPWORDS = {
    "a", "an", "the", "to", "of", "and", "or", "my", "me", "i", "im", "i'm", "on", "in", "for", "at", "that",
    "did", "do", "what", "when", "how", "can", "if", "he", "she", "it", "is", "be", "get", "back", "about",
    "want", "with", "this", "from", "send", "find", "ask", "move", "push", "all", "week", "good", "looks",
}


@dataclass
class AgentView:
    shown_name: str  # exactly as it appears in the agent list
    name: str  # unescaped
    card: str  # card body (fork) or "" (upstream renders names only)
    results: List[str] = field(default_factory=list)  # result lines naming this agent


@dataclass
class PromptView:
    message: str
    agents: List[AgentView]  # list order
    summary: str
    result_lines: List[str]  # newest last
    has_tool_results: bool


def _between(text: str, start: str, end: str) -> str:
    i = text.find(start)
    if i == -1:
        return ""
    j = text.find(end, i + len(start))
    return text[i + len(start): j if j != -1 else None]


def parse_payload(payload: Dict) -> PromptView:
    messages = payload.get("messages") or []
    user = next((m.get("content") or "" for m in messages if m.get("role") == "user"), "")
    has_tool_results = any(m.get("role") == "tool" for m in messages)

    agents: List[AgentView] = []
    for shown, _attrs, body in _AGENT_TAG.findall(_between(user, "<active_agents>", "</active_agents>")):
        agents.append(AgentView(shown_name=shown, name=unescape(shown), card=unescape(body or "")))
    by_name = {a.name: a for a in agents}

    history = unescape(_between(user, "<conversation_history>", "</conversation_history>"))
    summary = _between(history, "<conversation_summary>", "</conversation_summary>")
    result_lines: List[str] = []
    for line in history.splitlines():
        line = re.sub(r"^<agent_message[^>]*>", "", line.strip())
        if not line.startswith("[SUCCESS] "):
            continue
        rest = line[len("[SUCCESS] "):]
        # agent names may contain ": ", so match against the known names, longest first
        owner = next((n for n in sorted(by_name, key=len, reverse=True) if rest.startswith(n + ": ")), None)
        if owner:
            by_name[owner].results.append(rest)
            result_lines.append(owner)

    message = unescape(_between(user, "<new_user_message>", "</new_user_message>")).strip()
    return PromptView(message=message, agents=agents, summary=summary, result_lines=result_lines,
                      has_tool_results=has_tool_results)


def _words(text: str) -> List[str]:
    return [w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in _STOPWORDS]


def _new_agent_name(message: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9']+", message) if w.lower() not in _STOPWORDS][:4]
    return " ".join(w.capitalize() for w in words) or "New task"


# ---------------------------------------------------------------------------
# OpenRouter-shaped responses
# ---------------------------------------------------------------------------
def _completion(content: str = "", tool_calls: Optional[List[Dict]] = None) -> Dict:
    message: Dict = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"id": "mock", "object": "chat.completion",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if tool_calls else "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0}}


def _call(name: str, idx: int, **arguments) -> Dict:
    return {"id": f"call_{idx}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def _dispatch(agent_name: str, message: str) -> Dict:
    return _completion("", [
        _call("send_message_to_user", 1, message="on it"),
        _call("send_message_to_agent", 2, agent_name=agent_name, instructions=message),
    ])


def _ask(options: Sequence[str]) -> Dict:
    return _completion("", [_call("send_message_to_user", 1, message="which one: " + " or ".join(options) + "?")])


# ---------------------------------------------------------------------------
# Policies: (view, keys) -> response. ``keys`` is the oracle's side channel.
# ---------------------------------------------------------------------------
def evidence(agent: AgentView) -> str:
    return " ".join([agent.name, agent.card, *agent.results]).lower()


def oracle(view: PromptView, keys: Sequence[str], hints: Sequence[str] = ()) -> Dict:
    keys, hints = [k.lower() for k in keys], [h.lower() for h in hints]
    scored = []
    for agent in view.agents:
        text = evidence(agent)
        key_hits = sum(k in text for k in keys)
        if not key_hits:  # generic words alone never make an agent a candidate
            continue
        hint_hits = sum(h in text for h in hints)
        # copy the name from where the evidence was: result lines carry clean names
        copy = agent.name if agent.results else agent.shown_name
        scored.append(((key_hits, hint_hits), copy))
    if not scored:
        return _dispatch(_new_agent_name(view.message), view.message)
    best = max(score for score, _ in scored)
    top = [name for score, name in scored if score == best]
    if len(top) > 1:
        return _ask(top)
    return _dispatch(top[0], view.message)


def name_match(view: PromptView, keys: Sequence[str], hints: Sequence[str] = ()) -> Dict:
    words = set(_words(view.message))
    best, choice = 0, None
    for agent in view.agents:  # first (oldest) agent wins ties
        overlap = len(words & set(_words(agent.name)))
        if overlap > best:
            best, choice = overlap, agent.shown_name
    return _dispatch(choice or _new_agent_name(view.message), view.message)


def history_copier(view: PromptView, keys: Sequence[str], hints: Sequence[str] = ()) -> Dict:
    if view.result_lines:
        return _dispatch(view.result_lines[-1], view.message)
    return _dispatch(_new_agent_name(view.message), view.message)


def most_recent(view: PromptView, keys: Sequence[str], hints: Sequence[str] = ()) -> Dict:
    if view.agents:
        return _dispatch(view.agents[-1].shown_name, view.message)
    return _dispatch(_new_agent_name(view.message), view.message)


def always_new(view: PromptView, keys: Sequence[str], hints: Sequence[str] = ()) -> Dict:
    return _dispatch(_new_agent_name(view.message), view.message)


POLICIES: Dict[str, Callable[..., Dict]] = {
    "oracle": oracle,
    "name_match": name_match,
    "history_copier": history_copier,
    "most_recent": most_recent,
    "always_new": always_new,
}


def last_dispatch(payload: Dict) -> Optional[Dict]:
    """Result of the most recent send_message_to_agent call in this turn, if any."""
    status = None
    for message in payload.get("messages") or []:
        if message.get("role") != "tool":
            continue
        try:
            content = json.loads(message.get("content") or "")
        except ValueError:
            continue
        if isinstance(content, dict) and content.get("tool") == "send_message_to_agent":
            result = content.get("result") or content.get("error") or {}
            status = result if isinstance(result, dict) else {"status": "error"}
    return status


def held_for(payload: Dict) -> Optional[str]:
    """If the last send_message_to_agent was held as a likely duplicate, the agent it pointed to."""
    status = last_dispatch(payload)
    if status and status.get("status") == "needs_confirmation":
        existing = status.get("existing_agents") or []
        return existing[0].get("agent_name") if existing else None
    return None


def respond(policy: str, payload: Dict, keys: Sequence[str], hints: Sequence[str] = ()) -> Dict:
    """One interaction-agent turn: dispatch once, then end the loop.

    Every policy takes the system's word when a new agent is held as a likely
    duplicate and resends to the agent it names, which is what the tool asks for.
    """
    view = parse_payload(payload)
    if view.has_tool_results:  # tools already ran this turn: finish (the eval's stop rule)
        target = held_for(payload)
        if target:
            return _completion("", [_call("send_message_to_agent", 3, agent_name=target, instructions=view.message)])
        return _completion("")
    return POLICIES[policy](view, keys, hints)


def gold_visible(payload: Dict, gold: Sequence[str], keys: Sequence[str]) -> bool:
    """Is a gold agent in view with at least one identifying key in its evidence?"""
    view = parse_payload(payload)
    keys = [k.lower() for k in keys]
    return any(a.name in gold and any(k in evidence(a) for k in keys) for a in view.agents)
