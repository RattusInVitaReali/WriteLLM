from __future__ import annotations

import logging
from importlib import import_module
from typing import Any, Callable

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

try:  # pragma: no cover - optional dependency
    _qtcore = import_module("PyQt6.QtCore")
    _qtgui = import_module("PyQt6.QtGui")
    _qtwidgets = import_module("PyQt6.QtWidgets")

    Qt = _qtcore.Qt
    QTimer = _qtcore.QTimer
    pyqtSignal = _qtcore.pyqtSignal
    QKeySequence = _qtgui.QKeySequence
    QShortcut = _qtgui.QShortcut
    QApplication = _qtwidgets.QApplication
    QHBoxLayout = _qtwidgets.QHBoxLayout
    QLabel = _qtwidgets.QLabel
    QLineEdit = _qtwidgets.QLineEdit
    QVBoxLayout = _qtwidgets.QVBoxLayout
    QWidget = _qtwidgets.QWidget
    QT_AVAILABLE = True
except Exception:  # pragma: no cover - optional dependency
    QT_AVAILABLE = False
    Qt = None  # type: ignore
    QTimer = None  # type: ignore
    QApplication = None  # type: ignore

    class _Signal:
        def __init__(self) -> None:
            self._callbacks: list[Callable[..., Any]] = []

        def connect(self, callback: Callable[..., Any]) -> None:
            self._callbacks.append(callback)

        def emit(self, *args: Any, **kwargs: Any) -> None:
            for callback in list(self._callbacks):
                callback(*args, **kwargs)

    def pyqtSignal(*_args: Any, **_kwargs: Any) -> Any:  # type: ignore
        return _Signal()

    class QWidget:  # type: ignore
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._visible = False

        def show(self) -> None:
            self._visible = True

        def close(self) -> None:
            self._visible = False

        def isVisible(self) -> bool:
            return self._visible

        def raise_(self) -> None:
            return None

        def activateWindow(self) -> None:
            return None

        def setFocus(self) -> None:
            return None

    class QTimer:  # type: ignore
        def __init__(self) -> None:
            self._single = False
            self._interval = 0
            self.timeout = _Signal()

        def setInterval(self, interval: int) -> None:
            self._interval = interval

        def setSingleShot(self, single: bool) -> None:
            self._single = single

        def start(self, *_args: Any, **_kwargs: Any) -> None:
            return None

        def stop(self) -> None:
            return None

        @staticmethod
        def singleShot(_ms: int, callback: Callable[[], None]) -> None:
            callback()

    class QApplication:  # type: ignore
        @staticmethod
        def primaryScreen() -> Any:
            return None

    class QKeySequence:  # type: ignore
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

    class QShortcut:  # type: ignore
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

    class QVBoxLayout:  # type: ignore
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def setContentsMargins(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def setSpacing(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def addWidget(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def addLayout(self, *_args: Any, **_kwargs: Any) -> None:
            pass

    class QHBoxLayout(QVBoxLayout):
        pass

    class QLabel:  # type: ignore
        def __init__(self, text: str = "") -> None:
            self._text = text

        def setObjectName(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def setStyleSheet(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def setFixedWidth(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def setFixedHeight(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def setAlignment(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def hide(self) -> None:
            pass

        def show(self) -> None:
            pass

        def setText(self, text: str) -> None:
            self._text = text

    class QLineEdit(QLabel):
        def __init__(self) -> None:
            super().__init__("")
            self._enabled = True
            self._return_callback: Callable[[], None] | None = None

        def setPlaceholderText(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def setFixedHeight(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def setEnabled(self, enabled: bool) -> None:
            self._enabled = enabled

        def text(self) -> str:
            return self._text

        def setText(self, text: str) -> None:
            self._text = text

        def returnPressed(self, *_args: Any, **_kwargs: Any) -> None:
            pass


if QT_AVAILABLE:
    class PromptBar(QWidget):
        """Single-shot AI prompt bar."""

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

        def _build_ui(self, window_title: str, process_name: str, method: str) -> None:
            self.setObjectName("bar")  # type: ignore[attr-defined]
            self.setWindowFlags(  # type: ignore[attr-defined]
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
            )
            self.setStyleSheet(STYLE)  # type: ignore[attr-defined]
            self.setFixedSize(620, 180)  # type: ignore[attr-defined]

            outer = QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)

            inner_widget = QWidget()
            inner_widget.setObjectName("bar")  # type: ignore[attr-defined]
            outer.addWidget(inner_widget)

            layout = QVBoxLayout(inner_widget)
            layout.setContentsMargins(20, 16, 20, 16)
            layout.setSpacing(10)

            context_text = f"✦  {window_title[:55]}  ·  {process_name}  ·  [{method}]"
            self._context_label = QLabel(context_text)
            self._context_label.setObjectName("context_label")
            layout.addWidget(self._context_label)

            divider = QWidget()
            divider.setFixedHeight(1)  # type: ignore[attr-defined]
            divider.setStyleSheet("background-color: #3a3a3c;")  # type: ignore[attr-defined]
            layout.addWidget(divider)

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
            self._input.returnPressed.connect(self._on_enter)  # type: ignore[attr-defined]
            input_row.addWidget(self._input)

            layout.addLayout(input_row)

            self._status_label = QLabel("")
            self._status_label.setObjectName("status_label")
            self._status_label.hide()
            layout.addWidget(self._status_label)

            self._error_label = QLabel("")
            self._error_label.setObjectName("error_label")
            self._error_label.hide()
            layout.addWidget(self._error_label)

            hint = QLabel("Enter  ·  confirm      Esc  ·  cancel")
            hint.setObjectName("context_label")
            hint.setAlignment(Qt.AlignmentFlag.AlignRight)  # type: ignore[attr-defined]
            layout.addWidget(hint)

            QShortcut(QKeySequence("Escape"), self, activated=self._on_escape)

        def _center_on_screen(self) -> None:
            screen = QApplication.primaryScreen()
            if screen is None:
                return
            geo = screen.availableGeometry()
            y = geo.top() + int(geo.height() * 0.38)
            x = geo.left() + (geo.width() - self.width()) // 2  # type: ignore[attr-defined]
            self.move(x, y)  # type: ignore[attr-defined]
            QTimer.singleShot(
                0,
                lambda: self.move(  # type: ignore[attr-defined]
                    geo.left() + (geo.width() - self.width()) // 2,  # type: ignore[attr-defined]
                    geo.top() + int(geo.height() * 0.38),
                ),
            )

        def set_loading(self) -> None:
            self._input.setEnabled(False)
            self._status_label.setText("Generating ·")
            self._status_label.show()
            self._spinner_timer.start()

        def set_error(self, message: str) -> None:
            self._spinner_timer.stop()
            self._status_label.hide()
            self._error_label.setText(f"✕  {message}")
            self._error_label.show()
            self._close_timer.start(3000)

        def set_success(self) -> None:
            self.close()

        def _tick_spinner(self) -> None:
            self._dot_count = (self._dot_count + 1) % 4
            self._status_label.setText("Generating" + " ·" * self._dot_count)

        def _on_enter(self) -> None:
            text = self._input.text().strip()
            if text:
                self.submitted.emit(text)

        def _on_escape(self) -> None:
            self.cancelled.emit()
            self.close()

        def showEvent(self, event: Any) -> None:
            super().showEvent(event)  # type: ignore[misc]
            self._input.setFocus()  # type: ignore[attr-defined]
else:
    class PromptBar:
        submitted = pyqtSignal(str)
        cancelled = pyqtSignal()

        def __init__(self, window_title: str, process_name: str, extraction_method: str):
            self.window_title = window_title
            self.process_name = process_name
            self.extraction_method = extraction_method
            self._visible = False
            self._input_text = ""

        def isVisible(self) -> bool:
            return self._visible

        def show(self) -> None:
            self._visible = True

        def close(self) -> None:
            self._visible = False

        def raise_(self) -> None:
            return None

        def activateWindow(self) -> None:
            return None

        def set_loading(self) -> None:
            return None

        def set_error(self, message: str) -> None:
            logger.error("PromptBar error: %s", message)
            self.close()

        def set_success(self) -> None:
            self.close()

        def adjustSize(self) -> None:
            return None

        def setFocus(self) -> None:
            return None



