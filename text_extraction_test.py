import ctypes
from ctypes import wintypes
import time
import logging
from PIL import ImageGrab

# Import your extraction function (change 'text_extraction' to your actual filename without .py)
from ai_overlay.text_extraction import extract_text

# Set up logging so we can see the info/warning messages from your module
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S"
)


def get_foreground_window_info() -> tuple[int, tuple[int, int, int, int]]:
    """Gets the OS handle (HWND) and bounding box of the currently active window."""
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()

    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))

    # Bounding box format for Pillow: (left, top, right, bottom)
    bbox = (rect.left, rect.top, rect.right, rect.bottom)
    return hwnd, bbox


def main():
    print("⏳ Switch to the window you want to test within the next 3 seconds...")
    for i in range(3, 0, -1):
        print(f"{i}...")
        time.sleep(1)

    hwnd, bbox = get_foreground_window_info()
    print(f"\n🎯 Targeting HWND: {hwnd} with coordinates: {bbox}")

    # Take a screenshot of that specific window's coordinates
    try:
        screenshot = ImageGrab.grab(bbox)

        # Save the image so you can visually verify what the OCR is seeing
        debug_image_path = "debug_screenshot.png"
        screenshot.save(debug_image_path)
        print(f"📸 Saved target screenshot to: {debug_image_path}")

    except Exception as e:
        print(f"❌ Failed to capture screenshot: {e}")
        return

    print("🚀 Starting text extraction (UIA + OCR)...")
    start_time = time.time()

    # Run your module's function
    results = extract_text(hwnd, screenshot)

    elapsed = time.time() - start_time

    # Print the debug results
    print(f"\n✅ Extraction complete in {elapsed:.2f} seconds.")
    print("=" * 50)
    print("📊 EXTRACTION METADATA")
    print("=" * 50)
    print(f"Method Used : {results.get('method')}")
    print(f"UIA Length  : {results.get('uia_chars')} characters")
    print(f"OCR Length  : {results.get('ocr_chars')} characters")

    print("\n" + "=" * 50)
    print("📝 COMBINED EXTRACTED TEXT")
    print("=" * 50)
    print(results.get('text'))
    print("=" * 50)


if __name__ == "__main__":
    main()