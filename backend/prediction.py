"""
Loads the trained EfficientNetB3 model once and runs real-time predictions with it.

MODEL_RUNTIME selects the file that is used (same trained weights, checked by export_model.py):
    onnx   (default)  models/efficientnetb3.onnx with ONNX Runtime - light enough for Render's free plan
    keras             models/efficientnetb3.keras with TensorFlow - needs requirements.txt

Every image is predicted from two views (see preprocessing.py) and the probabilities are averaged.

When export_model.py puts a new model into use, it is loaded on the next request.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from leaf_guard import LeafGuard
from preprocessing import IMAGE_SIZE, VIEW_SHARES, load_rgb_from_bytes, preprocess_views

MODELS_DIR = Path(__file__).resolve().parent / "models"
EVALUATION_PATH = MODELS_DIR / "evaluation.json"
INFO_PATH = MODELS_DIR / "model_info.json"
HISTORY_PATH = MODELS_DIR / "training_history.json"
BASELINE_PATH = MODELS_DIR / "baseline.json"
CLASS_NAMES_PATH = MODELS_DIR / "class_names.json"
GUARD_PATH = MODELS_DIR / "leaf_guard.npz"
MODEL_PATHS = {"onnx": MODELS_DIR / "efficientnetb3.onnx", "keras": MODELS_DIR / "efficientnetb3.keras"}

ALGORITHM = "EfficientNetB3"
EXPECTED_CLASSES = ["Early Blight", "Late Blight"]
TRAIN_HINT = "Run dataset_preparation.py, train_model.py, evaluate_model.py and export_model.py in the backend folder."

# (views, 300, 300, 3) batch -> (class probabilities, pooled CNN features), one row per view
Runner = Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]]


class ModelNotAvailableError(RuntimeError):
    """Raised when no trained model exists yet or it cannot be loaded."""


class NotPotatoLeafError(ValueError):
    """Raised when the image does not look like a potato leaf with Early or Late Blight."""

    def __init__(self, message: str, check: dict[str, Any]) -> None:
        super().__init__(message)
        self.check = check


def _onnx_runner(path: Path) -> Runner:
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.log_severity_level = 3
    options.enable_cpu_mem_arena = False  # lower memory use
    threads = int(os.getenv("ORT_THREADS", "0"))  # 0 = automatic; Render uses 1
    options.intra_op_num_threads = threads
    session = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name

    def run(batch: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        probabilities, embedding = session.run(None, {input_name: batch})
        return probabilities, embedding

    return run


def _keras_runner(path: Path) -> Runner:
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
    import keras

    from model_architecture import embedding_model

    model = embedding_model(keras.models.load_model(path))

    def run(batch: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        probabilities, embedding = model(batch, training=False)
        return np.asarray(probabilities), np.asarray(embedding)

    return run


class LoadedModel:
    def __init__(self, runtime: str) -> None:
        if runtime not in MODEL_PATHS:
            raise ValueError("MODEL_RUNTIME must be 'onnx' or 'keras'")
        self.info = read_json(INFO_PATH)
        if self.info.get("algorithm") != ALGORITHM:
            raise ValueError(f"model_info.json describes '{self.info.get('algorithm')}', not {ALGORITHM}")
        self.version = str(self.info["model_version"])
        if int(self.info["image_size"]) != IMAGE_SIZE:
            raise ValueError("the model was trained with a different image size")
        if self.info.get("prediction_views") != list(VIEW_SHARES):
            raise ValueError("the model was evaluated with different image views; run evaluate_model.py and export_model.py")
        self.classes = json.loads(CLASS_NAMES_PATH.read_text(encoding="utf-8"))
        if sorted(self.classes) != sorted(EXPECTED_CLASSES):
            raise ValueError(f"class_names.json {self.classes} does not match {EXPECTED_CLASSES}")
        self.guard = LeafGuard(GUARD_PATH)
        if self.guard.model_version != self.version:
            raise ValueError("leaf_guard.npz belongs to a different model; run export_model.py")
        path = MODEL_PATHS[runtime]
        self.run: Runner = _onnx_runner(path) if runtime == "onnx" else _keras_runner(path)
        # Warm-up: reports a broken model now and makes the first real prediction faster.
        probabilities, _ = self.run(np.zeros((len(VIEW_SHARES), IMAGE_SIZE, IMAGE_SIZE, 3), dtype=np.float32))
        if probabilities.shape != (len(VIEW_SHARES), len(self.classes)):
            raise ValueError("the model does not have two outputs")


class Predictor:
    def __init__(self) -> None:
        self.runtime = os.getenv("MODEL_RUNTIME", "onnx").strip().lower()
        self._lock = threading.Lock()
        self._model: LoadedModel | None = None
        self._mtime: int | None = None
        self.load_error: str | None = None

    def _load(self) -> LoadedModel:
        required = [INFO_PATH, CLASS_NAMES_PATH, GUARD_PATH, MODEL_PATHS.get(self.runtime, MODEL_PATHS["onnx"])]
        missing = [path.name for path in required if not path.exists()]
        if missing:
            self.load_error = f"No trained EfficientNetB3 model found (missing: {', '.join(missing)}). {TRAIN_HINT}"
            raise ModelNotAvailableError(self.load_error)
        with self._lock:
            mtime = INFO_PATH.stat().st_mtime_ns
            if self._model is None or self._mtime != mtime:
                try:
                    self._model = LoadedModel(self.runtime)
                except Exception as exc:
                    self._model, self._mtime = None, None
                    self.load_error = f"The trained model could not be loaded: {exc}"
                    raise ModelNotAvailableError(self.load_error) from exc
                self._mtime, self.load_error = mtime, None
            return self._model

    def is_available(self) -> bool:
        try:
            self._load()
            return True
        except ModelNotAvailableError:
            return False

    @property
    def model_version(self) -> str | None:
        try:
            return self._load().version
        except ModelNotAvailableError:
            return None

    def predict(self, image_bytes: bytes) -> dict[str, Any]:
        model = self._load()
        started = time.perf_counter()
        rgb = load_rgb_from_bytes(image_bytes)
        view_probabilities, embeddings = model.run(preprocess_views(rgb))
        probabilities = view_probabilities.mean(axis=0)
        check = model.guard.check(rgb, embeddings[0])  # full image
        if not check["is_leaf"]:
            raise NotPotatoLeafError(
                "No potato leaf with Early or Late Blight was detected in this image. "
                "Take a clear, close-up photo of a single potato leaf and try again.",
                check,
            )
        by_class = {name: float(value) for name, value in zip(model.classes, probabilities)}
        if not all(np.isfinite(value) for value in by_class.values()):
            raise RuntimeError("The model returned an invalid probability.")
        predicted = max(by_class, key=by_class.__getitem__)
        return {
            "predicted_class": predicted,
            "confidence": by_class[predicted],  # 0-1, as stored in the database
            "confidence_percentage": round(by_class[predicted] * 100, 2),
            "probabilities": {name: by_class[name] for name in EXPECTED_CLASSES},
            "model": ALGORITHM,
            "model_version": model.version,
            "inference_ms": round((time.perf_counter() - started) * 1000, 1),
        }


def read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ModelNotAvailableError(f"{path.name} was not found. {TRAIN_HINT}")
    return json.loads(path.read_text(encoding="utf-8"))
