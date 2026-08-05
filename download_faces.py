#!/usr/bin/env python3
"""
Download 10 high-res face images (1024x1024) from this-person-does-not-exist.com.

Usage:
    uv run python download_faces.py
"""

import json
import time
import urllib.request
from pathlib import Path

OUT_DIR = Path(__file__).parent / "faces"
COUNT = 10

OUT_DIR.mkdir(parents=True, exist_ok=True)

for i in range(1, COUNT + 1):
    out_path = OUT_DIR / f"face_{i:02d}.jpg"

    api_url = "https://this-person-does-not-exist.com/new"
    req = urllib.request.Request(
        api_url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
    except Exception as e:
        print(f"[{i:02d}/{COUNT}] API failed: {e}")
        continue

    if not data.get("generated"):
        print(f"[{i:02d}/{COUNT}] No image generated: {data}")
        continue

    img_url = f"https://this-person-does-not-exist.com{data['src']}"
    print(f"[{i:02d}/{COUNT}] {img_url}")

    img_req = urllib.request.Request(
        img_url,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"},
    )
    try:
        with urllib.request.urlopen(img_req, timeout=60) as resp:
            img_data = resp.read()
        out_path.write_bytes(img_data)
        print(f"[{i:02d}/{COUNT}] Saved {out_path} ({len(img_data)} bytes)")
    except Exception as e:
        print(f"[{i:02d}/{COUNT}] Download failed: {e}")

    time.sleep(1.0)

print(f"\nDone. Images in {OUT_DIR.resolve()}")
