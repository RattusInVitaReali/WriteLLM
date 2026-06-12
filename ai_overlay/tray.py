from __future__ import annotations

import asyncio
import base64
import io
import logging
from pathlib import Path
from functools import partial
from typing import Optional

from .connectors import LLMConnector
from .capture import WindowCapture, capture_window
from .hotkey import CapturedFocus
from .paste_engine import paste_response
from .prompt_bar import PromptBar, QT_AVAILABLE
from .text_extraction import extract_text

logger = logging.getLogger(__name__)

try:  # pragma: no cover - optional dependency
    from PyQt6.QtCore import QObject, pyqtSignal
    from PyQt6.QtGui import QColor, QIcon, QPixmap
    from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
except Exception:  # pragma: no cover - optional dependency
    QObject = object  # type: ignore

    class _Signal:
        def __init__(self) -> None:
            self._callbacks = []

        def connect(self, callback):
            self._callbacks.append(callback)

        def emit(self, *args, **kwargs):
            for callback in list(self._callbacks):
                callback(*args, **kwargs)

    def pyqtSignal(*_args, **_kwargs):  # type: ignore
        return _Signal()

    class QColor:  # type: ignore
        def __init__(self, *_args, **_kwargs):
            pass

    class QIcon:  # type: ignore
        def __init__(self, *_args, **_kwargs):
            pass

    class QPixmap:  # type: ignore
        def __init__(self, *_args, **_kwargs):
            pass

        def fill(self, *_args, **_kwargs):
            pass

    class QApplication:  # type: ignore
        @staticmethod
        def quit() -> None:
            return None

    class QMenu:  # type: ignore
        def addAction(self, *_args, **_kwargs):
            class _Action:
                def setEnabled(self, *_a, **_k):
                    return None

            return _Action()

        def addSeparator(self):
            return None

    class QSystemTrayIcon:  # type: ignore
        class MessageIcon:
            Warning = 1

        def __init__(self, *_args, **_kwargs):
            pass

        def setToolTip(self, *_args, **_kwargs):
            pass

        def setContextMenu(self, *_args, **_kwargs):
            pass

        def show(self):
            pass

        def showMessage(self, *_args, **_kwargs):
            pass


DEFAULT_SYSTEM_PROMPT = """You are an AI assistant embedded in a Windows productivity tool.
The user is working in: {window_title} ({process_name})

A screenshot of their window is attached to this message.
Text extracted from the window via {method}:
---
{extracted_text}
---

The user will give a short instruction. Produce exactly the content they asked for.

Rules:
- Output ONLY the requested content. No preamble, no explanation, no markdown code fences.
- Use the actual names, values, schemas visible in the screenshot and extracted text.
- If the request is ambiguous, make a sensible assumption and proceed.
- The output will be pasted directly into the user's editor — make it paste-ready.
"""


def _build_system_prompt(capture: WindowCapture, extracted_text: str, method: str) -> str:
    return DEFAULT_SYSTEM_PROMPT.format(
        window_title=capture.window_title,
        process_name=capture.process_name,
        method=method,
        extracted_text=extracted_text[:6000],
    )


def _encode_screenshot(capture: WindowCapture) -> str:
    buf = io.BytesIO()
    capture.screenshot.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


