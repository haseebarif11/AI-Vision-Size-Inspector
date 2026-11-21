"""Optional ONNX adapters for administrator-provisioned local garment models."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path

import cv2
import numpy as np

from core.garment_vision import CategoryPrediction, InstanceCandidate, NamedLandmark

CATEGORY_MAP = {
    "shirt": "SHIRT", "short sleeve top": "SHIRT", "long sleeve top": "SHIRT",
    "trouser": "TROUSER", "trousers": "TROUSER",
}


@dataclass(frozen=True)
class ModelBundle:
    instances: object = None
    classifier: object = None
    landmarks: object = None
    status: str = "DISABLED"
    details: tuple[str, ...] = ()
    revision: str | None = None


def _vector(values, size, name):
    vector = np.asarray(values, dtype=np.float32)
    if vector.shape != (size,) or not np.isfinite(vector).all():
        raise ValueError(f"{name} must contain {size} finite values.")
    return vector


def _threshold(cfg, name):
    value = float(cfg[name])
    if not math.isfinite(value) or not 0 < value <= 1:
        raise ValueError(f"{name} must be in (0, 1].")
    return value


def _probabilities(values, kind):
    if not np.isfinite(values).all():
        raise ValueError("Model scores contain non-finite values.")
    if kind == "logits":
        shifted = np.exp(values - np.max(values))
        return shifted / shifted.sum()
    if (kind != "probabilities" or np.any((values < 0) | (values > 1))
            or not np.isclose(values.sum(), 1, atol=0.01)):
        raise ValueError("Expected class probabilities or explicitly configured logits.")
    return values


def _crop(image, mask):
    x, y, w, h = cv2.boundingRect(mask)
    if w < 2 or h < 2:
        raise ValueError("Garment crop is empty.")
    pixels = image[y:y + h, x:x + w]
    within = mask[y:y + h, x:x + w] != 0
    return np.where(within[..., None], pixels, 255).astype(np.uint8), (x, y, w, h)


class LocalOnnx:
    """One pinned local ONNX graph with a declared preprocessing contract."""

    def __init__(self, cfg, path, digest):
        import onnxruntime

        input_size = cfg["input_size"]
        if (not isinstance(input_size, list) or len(input_size) != 2
                or any(type(v) is not int or not 8 <= v <= 2048 for v in input_size)):
            raise ValueError("input_size must be [width, height] in the range 8–2048.")
        self.size = tuple(input_size)
        self.mean = _vector(cfg.get("mean", [0, 0, 0]), 3, "Mean")
        self.std = _vector(cfg.get("std", [1, 1, 1]), 3, "Standard deviation")
        if (self.std <= 0).any():
            raise ValueError("Standard deviation must be positive.")
        self.threshold = _threshold(cfg, "score_threshold")
        version = cfg["version"]
        license_ref = cfg["license_reference"]
        if any(not isinstance(value, str) or not value.strip() for value in (license_ref, version)):
            raise ValueError("Model version and license reference are required.")
        self.version = f"{version}@sha256:{digest}"
        self.session = onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        inputs = self.session.get_inputs()
        if len(inputs) != 1 or inputs[0].type != "tensor(float)":
            raise ValueError("The model must have a single floating-point NCHW input.")
        expected = (1, 3, self.size[1], self.size[0])
        if len(inputs[0].shape) != 4 or any(
                isinstance(got, int) and got != want for got, want in zip(inputs[0].shape, expected)):
            raise ValueError("The graph input dimensions do not match the model manifest.")
        self.input_name = inputs[0].name
        self.output_names = {item.name for item in self.session.get_outputs()}

    def run(self, image, outputs):
        if not all(name in self.output_names for name in outputs):
            raise ValueError("A configured output is absent from the graph.")
        rgb = cv2.cvtColor(cv2.resize(image, self.size, interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        tensor = (rgb.astype(np.float32) / 255.0 - self.mean) / self.std
        tensor = np.ascontiguousarray(tensor.transpose(2, 0, 1)[None])
        return self.session.run(outputs, {self.input_name: tensor})


class OnnxInstances:
    def __init__(self, graph, cfg):
        self.graph = graph
        self.version = graph.version
        self.outputs = [cfg["masks_output"], cfg["scores_output"]]
        self.mask_threshold = _threshold(cfg, "mask_threshold")

    def predict_instances(self, image):
        masks, scores = self.graph.run(image, self.outputs)
        if (masks.ndim != 4 or masks.shape[0] != 1 or masks.shape[1] > 128
                or min(masks.shape[2:]) < 1 or scores.shape != masks.shape[:2]
                or not np.isfinite(masks).all() or not np.isfinite(scores).all()
                or np.any((masks < 0) | (masks > 1)) or np.any((scores < 0) | (scores > 1))):
            raise ValueError("Expected [1,N,H,W] mask probabilities and [1,N] instance scores.")
        accepted = np.flatnonzero(scores[0] >= self.graph.threshold)
        if len(accepted) > 8:
            # The scene must be refused without allocating one full frame per detection.
            return [InstanceCandidate(None, float(scores[0, index])) for index in accepted[:2]]
        results = []
        for index in accepted:
            resized = cv2.resize(masks[0, index], (image.shape[1], image.shape[0]), interpolation=cv2.INTER_LINEAR)
            results.append(InstanceCandidate((resized >= self.mask_threshold).astype(np.uint8) * 255,
                                             float(scores[0, index])))
        return results


class OnnxClassifier:
    def __init__(self, graph, cfg):
        self.graph = graph
        self.version = graph.version
        self.output = cfg["output"]
        self.kind = cfg["scores"]
        self.margin = _threshold(cfg, "minimum_margin")
        self.labels = cfg["labels"]
        if (not isinstance(self.labels, list) or len(self.labels) < 2
                or any(not isinstance(label, str) or not label.strip() for label in self.labels)
                or len(set(self.labels)) != len(self.labels)):
            raise ValueError("Supply the unique class labels in model output order.")

    def predict_category(self, image, mask):
        cropped, box = _crop(image, mask)
        result, = self.graph.run(cropped, [self.output])
        if result.shape != (1, len(self.labels)):
            raise ValueError("Classifier output does not match the configured class map.")
        probabilities = _probabilities(result[0], self.kind)
        ranked = np.argsort(probabilities)[::-1]
        raw = self.labels[ranked[0]]
        score = float(probabilities[ranked[0]])
        category = CATEGORY_MAP.get(raw.strip().lower())
        if category is None:
            reason = "The strongest model label is outside the supported garment classes."
        elif score < self.graph.threshold or score - probabilities[ranked[1]] < self.margin:
            reason = "Model scores were too low or ambiguous for a category suggestion."
        else:
            reason = ""
        return CategoryPrediction(None if reason else category, raw, score, "model_probability",
                                  self.version, reason, box)


class OnnxLandmarks:
    def __init__(self, graph, cfg):
        self.graph = graph
        self.version = graph.version
        self.output = cfg["output"]
        self.labels = cfg["labels_by_subtype"]
        views = cfg.get("views", ["Front"])
        if not isinstance(views, list) or not views or any(view not in ("Front", "Back") for view in views):
            raise ValueError("Landmark views must identify the validated Front or Back layouts.")
        self.views = frozenset(views)
        if not isinstance(self.labels, dict) or not self.labels:
            raise ValueError("Supply at least one named landmark map.")
        for labels in self.labels.values():
            if (not isinstance(labels, list) or not labels
                    or any(label is not None and (not isinstance(label, str) or not label.isidentifier()) for label in labels)
                    or len(set(filter(None, labels))) != len(list(filter(None, labels)))):
                raise ValueError("Landmark maps require unique canonical names or null placeholders.")

    def predict_points(self, image, mask, category, subtype):
        labels = self.labels.get(subtype) if subtype else None
        if labels is None:
            labels = self.labels.get(category)
        if not labels:
            return {}, None
        cropped, box = _crop(image, mask)
        x, y, w, h = box
        result, = self.graph.run(cropped, [self.output])
        if result.shape != (1, len(labels), 3):
            raise ValueError("Expected [1,K,3] normalized x/y/score landmark output.")
        points = {}
        for name, (u, v, score) in zip(labels, result[0]):
            if name and (0 <= u <= 1 and 0 <= v <= 1 and self.graph.threshold <= score <= 1):
                points[name] = NamedLandmark((x + float(u) * (w - 1), y + float(v) * (h - 1)), float(score))
        return points, box


ADAPTERS = {"instances": OnnxInstances, "classifier": OnnxClassifier, "landmarks": OnnxLandmarks}


@lru_cache(maxsize=4)
def load_model_bundle(manifest: str, refresh_key: tuple | None = None) -> ModelBundle:
    """Check local artifacts independently, allowing available providers to keep working."""
    if not manifest:
        return ModelBundle()
    try:
        path = Path(manifest).expanduser().resolve()
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        if (not isinstance(payload, dict) or payload.get("schema_version") != 1
                or not any(role in payload for role in ADAPTERS)
                or set(payload) - {"schema_version", *ADAPTERS}):
            raise ValueError("Expected a version 1 garment model manifest.")
    except FileNotFoundError:
        return ModelBundle(status="MISSING", details=("Local garment model manifest is missing.",))
    except (ValueError, OSError):
        return ModelBundle(status="INCOMPATIBLE", details=("The garment model manifest could not be read.",))
    ready, details = {}, []
    for role, adapter in ADAPTERS.items():
        if role not in payload:
            continue
        try:
            cfg = payload[role]
            artifact = Path(cfg["path"]).expanduser()
            artifact = artifact if artifact.is_absolute() else path.parent / artifact
            if artifact.suffix.lower() != ".onnx":
                raise ValueError("Expected a local ONNX artifact.")
            with artifact.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != cfg["sha256"].lower():
                raise ValueError("Artifact SHA-256 mismatch.")
            ready[role] = adapter(LocalOnnx(cfg, artifact, digest), cfg)
        except FileNotFoundError:
            details.append(f"{role}: local model file missing.")
        except ModuleNotFoundError as error:
            if error.name != "onnxruntime":
                raise
            details.append(f"{role}: optional ONNX Runtime is missing.")
        except Exception as error:
            details.append(f"{role}: incompatible model or configuration ({type(error).__name__}).")
    status = "READY" if len(ready) == len(ADAPTERS) else ("PARTIAL" if ready else "UNAVAILABLE")
    if ready:
        details.extend(f"{role}: not configured." for role in ADAPTERS if role not in payload)
    revision = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return ModelBundle(**ready, status=status, details=tuple(details), revision=revision)


def configured_models():
    """Reload a changed local manifest on the next analysis."""
    manifest = os.environ.get("GARMENT_MODEL_MANIFEST", "").strip()
    if not manifest:
        return ModelBundle()
    try:
        path = Path(manifest).expanduser().resolve()
        info = path.stat()
        stamp = [info.st_mtime_ns, info.st_size]
        cfg = json.loads(path.read_text(encoding="utf-8-sig"))
        for role in ADAPTERS:
            if role in cfg:
                artifact = path.parent / Path(cfg[role]["path"]).expanduser()
                try:
                    item = artifact.stat()
                    stamp.extend((item.st_mtime_ns, item.st_size))
                except OSError:
                    stamp.append(None)
    except (OSError, ValueError, KeyError, TypeError):
        stamp = []
    return load_model_bundle(manifest, tuple(stamp))
