from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Any


class _MissingModule:
    def __getattr__(self, _name: str) -> Any:
        return self

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return None

    def __bool__(self) -> bool:
        return False

try:  # pragma: no cover - optional dependency
    import keyboard  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    keyboard = _MissingModule()

try:  # pragma: no cover - optional dependency
    import win32gui  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    win32gui = _MissingModule()

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class CapturedFocus:
    """Snapshot of focus state at the moment the hotkey fired."""

    window_hwnd: int = 0
    window_title: str = ""
    control_hwnd: int = 0
    control_name: str = ""


class HotkeyListener:
    def __init__(self, hotkey: str, callback: Callable[[CapturedFocus], None]):
        self.hotkey = hotkey
        self.callback = callback
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not keyboard:
            logger.warning("keyboard package is unavailable; hotkey listener disabled")
            return
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        logger.info("Hotkey listener started: %s", self.hotkey)

    def _run(self) -> None:
        keyboard.add_hotkey(self.hotkey, self._on_hotkey, suppress=False)
        keyboard.wait()

    def _on_hotkey(self) -> None:
        try:
            focus = CapturedFocus()

            try:
                focus.window_hwnd = int(win32gui.GetForegroundWindow() or 0)
                focus.window_title = win32gui.GetWindowText(focus.window_hwnd)
            except Exception as exc:
                logger.debug("Could not capture foreground window: %s", exc)

            try:
                focus.control_hwnd = int(win32gui.GetFocus() or 0)
            except Exception:
                focus.control_hwnd = 0

            try:
                import uiautomation as auto  # type: ignore

                focused_ctrl = auto.GetFocusedControl()
                if focused_ctrl:
                    native_hwnd = getattr(focused_ctrl, "NativeWindowHandle", 0) or 0
                    focus.control_hwnd = int(native_hwnd) or focus.control_hwnd
                    focus.control_name = getattr(focused_ctrl, "Name", "") or ""
            except Exception as exc:
                logger.debug("Could not get focused control via UIA: %s", exc)

            logger.debug(
                "Hotkey fired: window=%r (hwnd=%s), control=%r (hwnd=%s)",
                focus.window_title,
                focus.window_hwnd,
                focus.control_name,
                focus.control_hwnd,
            )
            self.callback(focus)
        except Exception as exc:  # pragma: no cover - defensive logging
            logger.error("Hotkey handler error: %s", exc, exc_info=True)


