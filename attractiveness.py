#!/usr/bin/env python3
"""
Estimate conventional facial attractiveness from an image using a pretrained
CNN regressor instead of hand-picked geometric ratios.

Model: ResNet-18 fine-tuned on SCUT-FBP5500 (5500 faces, each rated 1-5 by
~60 human raters), via Gustrd/SCUT-FBP5500-PyTorch-Model on Hugging Face.
Reported correlation with human ratings ~0.87 (MAE ~0.27 on the 1-5 scale).
Weights are downloaded once and cached alongside this script.

A landmark-based child-face check still gates scoring: faces that look
child-like are refused a rating rather than scored, regardless of what the
model would output.

Usage:
    uv run python attractiveness.py <image_path> [-v] [--json]
"""

import argparse
import contextlib
import ctypes
import ctypes.util
import json
import math
import os
import sys
import urllib.request
from pathlib import Path
from typing import Optional, Tuple

import cv2
import numpy as np
import torch
import torchvision.models as models
import torchvision.transforms as T

FACE_SIZE = 512
CNN_INPUT = 224
MODEL_PATH = str(Path(__file__).parent / "lbfmodel.yaml")
BEAUTY_MODEL_PATH = Path(__file__).parent / "resnet18_py3.pth"
BEAUTY_MODEL_URL = (
    "https://huggingface.co/Gustrd/SCUT-FBP5500-PyTorch-Model/"
    "resolve/main/resnet18_py3.pth"
)

_IMAGENET_MEAN = [0.485, 0.456, 0.406]
_IMAGENET_STD = [0.229, 0.224, 0.225]

_FACEMARK = None
_BEAUTY_MODEL = None
_PREPROCESS = T.Compose(
    [
        T.ToPILImage(),
        T.Resize((256, 256)),
        T.CenterCrop(CNN_INPUT),
        T.ToTensor(),
        T.Normalize(mean=_IMAGENET_MEAN, std=_IMAGENET_STD),
    ]
)


@contextlib.contextmanager
def _suppress_native_stdout():
    """cv2.face's loadModel prints straight to the C-level stdout fd, which
    ordinary sys.stdout redirection can't catch and which corrupts --json
    output. Temporarily redirect fd 1 to /dev/null around the call."""
    libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
    stdout_fd = sys.stdout.fileno()
    saved_fd = os.dup(stdout_fd)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        libc.fflush(None)
        os.dup2(devnull_fd, stdout_fd)
        yield
    finally:
        libc.fflush(None)
        os.dup2(saved_fd, stdout_fd)
        os.close(devnull_fd)
        os.close(saved_fd)


def _get_facemark():
    global _FACEMARK
    if _FACEMARK is None:
        _FACEMARK = cv2.face.createFacemarkLBF()
        with _suppress_native_stdout():
            _FACEMARK.loadModel(MODEL_PATH)
    return _FACEMARK


def _remap_checkpoint_key(key: str) -> str:
    """The published checkpoint wraps each BasicBlock's conv/bn pair in an
    extra 'group1.' module and the stem/head in 'group1.'/'group2.', instead
    of torchvision's flat resnet18 naming. Undo that wrapping."""
    if key.startswith("group1.conv1"):
        return key.replace("group1.conv1", "conv1")
    if key.startswith("group1.bn1"):
        return key.replace("group1.bn1", "bn1")
    if key.startswith("group2.fullyconnected"):
        return key.replace("group2.fullyconnected", "fc")
    if key.startswith("layer"):
        return key.replace(".group1.", ".")
    return key


def _get_beauty_model():
    global _BEAUTY_MODEL
    if _BEAUTY_MODEL is None:
        if not BEAUTY_MODEL_PATH.exists():
            print(f"Downloading beauty model to {BEAUTY_MODEL_PATH} ...", file=sys.stderr)
            urllib.request.urlretrieve(BEAUTY_MODEL_URL, BEAUTY_MODEL_PATH)
        checkpoint = torch.load(BEAUTY_MODEL_PATH, map_location="cpu", weights_only=False)
        raw_state_dict = checkpoint["state_dict"] if "state_dict" in checkpoint else checkpoint
        state_dict = {_remap_checkpoint_key(k): v for k, v in raw_state_dict.items()}
        model = models.resnet18(num_classes=1)
        model.load_state_dict(state_dict)
        model.eval()
        _BEAUTY_MODEL = model
    return _BEAUTY_MODEL


def load_image(path: str) -> np.ndarray:
    img = cv2.imread(path)
    if img is None:
        raise FileNotFoundError(f"Cannot load image: {path}")
    return img


def prepare(path: str, verbose: bool) -> Tuple[np.ndarray, np.ndarray] | None:
    img = load_image(path)
    face_cascade = cv2.CascadeClassifier(
        "/usr/share/opencv5/haarcascades/haarcascade_frontalface_default.xml"
    )
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    faces = face_cascade.detectMultiScale(gray, 1.15, 6, minSize=(60, 60))
    if len(faces) == 0:
        print(f"No face detected in {path}")
        return

    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])

    pad = 0.5
    cx, cy = x + w / 2, y + h / 2
    crop_sz = int(max(w, h) * (1 + pad * 2))
    x1 = max(0, int(cx - crop_sz / 2))
    y1 = max(0, int(cy - crop_sz / 2))
    x2 = min(img.shape[1], x1 + crop_sz)
    y2 = min(img.shape[0], y1 + crop_sz)

    face_crop = img[y1:y2, x1:x2]
    face = cv2.resize(face_crop, (FACE_SIZE, FACE_SIZE))

    if verbose:
        print(f"  Loaded {path}, face: {FACE_SIZE}x{FACE_SIZE}")

    return face


