"""Live model for the routing eval: one real model behind every arm, with recording.

Each arm builds its own OpenRouter-format chat-completions request; this module
sends it to one fixed model and returns an OpenRouter-format response, so the
arm's runtime is unchanged. Two providers:

* ``anthropic``   the Claude API through the official SDK (needs ANTHROPIC_API_KEY);
                  messages, tool calls and tool results are translated both ways,
                  and thinking blocks are carried across tool-call turns.
* ``openrouter``  the request is forwarded as-is with the model swapped in
                  (needs OPENROUTER_API_KEY).

Every response is recorded in a cassette keyed by a hash of (provider, model,
repeat, request), so a rerun or a reviewer without a key replays it for free.
``max_requests`` is a hard cap on real calls; nothing is sent past it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


class BudgetExhausted(RuntimeError):
    pass


class NotRecorded(KeyError):
    pass


def _canonical(payload: Dict) -> Dict:
    """The parts of a request that decide the answer."""
    return {"messages": payload.get("messages") or [], "tools": payload.get("tools") or []}


class LiveModel:
    def __init__(self, provider: str, model: str, cassette: Path, *, replay_only: bool = False,
                 max_requests: int = 300, min_interval: float = 0.0) -> None:
        if provider not in ("anthropic", "openrouter"):
            raise ValueError(provider)
        self.provider, self.model = provider, model
        self.cassette_path, self.replay_only = cassette, replay_only
        self.max_requests, self.min_interval = max_requests, min_interval
        self.requests = 0
        self.repeat = 0
        self.used: set = set()  # cassette keys this run needed (recorded or new)
        self._last_sent = 0.0
        self._recorded: Dict[str, Dict] = {}
        self._blocks: Dict[str, List[Dict]] = {}  # tool_use id -> the full Anthropic content of that turn
        if cassette.exists():
            for line in cassette.read_text().splitlines():
                entry = json.loads(line)
                self._recorded[entry["key"]] = entry
                self._remember_blocks(entry)
        self._client = None
        self._post = None  # the real httpx.AsyncClient.post, captured before the driver patches it
        self.api_key = os.environ.get("OPENROUTER_API_KEY", "")

    # -- cassette ----------------------------------------------------------------
    def key(self, payload: Dict) -> str:
        blob = json.dumps({"provider": self.provider, "model": self.model, "repeat": self.repeat,
                           "request": _canonical(payload)}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode()).hexdigest()

    def _remember_blocks(self, entry: Dict) -> None:
        blocks = entry.get("anthropic_content")
        for call in (entry["response"]["choices"][0]["message"].get("tool_calls") or []) if blocks else []:
            self._blocks[call["id"]] = blocks

    @staticmethod
    def prune(cassette: Path, keep: set) -> int:
        """Rewrite the cassette with only the entries in ``keep``; returns how many were dropped."""
        lines = cassette.read_text().splitlines() if cassette.exists() else []
        kept = [line for line in lines if json.loads(line)["key"] in keep]
        cassette.write_text("".join(line + "\n" for line in kept))
        return len(lines) - len(kept)

    def _record(self, entry: Dict) -> None:
        self._recorded[entry["key"]] = entry
        self._remember_blocks(entry)
        self.cassette_path.parent.mkdir(parents=True, exist_ok=True)
        with self.cassette_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")

    # -- entry point -------------------------------------------------------------
    async def complete(self, payload: Dict) -> Dict:
        key = self.key(payload)
        self.used.add(key)
        if key in self._recorded:
            return self._recorded[key]["response"]
        if self.replay_only:
            raise NotRecorded(key)
        if self.requests >= self.max_requests:
            raise BudgetExhausted(f"max_requests={self.max_requests} reached")
        wait = self._last_sent + self.min_interval - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_sent = time.monotonic()
        self.requests += 1
        if self.provider == "anthropic":
            response, blocks = await self._anthropic(payload)
        else:
            response, blocks = await self._openrouter(payload), None
        entry = {"key": key, "provider": self.provider, "model": self.model, "repeat": self.repeat,
                 "response": response}
        if blocks:
            entry["anthropic_content"] = blocks
        self._record(entry)
        return response

    # -- providers ---------------------------------------------------------------
    async def _openrouter(self, payload: Dict) -> Dict:
        import httpx

        body = dict(payload, model=self.model)
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient() as client:
            for attempt in range(4):
                resp = await self._post(client, "https://openrouter.ai/api/v1/chat/completions",
                                        headers=headers, json=body, timeout=120.0)
                if resp.status_code != 429 and resp.status_code < 500:
                    break
                await asyncio.sleep(10 * (attempt + 1))
            resp.raise_for_status()
            return resp.json()

    async def _anthropic(self, payload: Dict):
        import anthropic

        if self._client is None:
            self._client = anthropic.AsyncAnthropic(max_retries=4)
        system, messages, tools = self._to_anthropic(payload)
        msg = await self._client.messages.create(model=self.model, max_tokens=4096, system=system,
                                                 messages=messages, tools=tools)
        content = msg.to_dict()["content"]
        text = "".join(block.text for block in msg.content if block.type == "text")
        calls = [{"id": b.id, "type": "function", "function": {"name": b.name, "arguments": json.dumps(b.input)}}
                 for b in msg.content if b.type == "tool_use"]
        message: Dict[str, Any] = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = calls
        usage = msg.usage
        response = {
            "id": msg.id, "model": msg.model,
            "choices": [{"index": 0, "message": message, "finish_reason": msg.stop_reason}],
            "usage": {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                      "cache_read_input_tokens": usage.cache_read_input_tokens or 0,
                      "cache_creation_input_tokens": usage.cache_creation_input_tokens or 0},
        }
        return response, content

    def _to_anthropic(self, payload: Dict):
        """OpenRouter/OpenAI chat format -> (system, messages, tools) for the Messages API."""
        system = ""
        messages: List[Dict] = []
        for m in payload.get("messages") or []:
            role = m.get("role")
            if role == "system":
                system = m.get("content") or ""
            elif role == "user":
                messages.append({"role": "user", "content": m.get("content") or ""})
            elif role == "assistant":
                calls = m.get("tool_calls") or []
                blocks: Optional[List[Dict]] = self._blocks.get(calls[0]["id"]) if calls else None
                if blocks is None:  # a turn we did not produce (or no tool calls): rebuild it
                    blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
                    blocks += [{"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                                "input": json.loads(c["function"].get("arguments") or "{}")} for c in calls]
                if blocks:
                    messages.append({"role": "assistant", "content": blocks})
            elif role == "tool":
                result = {"type": "tool_result", "tool_use_id": m.get("tool_call_id"), "content": m.get("content") or ""}
                last = messages[-1] if messages else None
                if last and last["role"] == "user" and isinstance(last["content"], list):
                    last["content"].append(result)  # parallel tool results go back in one user turn
                else:
                    messages.append({"role": "user", "content": [result]})
        tools = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                  "input_schema": t["function"]["parameters"]} for t in payload.get("tools") or []]
        return system, messages, tools
