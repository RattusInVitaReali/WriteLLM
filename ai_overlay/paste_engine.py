from __future__ import annotations

import asyncio
import logging


class _MissingModule:
    def __getattr__(self, _name: str):
        return self

    def __call__(self, *args, **kwargs):
        return None

    def __bool__(self) -> bool:
        return False

try:  # pragma: no cover - optional dependency
    import win32api  # type: ignore
    import win32clipboard  # type: ignore
    import win32con  # type: ignore
    import win32gui  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    win32api = _MissingModule()
    win32clipboard = _MissingModule()
    win32con = _MissingModule()
    win32gui = _MissingModule()

logger = logging.getLogger(__name__)

VK_CONTROL = 0x11
VK_V = 0x56


def _get_clipboard_text() -> tuple[bool, str]:
    if not win32clipboard:
        return False, ""
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                return True, win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
    except Exception as exc:
        logger.debug("Could not read clipboard: %s", exc)
    return False, ""


def _set_clipboard_text(text: str) -> None:
    if not win32clipboard:
        return
    try:
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
        finally:
            win32clipboard.CloseClipboard()
    except Exception as exc:
        logger.debug("Could not set clipboard: %s", exc)


def _send_ctrl_v() -> None:
    if not win32api or not win32con:
        return
    win32api.keybd_event(VK_CONTROL, 0, 0, 0)
    win32api.keybd_event(VK_V, 0, 0, 0)
    win32api.keybd_event(VK_V, 0, win32con.KEYEVENTF_KEYUP, 0)
    win32api.keybd_event(VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)


def _send_wm_paste(control_hwnd: int) -> None:
    if not win32gui or not win32con or not control_hwnd:
        return
    try:
        win32gui.SendMessage(control_hwnd, win32con.WM_PASTE, 0, 0)
    except Exception as exc:
        logger.debug("WM_PASTE failed: %s", exc)


async def paste_response(
    response_text: str,
    window_hwnd: int,
    control_hwnd: int,
    *,
    paste_method: str = "ctrl_v",
    restore_delay_ms: int = 500,
) -> None:
    logger.info(
        "Pasting %s chars into hwnd=%s, control_hwnd=%s via %s",
        len(response_text),
        window_hwnd,
        control_hwnd,
        paste_method,
    )

    had_clipboard_text, saved_clipboard = _get_clipboard_text()
    _set_clipboard_text(response_text)

    await asyncio.sleep(0.1)

    try:
        if win32gui and win32con and window_hwnd:
            if win32gui.IsWindow(window_hwnd):
                try:
                    win32gui.ShowWindow(window_hwnd, win32con.SW_SHOW)
                except Exception:
                    pass
                try:
                    win32gui.SetForegroundWindow(window_hwnd)
                except Exception as exc:
                    logger.debug("SetForegroundWindow failed: %s", exc)

                if control_hwnd and win32gui.IsWindow(control_hwnd):
                    try:
                        win32gui.SetFocus(control_hwnd)
                    except Exception:
                        pass
                    await asyncio.sleep(0.05)
            else:
                logger.warning("Original window hwnd=%s no longer valid", window_hwnd)
    except Exception as exc:
        logger.error("Could not restore focus: %s", exc)

    if paste_method == "wm_paste":
        _send_wm_paste(control_hwnd)
    else:
        _send_ctrl_v()
    logger.info("Paste action sent")

    async def _restore() -> None:
        await asyncio.sleep(restore_delay_ms / 1000)
        if win32clipboard:
            try:
                win32clipboard.OpenClipboard()
                try:
                    win32clipboard.EmptyClipboard()
                    if had_clipboard_text:
                        win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, saved_clipboard)
                finally:
                    win32clipboard.CloseClipboard()
            except Exception as exc:
                logger.debug("Clipboard restore failed: %s", exc)
        logger.debug("Clipboard restored")

    asyncio.create_task(_restore())


