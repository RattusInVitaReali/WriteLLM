from __future__ import annotations

import asyncio
from pathlib import Path

from ai_overlay.connectors import OllamaConnector


class _FakeResponse:
    def __init__(self):
        self.status_code = 200
        self.text = "ok"

    @property
    def is_error(self) -> bool:
        return False

    def json(self):
        return {"message": {"content": "ok"}}


class _FakeClient:
    async def post(self, path, json):
        return _FakeResponse()


async def _run() -> None:
    log_file = Path("tmp_prompt_log_test.log")
    if log_file.exists():
        log_file.unlink()

    connector = OllamaConnector(
        base_url="http://localhost:11434",
        model="llava",
        log_payload=True,
        prompt_log_file=str(log_file),
    )
    await connector._chat(  # type: ignore[arg-type]
        _FakeClient(),  # type: ignore[arg-type]
        "SYSTEM TEXT",
        "USER TEXT",
        "ZmFrZQ==",
    )

    assert log_file.exists(), "prompt log file was not created"
    content = log_file.read_text(encoding="utf-8")
    assert "timestamp:" in content
    assert "provider: ollama" in content
    assert "model: llava" in content
    assert "--- system prompt ---" in content and "SYSTEM TEXT" in content
    assert "--- user prompt ---" in content and "USER TEXT" in content

    print("ok: full prompt log entry written")
    log_file.unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(_run())


