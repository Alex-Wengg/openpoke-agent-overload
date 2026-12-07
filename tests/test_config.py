"""Model settings: no role may default to a model OpenRouter no longer serves."""

from __future__ import annotations

import httpx

from server.config import DEFAULT_MODEL, Settings
from server.openrouter_client import request_chat_completion

RETIRED = {"anthropic/claude-sonnet-4"}  # 0 endpoints on OpenRouter as of 2026-12-02


def test_no_role_defaults_to_a_retired_model():
    settings = Settings()
    roles = {settings.interaction_agent_model, settings.execution_agent_model,
             settings.execution_agent_search_model, settings.summarizer_model, settings.email_classifier_model}
    assert not roles & RETIRED
    assert DEFAULT_MODEL not in RETIRED


async def test_requests_go_to_the_configured_base_url(monkeypatch, settings):
    seen = []

    async def post(client, url, **kwargs):
        seen.append(url)
        return httpx.Response(200, json={"choices": []}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(settings, "llm_base_url", "http://localhost:8080/v1/")
    await request_chat_completion(model="m", messages=[], api_key="k")
    assert seen == ["http://localhost:8080/v1/chat/completions"]
