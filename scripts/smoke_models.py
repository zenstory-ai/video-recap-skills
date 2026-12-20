#!/usr/bin/env python3
"""Local developer smoke check for real open-source model caching and optional runtime deps.

Not executed in fast CI; run manually on a dev machine after `pip install -e .`:
    python3 scripts/smoke_models.py [--download yunet]
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "video-recap" / "scripts"))

import _models  # noqa: E402
import _vision  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect local runtime deps, download verified ONNX models, and run forward inference smoke.")
    parser.add_argument(
        "--download",
        nargs="*",
        choices=sorted(_models.MODEL_REGISTRY),
        help="Download & SHA-256 verify the listed models into the local cache.",
    )
    args = parser.parse_args(argv)

    deps = {}
    for mod in ("numpy", "scipy", "cv2", "onnxruntime", "demucs", "PIL"):
        try:
            loaded = importlib.import_module(mod)
            deps[mod] = getattr(loaded, "__version__", "installed")
        except ImportError:
            deps[mod] = None

    downloaded: dict[str, str] = {}
    for name in args.download or ():
        downloaded[name] = str(_models.ensure_model(name, allow_download=True))

    inference: dict[str, Any] = {}
    if deps.get("numpy") and deps.get("cv2"):
        import numpy as np

        dummy = np.full((360, 640, 3), 120, dtype=np.uint8)
        faces, f_warns = _vision.detect_faces_bgr_with_status(dummy, allow_download=False)
        inference["yunet"] = {"ok": not f_warns, "faces": len(faces), "warnings": f_warns}
        persons, p_warns = _vision.detect_persons_bgr(dummy, allow_download=False)
        inference["yolox_s"] = {"ok": not p_warns, "persons": len(persons), "warnings": p_warns}

    report = {
        "python": sys.version.split()[0],
        "deps": deps,
        "downloaded": downloaded,
        "inference": inference,
        "cache": _models.model_status(),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
