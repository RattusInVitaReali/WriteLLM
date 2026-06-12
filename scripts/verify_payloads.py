from __future__ import annotations

import asyncio
from typing import Any

from ai_overlay.connectors import OllamaConnector


class _FakeResponse:
    def __init__(self, status_code: int, data: dict[str, Any]):
        self.status_code = status_code
        self._data = data
        self.text = str(data)

    @property
    def is_error(self) -> bool:
        return self.status_code >= 400

    def json(self) -> dict[str, Any]:
        return self._data


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def post(self, path: str, json: dict[str, Any]):
        self.calls.append({"path": path, "json": json})
        return _FakeResponse(200, {"message": {"content": "ok"}})


async def _run() -> None:
    connector = OllamaConnector(base_url="http://localhost:11434", model="llava", log_payload=True)
    client = _FakeClient()

    system_text = "SYSTEM CONTEXT: table users(id, name)"
    user_text = "Write a SQL query"
    image_b64 = "ZmFrZS1pbWFnZS1iNjQ="

    result = await connector._chat(client, system_text, user_text, image_b64)  # type: ignore[arg-type]
    assert result == "ok"
    assert len(client.calls) == 1

    payload = client.calls[0]["json"]
    messages = payload["messages"]

    assert len(messages) == 2, f"expected 2 messages, got {len(messages)}"
    assert messages[0]["role"] == "system"
    assert "SYSTEM CONTEXT" in messages[0]["content"]

    assert messages[1]["role"] == "user"
    assert messages[1]["content"] == user_text
    assert messages[1]["images"] == [image_b64]

    print("ok: system text + user text + image are all sent")


if __name__ == "__main__":
    asyncio.run(_run())

