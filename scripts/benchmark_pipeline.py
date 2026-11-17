"""Measure CPU time for repeated single-image synthetic pipeline runs.

This is a local software timing check, not a camera-latency or accuracy benchmark.
"""

from __future__ import annotations

import argparse
import platform
import statistics
import sys
import time
from pathlib import Path

import cv2

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from core.measurement_models import SegmentationParams
from core.pipeline import inspect_frame


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=3)
    args = parser.parse_args()
    if args.iterations < 1 or args.iterations > 500 or args.warmup < 0 or args.warmup > 50:
        parser.error("iterations must be 1..500 and warmup must be 0..50")

    image_path = PROJECT_ROOT / "data" / "samples" / "synthetic_rectangle.png"
    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if image is None:
        raise SystemExit(f"Synthetic benchmark image is unavailable: {image_path.name}")
    params = SegmentationParams()

    def run_once() -> None:
        inspect_frame(image, params, None, source_name="synthetic-benchmark", camera_id="synthetic")

    for _ in range(args.warmup):
        run_once()
    durations = []
    for _ in range(args.iterations):
        started = time.perf_counter()
        run_once()
        durations.append((time.perf_counter() - started) * 1000)
    ordered = sorted(durations)
    p95 = ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]
    print(f"platform={platform.platform()}")
    print(f"python={platform.python_version()} opencv={cv2.__version__} image={image.shape[1]}x{image.shape[0]}")
    print(f"iterations={len(durations)} warmup={args.warmup} mean_ms={statistics.mean(durations):.2f} median_ms={statistics.median(durations):.2f} p95_ms={p95:.2f}")
    print("synthetic CPU pipeline timing only; not camera latency, physical accuracy, or production capacity")


if __name__ == "__main__":
    main()
