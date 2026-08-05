#!/usr/bin/env python3
"""Scrape multiple pages of PornHub, score thumbnails, download top-rated videos.

Usage:
    uv run python phrank.py <pornhub-url> --pages N [--min-score 7] [--limit-per-page M]
    uv run python phrank.py 'https://www.pornhub.com/video?o=mv' --pages 3 --min-score 7.0
    uv run python phrank.py 'https://www.pornhub.com/video/search?search=latina' --pages 2 --min-score 6.5 --limit-per-page 20
"""

import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path
from subprocess import TimeoutExpired

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"
REFERER = "https://www.pornhub.com/"
YTDLP = ["uv", "run", "yt-dlp"]

PROJ = Path(__file__).parent
THUMB_DIR = PROJ / "thumbs"
VIDEO_DIR = PROJ / "videos"
SCORER = PROJ / "attractiveness.py"
RESULTS_FILE = PROJ / "results.json"


def load_results():
    if RESULTS_FILE.exists():
        try:
            return json.loads(RESULTS_FILE.read_text())
        except (json.JSONDecodeError, ValueError):
            return []
    return []


def save_results(results):
    RESULTS_FILE.write_text(json.dumps(results, indent=2))


def fetch_video_ids(url: str, page: int) -> list[dict]:
    cmd = [
        *YTDLP, "--dump-json", "--flat-playlist",
        "--playlist-end", "50",
        "--impersonate", "Chrome-131",
        f"{url}&page={page}" if "?" in url else f"{url}?page={page}",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    videos = []
    for line in result.stdout.strip().split("\n"):
        if not line:
            continue
        videos.append(json.loads(line))
    return videos


def resolve_thumbnails(video_ids: list[str], batch_size: int = 10) -> list[dict]:
    out = []
    total_batches = (len(video_ids) + batch_size - 1) // batch_size
    for i in range(0, len(video_ids), batch_size):
        batch_num = i // batch_size + 1
        batch = video_ids[i:i + batch_size]
        urls = [f"https://www.pornhub.com/view_video.php?viewkey={vid}" for vid in batch]
        print(f"    batch {batch_num}/{total_batches}...", end="", flush=True)
        cmd = [*YTDLP, "--dump-json", "--skip-download", "--impersonate", "Chrome-131", *urls]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        lines = [l for l in result.stdout.strip().split("\n") if l]
        print(f" {len(lines)} ok", flush=True)
        if result.stderr:
            err_lines = [l for l in result.stderr.strip().split("\n") if l and "WARNING" in l]
            for el in err_lines:
                print(f"      {el}", flush=True)
        for line in lines:
            d = json.loads(line)
            out.append({
                "title": d["title"],
                "id": d["id"],
                "thumb_url": d.get("thumbnail", ""),
                "webpage_url": d.get("webpage_url", ""),
            })
    return out


def clean_filename(title: str, vid_id: str, ext: str) -> str:
    keep = "".join(c if c.isalnum() or c in " _-" else "_" for c in title)
    keep = keep.strip().replace(" ", "_")[:60]
    return f"{keep}__{vid_id}.{ext}"


def download_url(url: str, path: Path) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": REFERER})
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


def download_video(webpage_url: str, vid_id: str, title: str) -> Path | None:
    fname = clean_filename(title, vid_id, "%(ext)s")
    tmpl = str(VIDEO_DIR / fname)
    cmd = [*YTDLP, "--no-playlist", "--impersonate", "Chrome-131", "-o", tmpl, webpage_url]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except TimeoutExpired:
        print("  download timed out", file=sys.stderr)
        return None
    if result.returncode != 0:
        print(f"  yt-dlp failed: {result.stderr.strip()[-200:]}", file=sys.stderr)
        return None
    files = sorted(VIDEO_DIR.glob(f"{fname.rsplit('.',1)[0]}*"))
    return files[0] if files else None


def print_report(results: list[dict]):
    if not results:
        print("\nNo results.")
        return

    col_title = 55
    col_score = 9
    col_status = 10

    hdr = f"{'Title':<{col_title}} {'Score':>{col_score}}  {'Status':<{col_status}}"
    sep = "-" * len(hdr)
    print(f"\n{sep}")
    print(hdr)
    print(sep)

    for r in results:
        title = r["title"][:col_title]
        score = r.get("rating")
        dl = r.get("downloaded")

        if score is not None:
            score_str = f"{score:5.1f}/10"
        elif r.get("noface"):
            score_str = "  NOFACE "
        elif r.get("child"):
            score_str = "  CHILD  "
        elif r.get("error"):
            score_str = "   ERR   "
        else:
            score_str = "   ---   "

        if dl:
            status = f"DL {r['dl_filename'][:20]}"
        elif score is not None and score < (r.get("_min_score", 7)):
            status = "skipped"
        elif r.get("noface"):
            status = "no face"
        elif r.get("child"):
            status = "child"
        else:
            status = "error"

        print(f"{title:<{col_title}} {score_str:>{col_score}}  {status:<{col_status}}")
    print(sep)

    downloaded = [r for r in results if r.get("downloaded")]
    if downloaded:
        print(f"\nDownloaded {len(downloaded)} videos to: {VIDEO_DIR}")
        for r in downloaded:
            print(f"  {r['dl_filename']}")

    rated = [r for r in results if r.get("rating") is not None]
    if rated:
        rated.sort(key=lambda r: r["rating"], reverse=True)
        print(f"\nTop rated:")
        for i, r in enumerate(rated[:5], 1):
            flag = " [DOWNLOADED]" if r.get("downloaded") else ""
            print(f"  {i}. {r['title'][:60]} — {r['rating']:.1f}/10{flag}")


def process_info(info, args, processed_ids, results):
    vid_id = info["id"]
    if vid_id in processed_ids:
        return

    thumb_fname = clean_filename(info["title"], vid_id, "jpg")
    thumb_path = THUMB_DIR / thumb_fname

    if not info["thumb_url"]:
        print(f"  no thumbnail URL")
        results.append({"id": vid_id, "title": info["title"], "error": "no url"})
        save_results(results)
        return

    if thumb_path.exists():
        print(f"  thumb cached")
    else:
        if not download_url(info["thumb_url"], thumb_path):
            results.append({"id": vid_id, "title": info["title"], "error": "download fail"})
            save_results(results)
            return

    score_data = score_image(thumb_path)
    result = {
        "id": vid_id,
        "title": info["title"],
        "thumb": thumb_fname,
        "_min_score": args.min_score,
    }

    if score_data is None:
        result["error"] = "scorer fail"
        print("  scorer failed")
    elif not score_data:
        result["noface"] = True
        print("  no face detected")
    else:
        rating = score_data.get("rating")
        result["rating"] = rating
        if score_data.get("warning"):
            result["child"] = True
            print(f"  {score_data['warning']}")
        elif rating is not None:
            print(f"  score: {rating:.1f}/10")

            if not args.dry_run and rating >= args.min_score:
                print(f"  DOWNLOADING...")
                dl_path = download_video(info["webpage_url"], vid_id, info["title"])
                if dl_path:
                    result["downloaded"] = True
                    result["dl_filename"] = dl_path.name
                    print(f"  saved: {dl_path.name}")
                else:
                    print("  download failed")

    results.append(result)
    save_results(results)


def main():
    parser = argparse.ArgumentParser(
        description="Scrape PornHub, score thumbnails, download top-rated videos",
    )
    parser.add_argument("url", help="PornHub playlist/search URL")
    parser.add_argument("--pages", type=int, default=1, help="Pages to scrape")
    parser.add_argument("--min-score", type=float, default=7.0, help="Minimum score to download (default 7)")
    parser.add_argument("--limit-per-page", type=int, default=50, help="Videos per page (default 50)")
    parser.add_argument("--dry-run", action="store_true", help="Score only, skip downloads")
    parser.add_argument("--reset", action="store_true", help="Ignore saved results, start fresh")
    args = parser.parse_args()

    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)

    results = [] if args.reset else load_results()
    processed_ids = {r["id"] for r in results if r.get("id")}
    n_processed = len(results)

    for page in range(1, args.pages + 1):
        print(f"\n--- Page {page}/{args.pages} ---")
        videos = fetch_video_ids(args.url, page)
        if not videos:
            print("  No videos found, skipping.")
            continue

        ids = [v["id"] for v in videos[:args.limit_per_page]]
        new_ids = [vid for vid in ids if vid not in processed_ids]
        already = len(ids) - len(new_ids)

        if not new_ids:
            print(f"  All {len(ids)} videos already processed, skipping.")
            continue

        print(f"  Resolving {len(new_ids)} thumbnails ({already} already done)...")
        page_infos = resolve_thumbnails(new_ids)

        for info in page_infos:
            n_processed += 1
            print(f"\n[{n_processed}] {info['title'][:70]}")
            process_info(info, args, processed_ids, results)

    print_report(results)


if __name__ == "__main__":
    main()
