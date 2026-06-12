from __future__ import annotations

import asyncio
import logging
import sys

from .connectors import create_connector
from .config import load_config
from .hotkey import HotkeyListener
from .logger import setup_logging
from .tray import TrayApp

logger = logging.getLogger(__name__)

try:  # pragma: no cover - optional dependency
    import win32api  # type: ignore
    import win32event  # type: ignore
    import winerror  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    win32api = None
    win32event = None
    winerror = None

_SINGLE_INSTANCE_MUTEX = "Global\\WriteLLM_AI_Overlay"
_single_instance_mutex_handle = None

try:  # pragma: no cover - optional dependency
    import qasync  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    class _MissingModule:
        def __getattr__(self, _name: str):
            return self

        def __call__(self, *args, **kwargs):
            return None

        def __bool__(self) -> bool:
            return False

    qasync = _MissingModule()

try:  # pragma: no cover - optional dependency
    from PyQt6.QtWidgets import QApplication  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    class QApplication:  # type: ignore
        def __init__(self, *args, **kwargs):
            pass

        def setQuitOnLastWindowClosed(self, *_args, **_kwargs):
            pass


def _set_dpi_awareness() -> None:
    # Qt 6 manages DPI awareness on Windows; forcing it here can trigger
    # access-denied warnings in some environments.
    return None


def _acquire_single_instance_lock() -> bool:
    global _single_instance_mutex_handle

    if win32event is None or win32api is None or winerror is None:
        return True

    _single_instance_mutex_handle = win32event.CreateMutex(None, False, _SINGLE_INSTANCE_MUTEX)
    if _single_instance_mutex_handle is None:
        return True

    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        logger.warning("Another WriteLLM instance is already running; exiting.")
        return False

    return True


def main() -> int:
    _set_dpi_awareness()
    setup_logging()
    logger.info("AI Overlay starting")

    if not _acquire_single_instance_lock():
        return 0

    if not QApplication or not qasync:
        logger.error("PyQt6 and qasync are required to run the application")
        return 1

    config = load_config()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    connector = create_connector(config)

    tray = TrayApp(config=config, connector=connector)

    listener = HotkeyListener(hotkey=config.hotkey, callback=tray.on_hotkey)
    listener.start()

    logger.info("Ready — press %s in any window", config.hotkey)

    with loop:
        loop.run_forever()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())