if QT_AVAILABLE and isinstance(QObject, type):
    class TrayApp(QObject):
        _trigger = pyqtSignal(object)

        def __init__(self, config, connector: LLMConnector):
            super().__init__()
            self.config = config
            self.connector = connector
            self._active_bar: Optional[PromptBar] = None
            self._current_task: asyncio.Task | None = None

            self._trigger.connect(self._on_trigger_qt)

            self.tray = QSystemTrayIcon(self._load_icon())
            self.tray.setToolTip(f"AI Assistant  ({config.hotkey})")

            menu = QMenu()
            menu.addAction(f"Hotkey: {config.hotkey}").setEnabled(False)
            menu.addSeparator()
            menu.addAction("Quit", QApplication.quit)
            self.tray.setContextMenu(menu)
            self.tray.show()

        def _load_icon(self) -> QIcon:
            icon_path = Path(__file__).resolve().parent / "assets" / "icon.png"
            if icon_path.exists():
                return QIcon(str(icon_path))
            px = QPixmap(32, 32)
            px.fill(QColor("#2d5a8e"))
            return QIcon(px)

        def on_hotkey(self, focus: CapturedFocus) -> None:
            self._trigger.emit(focus)

        def _on_trigger_qt(self, focus: CapturedFocus) -> None:
            if self._active_bar and self._active_bar.isVisible():
                self._active_bar.raise_()
                self._active_bar.activateWindow()
                return
            if self._current_task and not self._current_task.done():
                return
            self._current_task = asyncio.create_task(self._run_flow(focus))
            self._current_task.add_done_callback(lambda _task: setattr(self, "_current_task", None))

        async def _run_flow(self, focus: CapturedFocus) -> None:
            capture = await asyncio.get_running_loop().run_in_executor(None, capture_window, focus)
            if capture is None:
                if getattr(self.config, "show_notifications", True):
                    self.tray.showMessage(
                        "AI Assistant",
                        "Could not capture the window. Is it minimized?",
                        QSystemTrayIcon.MessageIcon.Warning,
                        2500,
                    )
                return

            extraction = await asyncio.get_running_loop().run_in_executor(
                None,
                partial(
                    extract_text,
                    focus.window_hwnd,
                    capture.screenshot,
                    max_text_length=self.config.max_text_length,
                ),
            )

            bar = PromptBar(
                window_title=capture.window_title,
                process_name=capture.process_name,
                extraction_method=extraction["method"],
            )
            self._active_bar = bar

            prompt_text = await self._wait_for_prompt(bar)
            if prompt_text is None:
                self._active_bar = None
                return

            bar.set_loading()
            system_prompt = _build_system_prompt(capture, extraction["text"], extraction["method"])
            image_b64 = _encode_screenshot(capture)

            try:
                response = await self.connector.complete(
                    system=system_prompt,
                    user_text=prompt_text,
                    image_b64=image_b64,
                )
            except Exception as exc:
                logger.error("API error: %s", exc, exc_info=True)
                await self._paste_query_fallback(prompt_text, focus, str(exc))
                return

            if not response.strip():
                logger.warning("Empty response from provider %s; pasting original query instead", getattr(self.config, "provider", "anthropic"))
                await self._paste_query_fallback(prompt_text, focus, "Empty response from model")
                return

            bar.set_success()
            self._active_bar = None

            await paste_response(
                response_text=response,
                window_hwnd=focus.window_hwnd,
                control_hwnd=focus.control_hwnd,
                paste_method=getattr(self.config, "paste_method", "ctrl_v"),
                restore_delay_ms=self.config.clipboard_restore_delay_ms,
            )

        async def _wait_for_prompt(self, bar: PromptBar) -> Optional[str]:
            loop = asyncio.get_running_loop()
            future: asyncio.Future = loop.create_future()

            def on_submitted(text: str) -> None:
                if not future.done():
                    future.set_result(text)

            def on_cancelled() -> None:
                if not future.done():
                    future.set_result(None)

            bar.submitted.connect(on_submitted)
            bar.cancelled.connect(on_cancelled)
            bar.show()
            bar.raise_()
            bar.activateWindow()

            return await future

        async def _paste_query_fallback(self, prompt_text: str, focus: CapturedFocus, reason: str) -> None:
            if getattr(self.config, "show_notifications", True):
                self.tray.showMessage(
                    "AI Assistant",
                    "Generation failed; pasted your query instead.",
                    QSystemTrayIcon.MessageIcon.Warning,
                    2500,
                )

            logger.info("Fallback paste due to generation issue: %s", reason)
            if self._active_bar is not None:
                try:
                    self._active_bar.close()
                except Exception:
                    pass
            self._active_bar = None

            await paste_response(
                response_text=prompt_text,
                window_hwnd=focus.window_hwnd,
                control_hwnd=focus.control_hwnd,
                paste_method=getattr(self.config, "paste_method", "ctrl_v"),
                restore_delay_ms=self.config.clipboard_restore_delay_ms,
            )
else:
    class TrayApp:
        def __init__(self, config, connector: LLMConnector):
            self.config = config
            self.connector = connector
            self._active_bar: Optional[PromptBar] = None
            self.tray = QSystemTrayIcon()

        def on_hotkey(self, focus: CapturedFocus) -> None:
            logger.warning("Qt is unavailable; ignoring hotkey event")

        def _on_trigger_qt(self, focus: CapturedFocus) -> None:
            self.on_hotkey(focus)


