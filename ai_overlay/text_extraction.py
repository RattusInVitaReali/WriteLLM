from __future__ import annotations

import concurrent.futures
import logging
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_MAX_UIA_DEPTH = 8
DEFAULT_MAX_TEXT_LENGTH = 800000

# Global variable to cache the EasyOCR model so it only loads once
_easyocr_reader = None


def extract_text_uia(hwnd: int, max_depth: int = DEFAULT_MAX_UIA_DEPTH) -> str:
    try:
        import uiautomation as auto  # type: ignore

        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return ""
        texts: list[str] = []
        _walk(root, texts, 0, max_depth)
        result = "\n".join(texts)
        logger.info("UIA: %s chars from hwnd=%s", len(result), hwnd)
        return result
    except Exception as exc:
        logger.warning("UIA failed for hwnd=%s: %s", hwnd, exc)
        return ""


def _walk(ctrl: Any, out: list[str], depth: int, max_depth: int) -> None:
    if depth > max_depth:
        return
    try:
        name = getattr(ctrl, "Name", "") or ""
        value = ""
        try:
            vp = ctrl.GetValuePattern()
            if vp:
                value = getattr(vp, "Value", "") or ""
        except Exception:
            pass

        if name and name not in out:
            out.append(name)
        if value and value != name and value not in out:
            out.append(value)

        for child in getattr(ctrl, "GetChildren", lambda: [])():
            _walk(child, out, depth + 1, max_depth)
    except Exception:
        pass


def _get_easyocr_reader() -> Any:
    """Lazy loads the EasyOCR reader so it doesn't block app startup."""
    global _easyocr_reader
    if _easyocr_reader is None:
        logger.info("Initializing EasyOCR model (this may take a moment)...")
        import easyocr  # type: ignore

        # Initialize with English. It automatically uses GPU if available.
        _easyocr_reader = easyocr.Reader(['en'])
    return _easyocr_reader


def _easyocr_sync(image: Any) -> str:
    try:
        import numpy as np  # type: ignore

        # EasyOCR expects a numpy array, so we convert the Pillow image
        # Using RGB is standard for EasyOCR
        img_np = np.array(image.convert("RGB"))

        reader = _get_easyocr_reader()

        # detail=0 returns just a list of text strings instead of bounding boxes/confidence scores
        # paragraph=True tries to group lines of text into cohesive paragraphs
        text_list = reader.readtext(img_np, detail=0, paragraph=True)

        result = "\n".join(text_list)
        logger.info("OCR: %s chars", len(result))
        return result
    except Exception as exc:
        logger.error("OCR failed: %s", exc, exc_info=True)
        return ""


def extract_text(
        hwnd: int,
        screenshot: Any,
        *,
        max_text_length: int = DEFAULT_MAX_TEXT_LENGTH,
        max_uia_depth: int = DEFAULT_MAX_UIA_DEPTH,
) -> dict[str, Any]:
    uia_text = ""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(extract_text_uia, hwnd, max_uia_depth)
        try:
            uia_text = future.result(timeout=3.0)
        except concurrent.futures.TimeoutError:
            logger.warning("UIA timed out for hwnd=%s", hwnd)
        except Exception as exc:
            logger.warning("UIA extraction failed for hwnd=%s: %s", hwnd, exc)

    # Run EasyOCR synchronously
    ocr_text = _easyocr_sync(screenshot)

    if uia_text and ocr_text:
        combined = f"[UI text]\n{uia_text}\n\n[OCR text]\n{ocr_text}"
        method = "uia+ocr"
    elif ocr_text:
        combined, method = ocr_text, "ocr"
    elif uia_text:
        combined, method = uia_text, "uia"
    else:
        combined, method = "", "none"

    if len(combined) > max_text_length:
        combined = combined[:max_text_length] + "\n[...truncated]"

    return {
        "text": combined,
        "method": method,
        "uia_chars": len(uia_text),
        "ocr_chars": len(ocr_text),
    }