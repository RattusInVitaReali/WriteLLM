# AI Overlay Assistant — Architecture & Implementation Guide (v2)

> **Purpose:** Complete implementation specification for a single-shot AI prompt bar on Windows.
> Written for an AI coding agent. No prior context assumed. Follow sections in order.

---

## Table of Contents

1. [What We Are Building](#1-what-we-are-building)
2. [Tech Stack](#2-tech-stack)
3. [Project Structure](#3-project-structure)
4. [Dependencies & Environment Setup](#4-dependencies--environment-setup)
5. [Module 1 — Global Hotkey Listener](#5-module-1--global-hotkey-listener)
6. [Module 2 — Window & Focus Capture](#6-module-2--window--focus-capture)
7. [Module 3 — Text Extraction Pipeline](#7-module-3--text-extraction-pipeline)
8. [Module 4 — Prompt Bar UI](#8-module-4--prompt-bar-ui)
9. [Module 5 — Anthropic API Client](#9-module-5--anthropic-api-client)
10. [Module 6 — Paste-Back Engine](#10-module-6--paste-back-engine)
11. [Module 7 — System Tray & Orchestration](#11-module-7--system-tray--orchestration)
12. [Module 8 — Configuration](#12-module-8--configuration)
13. [Wiring Everything Together — main.py](#13-wiring-everything-together--mainpy)
14. [Per-App Compatibility Notes](#14-per-app-compatibility-notes)
15. [Error Handling Strategy](#15-error-handling-strategy)
16. [Packaging for Distribution](#16-packaging-for-distribution)
17. [Known Limitations & Future Work](#17-known-limitations--future-work)

---

## 1. What We Are Building

A persistent Windows background app (system tray) that turns any text box or editor into an
AI-powered input field via a global hotkey.

### Core Flow

```
1. User is in Kusto Explorer, cursor is in the query editor
2. User presses Ctrl+Shift+Space
3. App immediately captures:
     - The HWND of the focused window
     - The HWND of the focused control (the specific text box) within it
     - A screenshot of the window
     - All extractable text from the window
4. A small prompt bar appears in the center of the screen (like a Spotlight / Alfred bar)
5. User types their request:
     "KQL query that finds average, min, max and p50 latency per region"
6. User presses Enter
7. Prompt bar shows a loading spinner while Claude generates the response
8. When response is ready:
     a. Prompt bar closes
     b. Focus is restored to the original window + control
     c. Response is placed in the clipboard
     d. Ctrl+V is sent to paste it into the text box
     e. Clipboard is restored to its prior content after 500ms
```

### What this is NOT

- Not a chat interface. No conversation history. Each invocation is independent.
- Not a floating overlay that stays open. It opens, accepts one prompt, pastes, and closes.
- No "copy response" button needed — the response goes directly where the cursor was.

---

## 2. Tech Stack

| Concern | Library | Notes |
|---|---|---|
| Global hotkey | `keyboard` | Background thread, works across all apps |
| Window/focus detection | `pywin32` (`win32gui`, `win32api`, `win32con`) | Win32 API |
| Screenshot | `Pillow` (`ImageGrab`) | Captures specific window rect |
| UI Automation text + focus | `uiautomation` | Walks accessibility tree; also identifies focused control |
| OCR fallback | `winrt` (`windows.media.ocr`) | Built-in Windows 10/11 OCR |
| Prompt bar UI | `PyQt6` | Minimal frameless input bar |
| LLM API | `anthropic` | Async SDK with streaming |
| Clipboard management | `pyperclip` + `pywin32` | Save/restore clipboard around paste |
| Paste simulation | `pywin32` (`win32api.keybd_event`) | Send Ctrl+V after restoring focus |
| System tray | `PyQt6` (`QSystemTrayIcon`) | Always-running background presence |
| Async/Qt bridge | `qasync` | Bridges Qt event loop with asyncio |
| Configuration | `tomllib` (stdlib) + `tomli-w` | TOML config file |
| Logging | stdlib `logging` | Rotating file handler |

**Python version: 3.11+**

---

## 3. Project Structure

```
ai_overlay/
├── main.py               # Entry point
├── config.toml           # User-editable config (auto-created on first run)
├── config.py             # Config loader / dataclass
├── hotkey.py             # Global hotkey listener (background thread)
├── capture.py            # Window + focused control capture + screenshot
├── text_extraction.py    # UIA + OCR text extraction pipeline
├── prompt_bar.py         # PyQt6 prompt bar UI (the single input dialog)
├── api_client.py         # Anthropic API wrapper (streaming)
├── paste_engine.py       # Clipboard save/restore + paste-back logic
├── tray.py               # System tray icon, menu, orchestration
├── logger.py             # Logging setup
├── assets/
│   └── icon.png          # 32×32 tray icon
└── requirements.txt
```

---

## 4. Dependencies & Environment Setup

### requirements.txt

```
anthropic>=0.25.0
keyboard>=0.13.5
pywin32>=306
psutil>=5.9.0
Pillow>=10.0.0
uiautomation>=2.0.18
PyQt6>=6.6.0
qasync>=0.27.0
pyperclip>=1.8.2
tomli-w>=1.0.0
winrt-runtime>=2.0.0
winrt-windows.media.ocr>=2.0.0
winrt-windows.graphics.imaging>=2.0.0
winrt-windows.storage.streams>=2.0.0
```

### Setup

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

### API Key

```bash
setx ANTHROPIC_API_KEY "sk-ant-..."
# OR add  api_key = "sk-ant-..."  to config.toml
```

### Java Access Bridge (DBeaver and other Java apps)

Run once in an elevated (admin) Command Prompt, then restart the Java app:

```
jabswitch -enable
```

---

## 5. Module 1 — Global Hotkey Listener

**File: `hotkey.py`**

### Critical Detail

The HWND of the focused window **and** the HWND of the focused control within it must be
captured at the instant the hotkey fires — before the prompt bar window steals focus.
Once the prompt bar opens, `GetForegroundWindow()` and `GetFocus()` will return the prompt
bar's handles, not the user's original app.

```python
# hotkey.py
import threading
import logging
import win32gui
import win32api
import win32con
import uiautomation as auto
import keyboard

logger = logging.getLogger(__name__)


class CapturedFocus:
    """Snapshot of focus state at the moment the hotkey fired."""
    def __init__(self):
        self.window_hwnd: int = 0       # Top-level window HWND
        self.window_title: str = ""
        self.control_hwnd: int = 0      # Focused child control HWND (0 if unknown)
        self.control_name: str = ""     # UIA Name of the focused control


class HotkeyListener:
    def __init__(self, hotkey: str, callback):
        """
        Args:
            hotkey: keyboard library string, e.g. "ctrl+shift+space"
            callback: callable(focus: CapturedFocus) — called from background thread
        """
        self.hotkey = hotkey
        self.callback = callback

    def start(self):
        t = threading.Thread(target=self._run, daemon=True)
        t.start()
        logger.info(f"Hotkey listener started: {self.hotkey}")

    def _run(self):
        keyboard.add_hotkey(self.hotkey, self._on_hotkey, suppress=False)
        keyboard.wait()

    def _on_hotkey(self):
        try:
            focus = CapturedFocus()

            # Capture top-level window
            focus.window_hwnd = win32gui.GetForegroundWindow()
            focus.window_title = win32gui.GetWindowText(focus.window_hwnd)

            # Capture focused control using UIA (more reliable than GetFocus for cross-process)
            try:
                focused_ctrl = auto.GetFocusedControl()
                if focused_ctrl:
                    focus.control_hwnd = focused_ctrl.NativeWindowHandle
                    focus.control_name = focused_ctrl.Name or ""
            except Exception as e:
                logger.debug(f"Could not get focused control via UIA: {e}")
                # Fallback: win32 GetFocus only works within same thread/process, so it may return 0
                focus.control_hwnd = win32gui.GetFocus()

            logger.debug(
                f"Hotkey fired: window='{focus.window_title}' (hwnd={focus.window_hwnd}), "
                f"control='{focus.control_name}' (hwnd={focus.control_hwnd})"
            )
            self.callback(focus)
        except Exception as e:
            logger.error(f"Hotkey handler error: {e}", exc_info=True)
```

---

## 6. Module 2 — Window & Focus Capture

**File: `capture.py`**

```python
# capture.py
import ctypes
import logging
from dataclasses import dataclass
from typing import Optional

import win32gui
import win32process
import psutil
from PIL import ImageGrab, Image

from hotkey import CapturedFocus

logger = logging.getLogger(__name__)

# DPI awareness must be set once in main.py before this module is used:
#   ctypes.windll.shcore.SetProcessDpiAwareness(2)


@dataclass
class WindowCapture:
    focus: CapturedFocus          # Original focus state (hwnd, control hwnd)
    window_title: str
    process_name: str
    rect: tuple                   # (left, top, right, bottom) of the window
    screenshot: Image.Image


def capture_window(focus: CapturedFocus) -> Optional[WindowCapture]:
    hwnd = focus.window_hwnd
    try:
        if not win32gui.IsWindow(hwnd):
            logger.warning(f"HWND {hwnd} is no longer valid")
            return None
        if win32gui.IsIconic(hwnd):
            logger.warning(f"Window {hwnd} is minimized — cannot capture")
            return None

        title = win32gui.GetWindowText(hwnd)

        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        try:
            process_name = psutil.Process(pid).name()
        except Exception:
            process_name = "unknown"

        rect = win32gui.GetWindowRect(hwnd)
        left, top, right, bottom = rect

        if right <= left or bottom <= top:
            logger.warning(f"Window {hwnd} has degenerate rect")
            return None

        screenshot = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)

        logger.info(f"Captured '{title}' ({process_name}) {screenshot.width}×{screenshot.height}")
        return WindowCapture(
            focus=focus,
            window_title=title,
            process_name=process_name,
            rect=rect,
            screenshot=screenshot,
        )
    except Exception as e:
        logger.error(f"capture_window failed for hwnd={hwnd}: {e}", exc_info=True)
        return None
```

---

## 7. Module 3 — Text Extraction Pipeline

**File: `text_extraction.py`**

Two-stage pipeline: UIA first (fast, structured), Windows OCR fallback (visual, universal).

```python
# text_extraction.py
import asyncio
import concurrent.futures
import logging
from PIL import Image

logger = logging.getLogger(__name__)

MIN_UIA_CHARS = 100     # Fall back to OCR if UIA yields fewer chars than this
MAX_UIA_DEPTH = 8       # Max recursion depth in the accessibility tree
MAX_TEXT_LENGTH = 8000  # Hard cap before sending to API


# ── Stage 1: UI Automation ────────────────────────────────────────────────────

def extract_text_uia(hwnd: int) -> str:
    try:
        import uiautomation as auto
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return ""
        texts = []
        _walk(root, texts, 0)
        result = "\n".join(filter(None, texts))
        logger.info(f"UIA: {len(result)} chars from hwnd={hwnd}")
        return result
    except Exception as e:
        logger.warning(f"UIA failed for hwnd={hwnd}: {e}")
        return ""


def _walk(ctrl, out: list, depth: int):
    if depth > MAX_UIA_DEPTH:
        return
    try:
        name = ctrl.Name
        value = None
        try:
            vp = ctrl.GetValuePattern()
            if vp:
                value = vp.Value
        except Exception:
            pass
        if name and name not in out:
            out.append(name)
        if value and value != name and value not in out:
            out.append(value)
        for child in ctrl.GetChildren():
            _walk(child, out, depth + 1)
    except Exception:
        pass


# ── Stage 2: Windows OCR (WinRT) ─────────────────────────────────────────────

async def _ocr_async(image: Image.Image) -> str:
    try:
        import io
        import winrt.windows.media.ocr as ocr_api
        import winrt.windows.graphics.imaging as imaging
        import winrt.windows.storage.streams as streams

        engine = ocr_api.OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            logger.error("Windows OCR engine unavailable")
            return ""

        buf = io.BytesIO()
        image.convert("RGBA").save(buf, format="BMP")
        buf.seek(0)
        bmp_bytes = list(buf.read())

        stream = streams.InMemoryRandomAccessStream()
        writer = streams.DataWriter(stream.get_output_stream_at(0))
        writer.write_bytes(bmp_bytes)
        await writer.store_async()
        stream.seek(0)

        decoder = await imaging.BitmapDecoder.create_async(stream)
        soft_bitmap = await decoder.get_software_bitmap_async()
        converted = imaging.SoftwareBitmap.convert(
            soft_bitmap,
            imaging.BitmapPixelFormat.BGRA8,
            imaging.BitmapAlphaMode.PREMULTIPLIED,
        )
        result = await engine.recognize_async(converted)
        logger.info(f"OCR: {len(result.text)} chars")
        return result.text
    except Exception as e:
        logger.error(f"OCR failed: {e}", exc_info=True)
        return ""


def _ocr_sync(image: Image.Image) -> str:
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(_ocr_async(image))
    finally:
        loop.close()


# ── Pipeline ──────────────────────────────────────────────────────────────────

def extract_text(hwnd: int, screenshot: Image.Image) -> dict:
    """
    Returns:
        {
          "text":    str,   # combined extracted text, capped at MAX_TEXT_LENGTH
          "method":  str,   # "uia" | "ocr" | "uia+ocr" | "none"
          "uia_chars": int,
          "ocr_chars": int,
        }
    """
    # Run UIA with a timeout so a misbehaving app can't hang the whole pipeline
    uia_text = ""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(extract_text_uia, hwnd)
        try:
            uia_text = fut.result(timeout=3.0)
        except concurrent.futures.TimeoutError:
            logger.warning(f"UIA timed out for hwnd={hwnd}, falling back to OCR")

    ocr_text = ""
    if len(uia_text) < MIN_UIA_CHARS:
        ocr_text = _ocr_sync(screenshot)

    if uia_text and ocr_text:
        combined = f"[UI text]\n{uia_text}\n\n[OCR text]\n{ocr_text}"
        method = "uia+ocr"
    elif ocr_text:
        combined, method = ocr_text, "ocr"
    elif uia_text:
        combined, method = uia_text, "uia"
    else:
        combined, method = "", "none"

    if len(combined) > MAX_TEXT_LENGTH:
        combined = combined[:MAX_TEXT_LENGTH] + "\n[...truncated]"

    return {
        "text": combined,
        "method": method,
        "uia_chars": len(uia_text),
        "ocr_chars": len(ocr_text),
    }
```

---

## 8. Module 4 — Prompt Bar UI

**File: `prompt_bar.py`**

### Design

The prompt bar is a small, Alfred/Spotlight-style floating input box. It is **not** a chat
window. It has three visual states:

| State | Display |
|---|---|
| `INPUT` | Text field active, context line visible, Enter to send |
| `LOADING` | Input disabled, animated spinner dots, "Generating…" label |
| `ERROR` | Red error message, auto-closes after 3 seconds |

On success it closes itself immediately — the result is pasted by the orchestrator.
On error it shows the message briefly then closes.

The bar is frameless, centered on screen, always-on-top.

```python
# prompt_bar.py
import logging

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QSize
from PyQt6.QtGui import QKeySequence, QFont, QColor
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QApplication, QGraphicsDropShadowEffect
)

logger = logging.getLogger(__name__)

STYLE = """
QWidget#bar {
    background-color: #1c1c1e;
    border: 1px solid #3a3a3c;
    border-radius: 12px;
}
QLineEdit#prompt_input {
    background-color: transparent;
    border: none;
    color: #f5f5f7;
    font-size: 15px;
    padding: 0px 4px;
    selection-background-color: #2d5a8e;
}
QLabel#context_label {
    color: #636366;
    font-size: 11px;
}
QLabel#status_label {
    color: #636366;
    font-size: 11px;
}
QLabel#error_label {
    color: #ff453a;
    font-size: 12px;
}
"""


class PromptBar(QWidget):
    """
    Single-shot AI prompt bar.

    Signals:
        submitted(text: str)  — user confirmed their prompt (Enter key)
        cancelled()           — user pressed Escape
    """

    submitted = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, window_title: str, process_name: str, extraction_method: str):
        super().__init__()
        self._dot_count = 0
        self._spinner_timer = QTimer()
        self._spinner_timer.setInterval(400)
        self._spinner_timer.timeout.connect(self._tick_spinner)
        self._close_timer = QTimer()
        self._close_timer.setSingleShot(True)
        self._close_timer.timeout.connect(self.close)

        self._build_ui(window_title, process_name, extraction_method)
        self._center_on_screen()

    # ── Build UI ──────────────────────────────────────────────────────────────

    def _build_ui(self, window_title: str, process_name: str, method: str):
        self.setObjectName("bar")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(STYLE)
        self.setFixedWidth(620)

        # Drop shadow
        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(40)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 160))
        self.setGraphicsEffect(shadow)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        inner_widget = QWidget()
        inner_widget.setObjectName("bar")
        outer.addWidget(inner_widget)

        layout = QVBoxLayout(inner_widget)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

        # Context line
        context_text = f"✦  {window_title[:55]}  ·  {process_name}  ·  [{method}]"
        self._context_label = QLabel(context_text)
        self._context_label.setObjectName("context_label")
        layout.addWidget(self._context_label)

        # Divider
        divider = QWidget()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background-color: #3a3a3c;")
        layout.addWidget(divider)

        # Input row
        input_row = QHBoxLayout()
        input_row.setSpacing(8)

        icon_label = QLabel("⌥")
        icon_label.setStyleSheet("color: #636366; font-size: 15px;")
        icon_label.setFixedWidth(20)
        input_row.addWidget(icon_label)

        self._input = QLineEdit()
        self._input.setObjectName("prompt_input")
        self._input.setPlaceholderText("What do you want Claude to write?")
        self._input.setFixedHeight(32)
        self._input.returnPressed.connect(self._on_enter)
        input_row.addWidget(self._input)

        layout.addLayout(input_row)

        # Status row (spinner / error) — hidden initially
        self._status_label = QLabel("")
        self._status_label.setObjectName("status_label")
        self._status_label.hide()
        layout.addWidget(self._status_label)

        self._error_label = QLabel("")
        self._error_label.setObjectName("error_label")
        self._error_label.hide()
        layout.addWidget(self._error_label)

        # Hint line
        hint = QLabel("Enter  ·  confirm      Esc  ·  cancel")
        hint.setObjectName("context_label")
        hint.setAlignment(Qt.AlignmentFlag.AlignRight)
        layout.addWidget(hint)

        # Escape shortcut
        from PyQt6.QtGui import QShortcut
        QShortcut(QKeySequence("Escape"), self, activated=self._on_escape)

    def _center_on_screen(self):
        screen = QApplication.primaryScreen().availableGeometry()
        # Place slightly above center — feels more natural than dead center
        y = screen.top() + int(screen.height() * 0.38)
        x = screen.left() + (screen.width() - self.width()) // 2
        self.move(x, y)
        # Recalculate after geometry is finalized
        QTimer.singleShot(0, lambda: self.move(
            screen.left() + (screen.width() - self.width()) // 2,
            screen.top() + int(screen.height() * 0.38)
        ))

    # ── State transitions ─────────────────────────────────────────────────────

    def set_loading(self):
        """Switch to loading state: disable input, show spinner."""
        self._input.setEnabled(False)
        self._status_label.setText("Generating ·")
        self._status_label.show()
        self._spinner_timer.start()
        self.adjustSize()

    def set_error(self, message: str):
        """Show an error message and auto-close after 3 seconds."""
        self._spinner_timer.stop()
        self._status_label.hide()
        self._error_label.setText(f"✕  {message}")
        self._error_label.show()
        self.adjustSize()
        self._close_timer.start(3000)

    def set_success(self):
        """Called when the response is ready — close immediately."""
        self.close()

    # ── Internal ──────────────────────────────────────────────────────────────

    def _tick_spinner(self):
        self._dot_count = (self._dot_count + 1) % 4
        self._status_label.setText("Generating" + " ·" * self._dot_count)

    def _on_enter(self):
        text = self._input.text().strip()
        if not text:
            return
        self.submitted.emit(text)

    def _on_escape(self):
        self.cancelled.emit()
        self.close()

    def showEvent(self, event):
        super().showEvent(event)
        self._input.setFocus()
```

---

## 9. Module 5 — Anthropic API Client

**File: `api_client.py`**

Single-shot (no history). Returns the full response text. Streaming is used internally
so the connection stays alive, but the caller receives the completed string.

```python
# api_client.py
import logging
from dataclasses import dataclass

import anthropic

logger = logging.getLogger(__name__)


class AnthropicClient:
    def __init__(self, api_key: str, model: str, max_tokens: int = 4096):
        self.client = anthropic.AsyncAnthropic(api_key=api_key)
        self.model = model
        self.max_tokens = max_tokens

    async def complete(
        self,
        system: str,
        user_text: str,
        image_b64: str,              # PNG screenshot as base64
    ) -> str:
        """
        Send a single-shot request with screenshot + user prompt.
        Returns the full response string.
        Raises an exception on API error (caller handles it).
        """
        logger.info(
            f"API call: model={self.model}, "
            f"system={len(system)} chars, prompt='{user_text[:80]}'"
        )

        message_content = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": image_b64,
                },
            },
            {
                "type": "text",
                "text": user_text,
            },
        ]

        full_text = ""
        async with self.client.messages.stream(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": message_content}],
        ) as stream:
            async for chunk in stream.text_stream:
                full_text += chunk

        logger.info(f"API response: {len(full_text)} chars")
        return full_text
```

### System Prompt Construction

The system prompt is built from the captured context in `tray.py` (the orchestrator):

```python
def build_system_prompt(capture: WindowCapture, extracted_text: str) -> str:
    return f"""You are an AI assistant embedded in a Windows tool. The user is working in:
Application: {capture.window_title} ({capture.process_name})

The screenshot of their window is attached. The following text was extracted from it ({capture_method}):

---
{extracted_text[:6000]}
---

The user will give you a short instruction. Your job is to produce exactly the output they
asked for — a query, a code snippet, a command, a message, etc. — using the real names,
values, schemas, and context visible in the screenshot and extracted text.

Rules:
- Output ONLY the requested content. No preamble, no explanation, no commentary.
- Do not wrap the output in markdown code fences unless the user explicitly asks for them.
- Use the actual table names, column names, field names, and values visible in the context.
- If the request is ambiguous, make a reasonable assumption and proceed.
"""
```

> **Why no code fences by default?** Because the output is pasted directly into a query
> editor, code editor, or text box. Code fences would appear as literal text in the editor,
> which is almost never desirable. If the user wants fenced output, they can say so.

---

## 10. Module 6 — Paste-Back Engine

**File: `paste_engine.py`**

This module restores focus to the original window and pastes the response text.

### Strategy

1. Save the current clipboard contents (text only — ignore complex formats)
2. Place the response in the clipboard
3. Use `win32gui.SetForegroundWindow()` to restore focus to the captured window HWND
4. If a specific control HWND was captured, also send `WM_SETFOCUS` to it
5. Send `Ctrl+V` using `win32api.keybd_event` (more reliable than `pyautogui` for cross-process)
6. After 500ms, restore the original clipboard contents

### Why not type the text character by character?

`pyautogui.typewrite()` is slow for long responses (SQL queries, multi-line code) and has
encoding issues with non-ASCII characters. Clipboard paste is instantaneous and handles
Unicode correctly.

```python
# paste_engine.py
import asyncio
import logging
import time

import win32api
import win32gui
import win32con
import win32clipboard

logger = logging.getLogger(__name__)

VK_CONTROL = 0x11
VK_V = 0x56


def _get_clipboard_text() -> str:
    """Read current clipboard text. Returns empty string if clipboard has no text."""
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
    except Exception as e:
        logger.debug(f"Could not read clipboard: {e}")
    return ""


def _set_clipboard_text(text: str):
    """Set clipboard to the given text."""
    try:
        win32clipboard.OpenClipboard()
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
    finally:
        win32clipboard.CloseClipboard()


def _send_ctrl_v():
    """Simulate Ctrl+V keypress using low-level Win32 keybd_event."""
    win32api.keybd_event(VK_CONTROL, 0, 0, 0)               # Ctrl down
    win32api.keybd_event(VK_V, 0, 0, 0)                      # V down
    win32api.keybd_event(VK_V, 0, win32con.KEYEVENTF_KEYUP, 0)   # V up
    win32api.keybd_event(VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)  # Ctrl up


async def paste_response(
    response_text: str,
    window_hwnd: int,
    control_hwnd: int,
    restore_delay_ms: int = 500,
):
    """
    Paste response_text into the window/control identified by the given HWNDs.

    Steps:
      1. Save current clipboard
      2. Write response to clipboard
      3. Restore focus to window (and control if available)
      4. Send Ctrl+V
      5. Wait restore_delay_ms, then restore clipboard

    This function must be called from the Qt/asyncio main thread.
    """
    logger.info(
        f"Pasting {len(response_text)} chars into hwnd={window_hwnd}, "
        f"control_hwnd={control_hwnd}"
    )

    # 1. Save clipboard
    saved_clipboard = _get_clipboard_text()

    # 2. Write response to clipboard
    _set_clipboard_text(response_text)

    # 3. Restore focus
    # Small sleep so Qt has time to close the prompt bar window before we
    # try to raise the original window. Without this, SetForegroundWindow
    # sometimes fails because our own window is still foreground.
    await asyncio.sleep(0.1)

    try:
        if win32gui.IsWindow(window_hwnd):
            # ShowWindow in case it was obscured
            win32gui.ShowWindow(window_hwnd, win32con.SW_SHOW)
            win32gui.SetForegroundWindow(window_hwnd)

            # If we have a specific control, send focus to it too
            if control_hwnd and win32gui.IsWindow(control_hwnd):
                win32gui.SetFocus(control_hwnd)
                # Small yield to let focus settle
                await asyncio.sleep(0.05)
        else:
            logger.warning(f"Original window hwnd={window_hwnd} no longer valid")
    except Exception as e:
        logger.error(f"Could not restore focus: {e}")

    # 4. Send Ctrl+V
    _send_ctrl_v()
    logger.info("Ctrl+V sent")

    # 5. Restore clipboard after delay
    async def _restore():
        await asyncio.sleep(restore_delay_ms / 1000)
        if saved_clipboard:
            _set_clipboard_text(saved_clipboard)
        logger.debug("Clipboard restored")

    asyncio.ensure_future(_restore())
```

### Known Paste Issues

Some applications intercept `WM_PASTE` or have custom paste handlers:

| App | Behavior | Workaround |
|---|---|---|
| DBeaver SQL editor | Standard Ctrl+V works | None needed |
| Kusto Explorer | Standard Ctrl+V works | None needed |
| Some Electron apps | May require `WM_PASTE` message directly | See note below |
| Terminal apps (Windows Terminal, ConHost) | Ctrl+V may insert `^V` literally | Use `Ctrl+Shift+V` — configurable |

For apps where `keybd_event` Ctrl+V fails, try sending `WM_PASTE` directly:

```python
import win32con
win32gui.SendMessage(control_hwnd, win32con.WM_PASTE, 0, 0)
```

Add a `paste_method` config option (`"ctrl_v"` or `"wm_paste"`) so the user can choose.

---

## 11. Module 7 — System Tray & Orchestration

**File: `tray.py`**

The tray module owns the full lifecycle of each prompt invocation:

```
hotkey fires
  → [background thread] HotkeyListener captures focus snapshot
  → [signal→Qt thread]  TrayApp.on_hotkey()
  → capture_window()
  → extract_text()  (in thread pool — may take up to ~1 second for OCR)
  → open PromptBar
  → [user types + presses Enter]
  → PromptBar.submitted signal
  → set_loading() on bar
  → api_client.complete()  (async)
  → prompt bar closes
  → paste_engine.paste_response()
```

```python
# tray.py
import asyncio
import base64
import io
import logging
from typing import Optional

from PyQt6.QtWidgets import QSystemTrayIcon, QMenu, QApplication
from PyQt6.QtGui import QIcon, QPixmap, QColor
from PyQt6.QtCore import QObject, pyqtSignal

from hotkey import CapturedFocus
from capture import capture_window, WindowCapture
from text_extraction import extract_text
from prompt_bar import PromptBar
from api_client import AnthropicClient
from paste_engine import paste_response

logger = logging.getLogger(__name__)


def _build_system_prompt(capture: WindowCapture, extracted_text: str, method: str) -> str:
    return f"""You are an AI assistant embedded in a Windows productivity tool.
The user is working in: {capture.window_title} ({capture.process_name})

A screenshot of their window is attached to this message.
Text extracted from the window via {method}:
---
{extracted_text[:6000]}
---

The user will give a short instruction. Produce exactly the content they asked for.

Rules:
- Output ONLY the requested content. No preamble, no explanation, no markdown code fences.
- Use the actual names, values, schemas visible in the screenshot and extracted text.
- If the request is ambiguous, make a sensible assumption and proceed.
- The output will be pasted directly into the user's editor — make it paste-ready.
"""


def _encode_screenshot(capture: WindowCapture) -> str:
    buf = io.BytesIO()
    capture.screenshot.save(buf, format="PNG")
    return base64.standard_b64encode(buf.getvalue()).decode()


class TrayApp(QObject):
    _trigger = pyqtSignal(object)  # CapturedFocus — bridges hotkey thread → Qt thread

    def __init__(self, config, api_client: AnthropicClient):
        super().__init__()
        self.config = config
        self.api_client = api_client
        self._active_bar: Optional[PromptBar] = None

        self._trigger.connect(self._on_trigger_qt)

        try:
            icon = QIcon("assets/icon.png")
        except Exception:
            px = QPixmap(32, 32)
            px.fill(QColor("#2d5a8e"))
            icon = QIcon(px)

        self.tray = QSystemTrayIcon(icon)
        self.tray.setToolTip(f"AI Assistant  ({config.hotkey})")

        menu = QMenu()
        menu.addAction(f"Hotkey: {config.hotkey}").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Quit", QApplication.quit)
        self.tray.setContextMenu(menu)
        self.tray.show()

    # Called from hotkey background thread — must only emit signal, never touch Qt directly
    def on_hotkey(self, focus: CapturedFocus):
        self._trigger.emit(focus)

    # Runs on Qt main thread
    def _on_trigger_qt(self, focus: CapturedFocus):
        if self._active_bar and self._active_bar.isVisible():
            self._active_bar.raise_()
            self._active_bar.activateWindow()
            return
        asyncio.ensure_future(self._run_flow(focus))

    async def _run_flow(self, focus: CapturedFocus):
        # Step 1: Capture window
        capture = await asyncio.get_event_loop().run_in_executor(
            None, capture_window, focus
        )
        if capture is None:
            self.tray.showMessage(
                "AI Assistant",
                "Could not capture the window. Is it minimized?",
                QSystemTrayIcon.MessageIcon.Warning, 2500
            )
            return

        # Step 2: Extract text (possibly slow — runs in thread pool)
        extraction = await asyncio.get_event_loop().run_in_executor(
            None, extract_text, focus.window_hwnd, capture.screenshot
        )

        # Step 3: Open prompt bar
        bar = PromptBar(
            window_title=capture.window_title,
            process_name=capture.process_name,
            extraction_method=extraction["method"],
        )
        self._active_bar = bar

        # Step 4: Wait for user input (submitted or cancelled)
        prompt_text = await self._wait_for_prompt(bar)
        if prompt_text is None:
            self._active_bar = None
            return

        # Step 5: Call API
        bar.set_loading()

        system_prompt = _build_system_prompt(capture, extraction["text"], extraction["method"])
        image_b64 = _encode_screenshot(capture)

        try:
            response = await self.api_client.complete(
                system=system_prompt,
                user_text=prompt_text,
                image_b64=image_b64,
            )
        except Exception as e:
            logger.error(f"API error: {e}", exc_info=True)
            bar.set_error(str(e)[:120])
            self._active_bar = None
            return

        # Step 6: Close bar and paste
        bar.set_success()       # closes the bar
        self._active_bar = None

        await paste_response(
            response_text=response,
            window_hwnd=focus.window_hwnd,
            control_hwnd=focus.control_hwnd,
            restore_delay_ms=self.config.clipboard_restore_delay_ms,
        )

    async def _wait_for_prompt(self, bar: PromptBar) -> Optional[str]:
        """
        Async bridge: show the bar and wait for the user to submit or cancel.
        Returns the prompt string, or None if cancelled.
        """
        future: asyncio.Future = asyncio.get_event_loop().create_future()

        def on_submitted(text: str):
            if not future.done():
                future.set_result(text)

        def on_cancelled():
            if not future.done():
                future.set_result(None)

        bar.submitted.connect(on_submitted)
        bar.cancelled.connect(on_cancelled)
        bar.show()
        bar.raise_()
        bar.activateWindow()

        return await future
```

---

## 12. Module 8 — Configuration

**File: `config.py`**

```python
# config.py
import os
import sys
import logging
import tomllib
import tomli_w
from pathlib import Path
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)
CONFIG_PATH = Path("config.toml")

DEFAULTS = {
    "hotkey": "ctrl+shift+space",
    "model": "claude-opus-4-5",
    "max_tokens": 4096,
    "min_uia_chars": 100,
    "max_text_length": 8000,
    "clipboard_restore_delay_ms": 500,
    "show_notifications": True,
    "paste_method": "ctrl_v",          # "ctrl_v" or "wm_paste"
}


@dataclass
class AppConfig:
    hotkey: str = "ctrl+shift+space"
    model: str = "claude-opus-4-5"
    max_tokens: int = 4096
    min_uia_chars: int = 100
    max_text_length: int = 8000
    clipboard_restore_delay_ms: int = 500
    show_notifications: bool = True
    paste_method: str = "ctrl_v"
    api_key: str = ""


def load_config() -> AppConfig:
    if not CONFIG_PATH.exists():
        with open(CONFIG_PATH, "wb") as f:
            tomli_w.dump(DEFAULTS, f)
        logger.info(f"Created default config: {CONFIG_PATH}")

    with open(CONFIG_PATH, "rb") as f:
        raw = tomllib.load(f)

    cfg = AppConfig()
    for field_name in cfg.__dataclass_fields__:
        if field_name in raw:
            setattr(cfg, field_name, raw[field_name])

    cfg.api_key = os.environ.get("ANTHROPIC_API_KEY", raw.get("api_key", ""))
    if not cfg.api_key:
        logger.error("No ANTHROPIC_API_KEY found. Set env var or add api_key to config.toml.")
        sys.exit(1)

    return cfg
```

### config.toml (auto-generated on first run)

```toml
hotkey = "ctrl+shift+space"
model = "claude-opus-4-5"
max_tokens = 4096
min_uia_chars = 100
max_text_length = 8000
clipboard_restore_delay_ms = 500
show_notifications = true
paste_method = "ctrl_v"   # change to "wm_paste" if Ctrl+V doesn't work in your app

# api_key = "sk-ant-..."  # or use ANTHROPIC_API_KEY env var (recommended)
```

---

## 13. Wiring Everything Together — main.py

**File: `main.py`**

```python
# main.py
import sys
import ctypes
import asyncio
import logging

from PyQt6.QtWidgets import QApplication
import qasync

from logger import setup_logging
from config import load_config
from api_client import AnthropicClient
from hotkey import HotkeyListener
from tray import TrayApp


def main():
    # Must be called once before any Win32 DPI calls
    ctypes.windll.shcore.SetProcessDpiAwareness(2)

    setup_logging()
    logger = logging.getLogger(__name__)
    logger.info("AI Overlay starting")

    config = load_config()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # Keep alive when prompt bar closes

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    api_client = AnthropicClient(
        api_key=config.api_key,
        model=config.model,
        max_tokens=config.max_tokens,
    )

    tray = TrayApp(config=config, api_client=api_client)

    listener = HotkeyListener(
        hotkey=config.hotkey,
        callback=tray.on_hotkey,
    )
    listener.start()

    logger.info(f"Ready — press {config.hotkey} in any window")

    with loop:
        loop.run_forever()


if __name__ == "__main__":
    main()
```

**File: `logger.py`**

```python
# logger.py
import logging
from logging.handlers import RotatingFileHandler


def setup_logging():
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S")

    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)
    root.addHandler(ch)

    fh = RotatingFileHandler("ai_overlay.log", maxBytes=5_000_000, backupCount=3)
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    root.addHandler(fh)
```

---

## 14. Per-App Compatibility Notes

### Kusto Explorer

- Framework: .NET WPF
- Text extraction: UIA works well; the full query text is readable via `ValuePattern`
- Paste: standard `Ctrl+V` works in the query editor

### DBeaver

- Framework: Java SWT
- Requires Java Access Bridge: run `jabswitch -enable` in admin CMD, restart DBeaver
- After enabling, the SQL editor content and table tree are accessible via UIA
- Paste: standard `Ctrl+V` works

### Discord

- Framework: Electron
- UIA is very limited; OCR fallback activates automatically
- Paste: `Ctrl+V` works in the message input box
- Note: only visible text is captured — off-screen messages are not in the OCR result

### VS Code

- Add `"editor.accessibilitySupport": "on"` to VS Code settings for better UIA coverage
- Alternatively launch with `--force-renderer-accessibility`
- Paste: `Ctrl+V` works

### Windows Terminal / ConHost

- `Ctrl+V` may not paste in some terminal profiles; configure `paste_method = "wm_paste"` in `config.toml` or map the hotkey inside Terminal settings to Ctrl+Shift+V
- OCR captures visible terminal output reliably

### SQL Server Management Studio (SSMS)

- Framework: .NET WinForms — UIA works well
- Paste: `Ctrl+V` works in the query editor

---

## 15. Error Handling Strategy

### "Could not capture the window"

Window was minimized between hotkey press and capture. Show tray notification, do nothing.

### UIA hangs

Wrapped in `ThreadPoolExecutor` with a 3-second timeout in `text_extraction.py`. On timeout,
proceed with OCR-only extraction.

### API error (rate limit, auth, connection)

`api_client.complete()` raises an exception. The orchestrator in `tray.py` catches it and
calls `bar.set_error(message)`, which displays the error in the prompt bar for 3 seconds
then closes. No crash.

### Focus restore fails

`SetForegroundWindow()` can fail if the target process is elevated and ours is not.
Log the error and attempt `Ctrl+V` anyway — if the original window is still visually
in front, it may still work. Worst case: the clipboard contains the response and the
user can paste manually.

### Double hotkey press

`TrayApp._on_trigger_qt` checks if `self._active_bar` is visible. If so, it raises and
focuses the existing bar instead of opening a second one.

---

## 16. Packaging for Distribution

### PyInstaller

```bash
pip install pyinstaller

pyinstaller ^
  --onefile ^
  --windowed ^
  --name "AIAssistant" ^
  --icon "assets/icon.ico" ^
  --add-data "assets;assets" ^
  --add-data "config.toml;." ^
  --hidden-import "winrt.windows.media.ocr" ^
  --hidden-import "winrt.windows.graphics.imaging" ^
  --hidden-import "winrt.windows.storage.streams" ^
  --hidden-import "uiautomation" ^
  --collect-all "winrt" ^
  main.py
```

### Auto-start with Windows

Create a shortcut to `AIAssistant.exe` in:

```
%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
```

Or use Task Scheduler for more control (runs before login, can run elevated):

```xml
<!-- Import with: schtasks /create /xml task.xml /tn "AIAssistant" -->
<Task>
  <Triggers><LogonTrigger><Enabled>true</Enabled></LogonTrigger></Triggers>
  <Actions>
    <Exec>
      <Command>C:\Tools\AIAssistant\AIAssistant.exe</Command>
      <WorkingDirectory>C:\Tools\AIAssistant\</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
```

---

## 17. Known Limitations & Future Work

### Current Limitations

| Issue | Detail |
|---|---|
| No streaming to bar | Response is generated fully before paste. For long outputs (>1KB), there's a visible wait. The loading spinner covers this but it's not instant. |
| Clipboard collision | If the user copies something in the ~500ms between paste and clipboard restore, their copy is lost. The window is very small. |
| Focus restore elevation | `SetForegroundWindow` fails when the target process runs at a higher integrity level (UAC elevated apps). Run the tool elevated to match, or use the Task Scheduler auto-start method above with "Run with highest privileges" checked. |
| OCR on virtual lists | Electron/web apps with virtual scroll (Discord, Slack) only expose visible content to OCR. |
| Single active bar | Only one prompt bar at a time. Triggering while a bar is open just raises it. |

### Natural Next Steps (in suggested order)

1. **Per-app system prompts** — in `config.toml`, add an `[app_prompts]` table keyed by
   `process_name` (e.g. `"kusto.exe" = "You are a KQL expert..."`). The orchestrator
   in `tray.py` selects the right one before calling `build_system_prompt()`.

2. **Strip code fences toggle** — a post-processing step after `api_client.complete()` that
   strips leading ` ```lang ` and trailing ` ``` ` lines before pasting, for users who
   want to keep fences in the prompt output for reading but not in the paste.

3. **Response preview before paste** — add a second state to `PromptBar` that shows the
   response in a read-only text area with "Paste" and "Discard" buttons, so the user can
   review before it lands in their editor.

4. **Conversation mode** (original v1 design) — accessible via a separate hotkey or a
   toggle in the tray menu. Opens the full chat window instead of the single-shot bar,
   using the same capture/extraction pipeline.

5. **Selection context** — if the user has text selected in the source app at the time of
   the hotkey, include it as a highlighted excerpt in the system prompt. Captured via
   clipboard backup → `Ctrl+C` → read → restore. Adds ~200ms to the pipeline.