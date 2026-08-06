# HotHub

Enterprise-grade pornography triage for the single-user environment.

HotHub scrapes PornHub listings, scores faces in video thumbnails, and optionally downloads videos above a configured score. This replaces an inefficient manual process with an inefficient GPU process.

## Warning

This program accesses an adult website and can download explicit material.

- Adults only.
- Check local law and site terms.
- Do not run this on a corporate network unless you enjoy meetings with people who say "policy framework."
- Exclude `videos/` from backups. Your disaster-recovery plan does not require this data.
- If you run it in production, you must first explain what "production" means here.

## How it works

1. `yt-dlp` reads a listing or search page.
2. HotHub downloads and caches the thumbnails.
3. OpenCV finds the largest face and extracts 68 landmarks.
4. A ResNet-18 model trained on SCUT-FBP5500 assigns an attractiveness score.
5. Scores are converted from the model's 1–5 scale to 0–10.
6. `phrank.py` downloads videos that meet the configured threshold, unless `--dry-run` is set. This is called governance.

Faces with child-like proportions are not scored. This check is a heuristic, not age verification.

## Requirements

- Python 3.13 or newer
- [`uv`](https://docs.astral.sh/uv/)
- Network access
- Linux/OpenCV with the Haar cascade at:
  `/usr/share/opencv5/haarcascades/haarcascade_frontalface_default.xml`
- Disk space, briefly

PyTorch is not small. Neither are videos. Capacity planning remains your problem.

## Install

```bash
git clone <repository-url>
cd hothub
uv sync
```

The ResNet weights are downloaded from Hugging Face on first use and cached as `resnet18_py3.pth`. The download is about 86 MB.

The landmark model, `lbfmodel.yaml`, is included in the repository because one large binary dependency was apparently not enough.

## Usage

### Score local images

```bash
uv run python attractiveness.py image.jpg
uv run python attractiveness.py image-1.jpg image-2.jpg --json
uv run python attractiveness.py image.jpg --verbose
```

### Rank thumbnails

`thumbrank.py` fetches a limited set of thumbnails, scores them, and prints a table. It does not download videos.

```bash
uv run python thumbrank.py \
  'https://www.pornhub.com/video?o=mv' \
  --limit 10
```

### Process multiple pages

Start with a dry run. You will ignore this advice later, but it must be documented:

```bash
uv run python phrank.py \
  'https://www.pornhub.com/video?o=mv' \
  --pages 2 \
  --limit-per-page 20 \
  --min-score 7.0 \
  --dry-run
```

Remove `--dry-run` to convert scoring errors into disk-usage errors:

```bash
uv run python phrank.py \
  'https://www.pornhub.com/video?o=mv' \
  --pages 2 \
  --limit-per-page 20 \
  --min-score 7.0
```

Search URLs are also accepted:

```bash
uv run python phrank.py \
  'https://www.pornhub.com/video/search?search=your+search' \
  --pages 3 \
  --min-score 7.5 \
  --dry-run
```

Previous results are loaded from `results.json`. Use `--reset` to start again:

```bash
uv run python phrank.py '<listing-url>' --pages 1 --dry-run --reset
```

`--reset` ignores the results file. It does not remove old thumbnails or videos. State management is not absolution.

## Files

| Path | Purpose |
| --- | --- |
| `attractiveness.py` | Detects, aligns, checks, and scores faces. HR, but automated. |
| `thumbrank.py` | Ranks a small batch of thumbnails without creating a storage incident. |
| `phrank.py` | Runs the multi-page pipeline and creates the storage incident. |
| `download_faces.py` | Downloads synthetic faces for testing. Test data with no legal department. |
| `lbfmodel.yaml` | OpenCV facial-landmark model. 54 MB of YAML, as nature intended. |
| `thumbs/` | Cached thumbnails. |
| `videos/` | Downloaded videos. Obviously. |
| `faces/` | Synthetic test images. |
| `results.json` | Saved processing results and future forensic evidence. |

Generated data, downloaded weights, and media directories are ignored by Git.

## Limitations

The score is not objective. It reproduces patterns and biases in the SCUT-FBP5500 training data. Results vary with lighting, pose, cropping, makeup, compression, and the current phase of the moon inside OpenCV.

- Only the largest detected face is scored.
- Images without a usable face or landmarks are skipped.
- The child-face check can produce false positives and false negatives.
- Site changes, blocking, or `yt-dlp` regressions can stop scraping. There is no SLA. There is barely an A.
- The OpenCV cascade path is hard-coded for the current Linux environment.
- Do not use these scores for decisions that matter.

## Troubleshooting

### No face detected

Use a clear, front-facing image with one prominent face. OpenCV is many things. Imaginative is not one of them.

### Haar cascade fails to load

Find the cascade on your system and update the path in `attractiveness.py`. Portability has been assigned to the reader.

### No videos returned

Confirm the URL is reachable in your region, then update the environment:

```bash
uv sync --upgrade
```

Test the URL directly with `yt-dlp` if the problem continues. If that also fails, the application is innocent and the network is guilty until proven otherwise.

### First run is slow

The model weights download on first use. Wait. Opening a second terminal will not make it faster, though it may improve morale.

## License

There is no license file. The source is visible. That is not the same as permission to deploy it across the enterprise.
