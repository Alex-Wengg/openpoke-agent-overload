"""Route-level check through FastAPI's TestClient.

Startup hooks run (trigger scheduler + Gmail watcher start and idle because no
Gmail user is connected). TestClient is in-process ASGI, so the socket guard
stays on.
"""

from fastapi.testclient import TestClient

from server.app import app
from server.services.conversation import get_conversation_log
from server.services.execution import get_agent_roster


def test_history_and_clear(isolated_data):
    get_conversation_log().record_user_message("hi")
    get_conversation_log().record_reply("hey")
    get_agent_roster().add_agent("Old agent")

    with TestClient(app) as client:
        history = client.get("/api/v1/chat/history").json()["messages"]
        assert [m["role"] for m in history] == ["user", "assistant"]

        assert client.delete("/api/v1/chat/history").status_code == 200
        assert client.get("/api/v1/chat/history").json()["messages"] == []

    assert get_agent_roster().get_agents() == []
