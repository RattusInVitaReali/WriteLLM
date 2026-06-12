from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger(__name__)


class _MissingModule:
    def __getattr__(self, _name: str) -> Any:
        return self

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return None

    def __bool__(self) -> bool:
        return False


try:
    import psutil
except Exception:
    psutil = _MissingModule()

try:
    import win32gui
    import win32process
except Exception:
    win32gui = _MissingModule()
    win32process = _MissingModule()

try:
    import uiautomation as auto
except Exception:
    auto = _MissingModule()

try:
    from PIL import ImageGrab, ImageOps
except Exception:
    ImageGrab = _MissingModule()
    ImageOps = _MissingModule()

try:
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.graphics.imaging import (
        BitmapPixelFormat,
        SoftwareBitmap,
    )
except Exception:
    OcrEngine = None
    SoftwareBitmap = None
    BitmapPixelFormat = None

from .hotkey import CapturedFocus


@dataclass(slots=True)
class WindowCapture:
    focus: CapturedFocus
    window_title: str
    process_name: str
    rect: tuple[int, int, int, int]
    screenshot: Any

    extracted_text: str
    text_source: str


def _client_rect(hwnd: int) -> tuple[int, int, int, int]:
    client = win32gui.GetClientRect(hwnd)

    left_top = win32gui.ClientToScreen(hwnd, (0, 0))

    left = left_top[0]
    top = left_top[1]

    right = left + client[2]
    bottom = top + client[3]

    return left, top, right, bottom


def _uia_text(hwnd: int) -> str:
    if not auto:
        return ""

    try:
        root = auto.ControlFromHandle(hwnd)

        collected: list[str] = []
        seen: set[str] = set()

        def walk(control):
            try:
                name = (control.Name or "").strip()

                if name and name not in seen:
                    seen.add(name)
                    collected.append(name)
            except Exception:
                pass

            try:
                for child in control.GetChildren():
                    walk(child)
            except Exception:
                pass

        walk(root)

        return "\n".join(collected)

    except Exception:
        logger.exception("UI Automation extraction failed")
        return ""


def _pil_to_software_bitmap(img):
    """
    Convert PIL image -> SoftwareBitmap
    for Windows.Media.Ocr.
    """

    if SoftwareBitmap is None:
        return None

    try:
        rgba = img.convert("RGBA")

        width, height = rgba.size
        data = rgba.tobytes()

        bitmap = SoftwareBitmap(
            BitmapPixelFormat.RGBA8,
            width,
            height,
        )

        bitmap.copy_from_buffer(data)

        return bitmap

    except Exception:
        logger.exception("Failed converting image for Windows OCR")
        return None


async def _windows_ocr_async(img) -> str:
    if OcrEngine is None:
        return ""

    try:
        bitmap = _pil_to_software_bitmap(img)

        if bitmap is None:
            return ""

        engine = OcrEngine.try_create_from_user_profile_languages()

        if engine is None:
            return ""

        result = await engine.recognize_async(bitmap)

        if result is None:
            return ""

        return result.text or ""

    except Exception:
        logger.exception("Windows OCR failed")
        return ""


def _windows_ocr(img) -> str:
    try:
        return asyncio.run(_windows_ocr_async(img))
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                _windows_ocr_async(img)
            )
        finally:
            loop.close()


def _extract_text(hwnd: int, screenshot) -> tuple[str, str]:
    #
    # 1. UI Automation
    #
    text = _uia_text(hwnd)

    if len(text.strip()) > 100:
        return text, "uia"

    #
    # 2. Windows OCR
    #
    text = _windows_ocr(screenshot)

    if text.strip():
        return text, "windows_ocr"

    return "", "none"


def capture_window(
    focus: CapturedFocus,
) -> Optional[WindowCapture]:
    hwnd = focus.window_hwnd

    if not hwnd:
        return None

    if not win32gui:
        return None

    if not ImageGrab:
        return None

    try:
        if not win32gui.IsWindow(hwnd):
            return None

        if win32gui.IsIconic(hwnd):
            return None

        title = win32gui.GetWindowText(hwnd)

        process_name = "unknown"

        try:
            _, pid = (
                win32process.GetWindowThreadProcessId(hwnd)
            )

            if psutil:
                process_name = (
                    psutil.Process(pid).name()
                )
        except Exception:
            pass

        left, top, right, bottom = _client_rect(hwnd)

        if right <= left or bottom <= top:
            return None

        screenshot = ImageGrab.grab(
            bbox=(left, top, right, bottom),
            all_screens=True,
        )

        extracted_text, text_source = _extract_text(
            hwnd,
            screenshot,
        )

        logger.info(
            "Captured %r (%s), text_source=%s",
            title,
            process_name,
            text_source,
        )

        return WindowCapture(
            focus=focus,
            window_title=title,
            process_name=process_name,
            rect=(left, top, right, bottom),
            screenshot=screenshot,
            extracted_text=extracted_text,
            text_source=text_source,
        )

    except Exception:
        logger.exception(
            "capture_window failed for hwnd=%s",
            hwnd,
        )
        return None