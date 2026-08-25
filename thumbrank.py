#!/usr/bin/env python3
"""Fetch thumbnails from any yt-dlp-supported URL, score each with attractiveness.py,
and print a ranked table."""

import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"

OUT_DIR = Path(__file__).parent / "thumbs"
SCORER = Path(__file__).parent / "attractiveness.py"


def fetch_thumbnails(url: str, limit: int) -> list[dict]:
    cmd = [
        "yt-dlp", "--dump-json", "--flat-playlist",
        "--playlist-end", str(limit),
        url,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    videos = []
    for line in result.stdout.strip().split("\n"):
        if not line:
            continue
        d = json.loads(line)
        videos.append(d)
    return videos


def resolve_thumbnails(videos: list[dict]) -> list[dict]:
    urls = []
    for video in videos:
        for key in ("webpage_url", "url", "original_url"):
            value = video.get(key)
            if isinstance(value, str) and value:
                urls.append(value)
                break
    cmd = [
        "yt-dlp", "--dump-json", "--skip-download",
        *urls,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    out = []
    for line in result.stdout.strip().split("\n"):
        if not line:
            continue
        d = json.loads(line)
        out.append({
            "title": d.get("title") or d.get("id") or "untitled",
            "id": d.get("id") or d.get("display_id") or d["webpage_url"],
            "thumb_url": d.get("thumbnail", ""),
            "webpage_url": d.get("webpage_url", ""),
        })
    return out


def clean_filename(title: str, vid_id: str) -> str:
    keep = "".join(c if c.isalnum() or c in " _-" else "_" for c in title)
    keep = keep.strip().replace(" ", "_")[:60]
    return f"{keep}__{vid_id}.jpg"


def download_thumb(url: str, path: Path, webpage_url: str = "") -> bool:
    headers = {"User-Agent": UA}
    if webpage_url:
        parts = urlsplit(webpage_url)
        if parts.scheme and parts.netloc:
            headers["Referer"] = f"{parts.scheme}://{parts.netloc}/"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            path.write_bytes(resp.read())
        return True
    except Exception as e:
        print(f"  download failed: {e}", file=sys.stderr)
        return False


def score_image(path: Path) -> dict | None:
    result = subprocess.run(
        ["uv", "run", "python", str(SCORER), "--json", str(path)],
        capture_output=True, text=True, timeout=120,
        cwd=SCORER.parent,
    )
    if result.returncode != 0:
        print(f"  scorer error: {result.stderr.strip()}", file=sys.stderr)
        return None

    raw = result.stdout.strip()
    idx = raw.rfind("[")
    if idx == -1:
        return None
    try:
        data = json.loads(raw[idx:])
        return data[0] if data else None
    except json.JSONDecodeError:
        return None


def print_table(rows: list[dict]):
    if not rows:
        print("No results.")
        return

    col_title = 50
    col_rating = 8
    col_file = 30

    hdr = f"{'Title':<{col_title}} {'Score':>{col_rating}}  {'File':<{col_file}}"
    sep = "-" * len(hdr)
    print(sep)
    print(hdr)
    print(sep)

    for r in rows:
        title = r["title"][:col_title]
        fname = r.get("filename", "-")[:col_file]
        score = r.get("rating")
        warn = r.get("warning")
        noface = r.get("noface")
        err = r.get("error")

        if warn:
            score_str = "  CHILD"
        elif score is not None:
            score_str = f"{score:5.1f}/10"
        elif noface:
            score_str = " NOFACE"
        elif err:
            score_str = "   ERR "
        else:
            score_str = "   --- "

        print(f"{title:<{col_title}} {score_str:>{col_rating}}  {fname:<{col_file}}")
    print(sep)

    rated = [r for r in rows if r.get("rating") is not None]
    if rated:
        rated.sort(key=lambda r: r["rating"], reverse=True)
        print(f"\nTop 3:")
        for i, r in enumerate(rated[:3], 1):
            print(f"  {i}. {r['title'][:60]} — {r['rating']:.1f}/10")


def main():
    parser = argparse.ArgumentParser(description="Score thumbnails from a yt-dlp-supported URL")
    parser.add_argument("url", help="Video, playlist, channel, profile, or search URL supported by yt-dlp")
    parser.add_argument("--limit", type=int, default=10, help="Maximum entries to process (default 10)")
    args = parser.parse_args()
    url = args.url
    limit = args.limit

    print(f"Fetching up to {limit} videos from playlist...")
    videos = fetch_thumbnails(url, limit)
    if not videos:
        print("No videos found.")
        sys.exit(1)

    print(f"Resolving {len(videos)} thumbnail URLs...")
    thumb_infos = resolve_thumbnails(videos)

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    rows = []
    for i, info in enumerate(thumb_infos):
        print(f"\n[{i+1}/{len(thumb_infos)}] {info['title'][:60]}")
        fname = clean_filename(info["title"], info["id"])
        out_path = OUT_DIR / fname

        if not info["thumb_url"]:
            print("  no thumbnail URL")
            rows.append({"title": info["title"], "filename": fname, "rating": None})
            continue

        if out_path.exists():
            print(f"  cached: {fname}")
        else:
            print(f"  downloading thumbnail...")
            if not download_thumb(info["thumb_url"], out_path, info["webpage_url"]):
                rows.append({"title": info["title"], "filename": fname, "rating": None})
                continue

        print("  scoring...")
        score_data = score_image(out_path)
        row = {"title": info["title"], "filename": fname, "rating": None}
        if score_data is None:
            row["error"] = "scorer failed"
            print("  scorer failed")
        elif not score_data:
            row["noface"] = True
            print("  no face detected")
        else:
            row["rating"] = score_data.get("rating")
            row["warning"] = score_data.get("warning")
            row["raw"] = score_data.get("raw_model_score")
            if score_data.get("rating") is not None:
                print(f"  score: {score_data['rating']:.1f}/10")
            elif score_data.get("warning"):
                print(f"  {score_data['warning']}")
        rows.append(row)

    print(f"\nThumbnails saved to: {OUT_DIR}")
    print_table(rows)


if __name__ == "__main__":
    main()
