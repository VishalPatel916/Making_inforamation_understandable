"""
Manual check: read an image with the app's OCR (Gemini vision, falling back to Tesseract).

    cd backend && ./venv/bin/python scripts/ocr_demo.py path/to/prescription.jpg

This calls the Gemini API, so it is a script, not an automated test.
"""

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from main import extract_image_text  # noqa: E402

MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    img_path = Path(sys.argv[1]).expanduser().resolve()
    if not img_path.is_file():
        print(f"Image not found: {img_path}")
        return 1

    print(f"Reading {img_path.name}…")
    text, method = extract_image_text(img_path.read_bytes(), mime_type=MIME.get(img_path.suffix.lower(), "image/jpeg"))
    print("=" * 60)
    print(f"OCR METHOD: {method}")
    print("=" * 60)
    print(text or "(no text found)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