def _landmarks(face: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(face, cv2.COLOR_BGR2GRAY)
    fm = _get_facemark()
    _, landmarks = fm.fit(gray, np.array([[0, 0, FACE_SIZE, FACE_SIZE]], dtype=np.int32))
    if landmarks is None or len(landmarks) == 0:
        raise RuntimeError("No landmarks detected")
    return landmarks[0].reshape(68, 2)


def _dist(lm, i, j):
    return float(np.linalg.norm(lm[i] - lm[j]))


def _child_check(lm: np.ndarray) -> Optional[str]:
    """Return a reason string if the face appears to be a child, else None."""
    bizyg = _dist(lm, 0, 16)
    face_h = _dist(lm, 8, 27)
    eye_w = (_dist(lm, 36, 39) + _dist(lm, 42, 45)) / 2
    eye_face_ratio = (eye_w * 2) / max(bizyg, 1)

    face_ratio = face_h / max(bizyg, 1)

    if eye_face_ratio > 0.55:
        return "child-like eye proportions"
    if face_ratio > 0.95:
        return "child-like face proportions"
    if eye_face_ratio > 0.50 and face_ratio > 0.85:
        return "child-like proportions"
    return None


def _align_and_crop_for_cnn(face: np.ndarray, lm: np.ndarray, verbose: bool = False) -> np.ndarray:
    """SCUT-FBP5500's training images are tightly cropped, level, front-on
    face photos. Our landmark-detection crop (FACE_SIZE, 50% padding) is
    framed very differently, which shifts CNN predictions off-distribution.
    Rotate to level the eyes and crop tightly to the face so the model sees
    something close to what it was trained on."""
    left_eye = lm[36:42].mean(axis=0)
    right_eye = lm[42:48].mean(axis=0)
    angle = math.degrees(math.atan2(right_eye[1] - left_eye[1], right_eye[0] - left_eye[0]))

    h, w = face.shape[:2]
    center = (w / 2, h / 2)
    rot_mat = cv2.getRotationMatrix2D(center, angle, 1.0)
    rotated = cv2.warpAffine(face, rot_mat, (w, h))

    ones = np.ones((lm.shape[0], 1))
    rotated_lm = (rot_mat @ np.hstack([lm, ones]).T).T

    x_min, x_max = rotated_lm[:, 0].min(), rotated_lm[:, 0].max()
    y_top = min(rotated_lm[19, 1], rotated_lm[24, 1])
    y_bottom = rotated_lm[8, 1]

    face_w = x_max - x_min
    face_h = y_bottom - y_top
    margin_x = face_w * 0.20
    margin_top = face_h * 0.55
    margin_bottom = face_h * 0.15

    x1 = max(0, int(x_min - margin_x))
    x2 = min(w, int(x_max + margin_x))
    y1 = max(0, int(y_top - margin_top))
    y2 = min(h, int(y_bottom + margin_bottom))

    crop = rotated[y1:y2, x1:x2]
    if crop.size == 0:
        return face

    side = max(crop.shape[0], crop.shape[1])
    aligned = cv2.resize(crop, (side, side))

    if verbose:
        print(f"  aligned crop: rotated {angle:.1f}deg, {x2-x1}x{y2-y1} -> {side}x{side}")

    return aligned


def predict_beauty(face: np.ndarray, verbose: bool = False) -> Tuple[float, float]:
    """Run the SCUT-FBP5500 ResNet-18 regressor. Returns (raw, clamped) scores
    on the dataset's native 1-5 scale."""
    rgb = cv2.cvtColor(face, cv2.COLOR_BGR2RGB)
    tensor = _PREPROCESS(rgb).unsqueeze(0)

    model = _get_beauty_model()
    with torch.no_grad():
        raw = float(model(tensor).item())

    clamped = max(1.0, min(5.0, raw))

    if verbose:
        print(f"  raw model score={raw:.3f} clamped={clamped:.3f} (scale 1-5)")

    return raw, clamped


def analyze(path: str, verbose: bool = False) -> dict:
    result: dict = {"image": path}
    face = prepare(path, verbose)
    if face is None:
        return {}

    try:
        lm = _landmarks(face)
    except RuntimeError as e:
        raise RuntimeError(f"No landmarks detected in {path}") from e

    if verbose:
        print("  Landmarks: 68 pts")

    reason = _child_check(lm)
    if reason:
        result["warning"] = f"Face not scored: {reason}"
        result["raw_model_score"] = None
        result["rating"] = None
        return result

    aligned = _align_and_crop_for_cnn(face, lm, verbose)
    raw, clamped = predict_beauty(aligned, verbose)
    result["raw_model_score"] = raw
    result["rating"] = (clamped - 1.0) / 4.0 * 10.0

    return result


def _print_summary(result: dict):
    warning = result.get("warning")
    rating = result.get("rating")
    if warning:
        print(f"  WARNING: {warning}")
    elif rating is not None:
        print(f"  Model score : {result['raw_model_score']:.3f} / 5")
        print(f"  Rating      : {rating:.1f} / 10")


def main():
    parser = argparse.ArgumentParser(
        description="Estimate conventional facial attractiveness",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("image", nargs="+", help="Path(s) to image file(s)")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    results = []
    for img_path in args.image:
        if not args.json:
            print(f"\n{'='*60}")
            print(f"Analyzing: {img_path}")
            print(f"{'='*60}")
        try:
            result = analyze(img_path, verbose=args.verbose)
            results.append(result)
            if not args.json and not args.verbose:
                _print_summary(result)
        except Exception as e:
            print(f"  ERROR: {e}", file=sys.stderr)
            results.append({"image": img_path, "error": str(e)})
            if not args.json:
                sys.exit(1)

    if args.json:
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
