"""Summarize independent physical garment trials from reviewed CSV inputs."""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import mean, stdev


def _rows(path, fields):
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not set(fields).issubset(reader.fieldnames or []):
            raise ValueError(f"{path.name} must contain {', '.join(fields)}.")
        yield from reader


def _number(raw):
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("Ground truth and predictions must be finite.")
    return value


def analyze_measurements(path: Path) -> dict:
    fields = ("garment_id", "station_id", "category", "protocol", "dimension", "capture_id",
              "method", "reference_cm", "predicted_cm")
    errors = defaultdict(list)
    repeats = defaultdict(list)
    unavailable = defaultdict(int)
    seen = set()
    for row in _rows(path, fields):
        group = (row["category"], row["station_id"], row["protocol"], row["dimension"], row["method"])
        trial = (*group, row["garment_id"])
        key = (*trial, row["capture_id"])
        if any(not value for value in key) or key in seen:
            raise ValueError("Use nonempty identifiers and one row per trial/capture/dimension/method.")
        seen.add(key)
        reference = _number(row["reference_cm"])
        if reference <= 0:
            raise ValueError("Reference centimetres must be positive.")
        if not row["predicted_cm"].strip():
            unavailable[group] += 1
            continue
        predicted = _number(row["predicted_cm"])
        if predicted <= 0:
            raise ValueError("Predicted centimetres must be positive or blank.")
        error = predicted - reference
        errors[group].append({"garment_id": row["garment_id"], "capture_id": row["capture_id"],
                              "signed_error_cm": error, "absolute_error_cm": abs(error),
                              "relative_error_pct": 100 * abs(error) / reference})
        repeats[trial].append(predicted)
    summary = []
    for group in sorted(errors.keys() | unavailable.keys()):
        measurements = errors[group]
        summary.append(dict(zip(("category", "station_id", "protocol", "dimension", "method"), group)) | {
            "measured": len(measurements), "unavailable": unavailable[group],
            "mae_cm": mean(item["absolute_error_cm"] for item in measurements) if measurements else None,
            "bias_cm": mean(item["signed_error_cm"] for item in measurements) if measurements else None,
            "mean_relative_error_pct": mean(item["relative_error_pct"] for item in measurements) if measurements else None,
            "errors": measurements,
        })
    repeatability = [
        dict(zip(("category", "station_id", "protocol", "dimension", "method", "garment_id"), group)) | {
            "captures": len(values), "sample_sd_cm": stdev(values), "range_cm": max(values) - min(values)}
        for group, values in sorted(repeats.items()) if len(values) >= 2
    ]
    return {"dimension_accuracy": summary, "repeatability": repeatability}


def analyze_landmarks(path: Path, threshold_px: float) -> list:
    if not math.isfinite(threshold_px) or threshold_px <= 0:
        raise ValueError("Select a positive finite landmark threshold in pixels.")
    fields = ("category", "station_id", "protocol", "landmark", "method",
              "reference_x", "reference_y", "predicted_x", "predicted_y")
    groups = defaultdict(list)
    for row in _rows(path, fields):
        group = tuple(row[field] for field in fields[:5])
        reference = (_number(row["reference_x"]), _number(row["reference_y"]))
        predicted = (row["predicted_x"].strip(), row["predicted_y"].strip())
        if bool(predicted[0]) != bool(predicted[1]):
            raise ValueError("Provide both predicted coordinates or leave both blank.")
        error = math.dist(reference, tuple(map(_number, predicted))) if predicted[0] else None
        groups[group].append(error)
    result = []
    for group, errors in sorted(groups.items()):
        measured = [value for value in errors if value is not None]
        within = sum(value <= threshold_px for value in measured)
        result.append(dict(zip(fields, group)) | {
            "samples": len(errors), "missing": len(errors) - len(measured),
            "mean_localization_error_px": mean(measured) if measured else None,
            "threshold_px": threshold_px, "within_threshold_pct": 100 * within / len(errors),
        })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurements", type=Path)
    parser.add_argument("--landmarks", type=Path)
    parser.add_argument("--landmark-threshold-px", type=float)
    args = parser.parse_args()
    if args.landmarks and args.landmark_threshold_px is None:
        parser.error("--landmarks requires --landmark-threshold-px")
    result = analyze_measurements(args.measurements)
    if args.landmarks:
        result["landmark_accuracy"] = analyze_landmarks(args.landmarks, args.landmark_threshold_px)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
