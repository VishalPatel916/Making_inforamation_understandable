import sys
import os
from pathlib import Path

# Add backend directory to path
backend_dir = Path(__file__).resolve().parent / "backend"
sys.path.insert(0, str(backend_dir))

from main import extract_image_text

def main():
    img_name = sys.argv[1] if len(sys.argv) > 1 else "WhatsApp_Image_2020-05-26_at_2.54.54_PM_1590832771.jpg"
    img_path = Path(__file__).resolve().parent / img_name

    if not img_path.exists():
        print(f"Error: Image file not found at {img_path}")
        return

    print(f"Reading image: {img_path.name}...")
    with open(img_path, "rb") as f:
        content = f.read()

    print("Running Handwriting OCR with Gemini Vision...")
    text, method = extract_image_text(content, mime_type="image/jpeg")

    print("\n" + "=" * 60)
    print(f"OCR METHOD: {method}")
    print("=" * 60)
    print("EXTRACTED TEXT:\n")
    print(text)
    print("=" * 60)

if __name__ == "__main__":
    main()

