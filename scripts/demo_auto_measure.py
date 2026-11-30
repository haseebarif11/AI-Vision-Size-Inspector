"""Run the standalone demo shirt engine and save reviewable image evidence."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.demo_garment_measurement import inspect_tshirt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/demo_measurement_runs"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for image_path in args.images:
        result = inspect_tshirt(image_path)
        prefix = args.output / image_path.stem
        original = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        cv2.imwrite(f"{prefix}_original.png", original)
        cv2.imwrite(f"{prefix}_mask.png", result.mask)
        cv2.imwrite(f"{prefix}_annotated.png", result.preview)
        report = {"image": str(image_path), "body_length_px": result.body_length_px,
                  "chest_width_px": result.chest_width_px,
                  "body_length_endpoints": result.body_length_endpoints,
                  "chest_width_endpoints": result.chest_width_endpoints,
                  "diagnostics": result.diagnostics, "method": result.method,
                  "label": "DEMO ESTIMATE — NOT PHYSICALLY VERIFIED."}
        Path(f"{prefix}_diagnostics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
