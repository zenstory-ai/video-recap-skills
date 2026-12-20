"""Local cache manager for lightweight permissive-license ONNX vision models.

Stdlib-only at import time so every skill module imports cleanly without heavy runtime deps.
Weights are downloaded on first demand into the local cache directory and verified by SHA-256;
large binaries are never committed to git.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

__all__ = [
    "MODEL_REGISTRY",
    "cache_dir",
    "ensure_model",
    "model_path",
    "model_status",
    "verify_sha256",
]

_CHUNK_BYTES = 1024 * 256

# Verified OpenCV Zoo ONNX weights (permissive Apache-2.0 / MIT licenses, exact Git-LFS SHA-256).
MODEL_REGISTRY: dict[str, dict[str, Any]] = {
    "yunet": {
        "filename": "face_detection_yunet_2023mar.onnx",
        "license": "MIT",
        "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        "size_bytes": 232589,
        "purpose": "face detection & 5-point eye/mouth landmarks for portrait reframing and QA",
        "urls": (
            "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
            "https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
        ),
    },
    "mediapipe_pose": {
        "filename": "pose_estimation_mediapipe_2023mar.onnx",
        "license": "Apache-2.0",
        "sha256": "9d89c599319a18fb7d2e28451a883476164543182bafca5f09eb2cf767ed2f3f",
        "size_bytes": 5557238,
        "purpose": "lightweight head/shoulder/upper-body pose landmarks for reframing",
        "urls": (
            "https://github.com/opencv/opencv_zoo/raw/main/models/pose_estimation_mediapipe/pose_estimation_mediapipe_2023mar.onnx",
            "https://huggingface.co/opencv/pose_estimation_mediapipe/resolve/main/pose_estimation_mediapipe_2023mar.onnx",
        ),
    },
    "mediapipe_person": {
        "filename": "person_detection_mediapipe_2023mar.onnx",
        "license": "Apache-2.0",
        "sha256": "47fd5599d6fa17608f03e0eb0ae230baa6e597d7e8a2c8199fe00abea55a701f",
        "size_bytes": 11990159,
        "purpose": "person ROI detector paired with pose estimation when faces are turned away",
        "urls": (
            "https://github.com/opencv/opencv_zoo/raw/main/models/person_detection_mediapipe/person_detection_mediapipe_2023mar.onnx",
            "https://huggingface.co/opencv/person_detection_mediapipe/resolve/main/person_detection_mediapipe_2023mar.onnx",
        ),
    },
    "yolox_s": {
        "filename": "object_detection_yolox_2022nov.onnx",
        "license": "Apache-2.0",
        "sha256": "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
        "size_bytes": 35858002,
        "purpose": "general person/subject bounding boxes for multi-person and no-face fallback",
        "urls": (
            "https://github.com/opencv/opencv_zoo/raw/main/models/object_detection_yolox/object_detection_yolox_2022nov.onnx",
            "https://huggingface.co/opencv/object_detection_yolox/resolve/main/object_detection_yolox_2022nov.onnx",
        ),
    },
}


def cache_dir(override: str | Path | None = None) -> Path:
    """Resolve the local model cache directory (env override or `~/.cache/video-recap/models`)."""
    if override is not None:
        return Path(override).expanduser()
    env_dir = os.environ.get("VIDEO_RECAP_MODEL_CACHE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".cache" / "video-recap" / "models"


def _get_spec(name: str) -> dict[str, Any]:
    if name not in MODEL_REGISTRY:
        raise KeyError(f"Unknown model {name!r}; expected one of {sorted(MODEL_REGISTRY)}")
    return MODEL_REGISTRY[name]


def model_path(name: str, *, cache_root: str | Path | None = None) -> Path:
    """Return the expected local cache path for a registered model without downloading."""
    spec = _get_spec(name)
    return cache_dir(cache_root) / str(spec["filename"])


def verify_sha256(path: str | Path, expected: str) -> bool:
    """Return True when `path` exists and its SHA-256 matches `expected` (case-insensitive)."""
    target = Path(path)
    if not target.is_file():
        return False
    digest = hashlib.sha256()
    with target.open("rb") as fh:
        while chunk := fh.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest().lower() == expected.strip().lower()


def model_status(name: str | None = None, *, cache_root: str | Path | None = None) -> dict[str, Any]:
    """Pure offline inspection of cached model weights (never downloads)."""
    root = cache_dir(cache_root)
    names = [name] if name is not None else sorted(MODEL_REGISTRY)
    items: dict[str, dict[str, Any]] = {}
    for key in names:
        spec = _get_spec(key)
        dest = root / str(spec["filename"])
        exists = dest.is_file()
        valid = verify_sha256(dest, str(spec["sha256"])) if exists else False
        items[key] = {
            "filename": spec["filename"],
            "license": spec["license"],
            "path": str(dest),
            "cached": valid,
            "corrupt": exists and not valid,
            "size_bytes": spec["size_bytes"],
        }
    return {"cache_dir": str(root), "models": items}


def _download_to_temp(url: str, dest_dir: Path, timeout: float) -> Path:
    req = urllib.request.Request(url, headers={"User-Agent": "video-recap-skills/1.0"})
    tmp_path: Path | None = None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=dest_dir, prefix=".model_", suffix=".tmp", delete=False,
            ) as fh:
                tmp_path = Path(fh.name)
                while chunk := resp.read(_CHUNK_BYTES):
                    fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())
        return tmp_path
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def ensure_model(
    name: str,
    *,
    allow_download: bool = True,
    timeout: float = 120.0,
    cache_root: str | Path | None = None,
) -> Path:
    """Return verified local weight path, downloading once by SHA-256 on cache miss."""
    spec = _get_spec(name)
    root = cache_dir(cache_root)
    dest = root / str(spec["filename"])
    expected_sha = str(spec["sha256"])

    if dest.is_file() and verify_sha256(dest, expected_sha):
        return dest
    if not allow_download:
        raise FileNotFoundError(
            f"Model {name!r} ({spec['filename']}) not cached at {dest} and downloads are disabled."
        )

    root.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    for url in spec["urls"]:
        tmp_path: Path | None = None
        try:
            tmp_path = _download_to_temp(str(url), root, timeout=timeout)
            if not verify_sha256(tmp_path, expected_sha):
                tmp_path.unlink(missing_ok=True)
                errors.append(f"{url}: sha256 mismatch (expected {expected_sha[:12]}...)")
                continue
            os.replace(tmp_path, dest)
            return dest
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            errors.append(f"{url}: {exc}")

    raise RuntimeError(f"Failed to download verified model {name!r}: {'; '.join(errors)}")
