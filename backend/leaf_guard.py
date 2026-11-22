"""
Leaf guard: rejects images that are not potato leaves with blight (people, phones, tables, walls, ...).

The Logistic Regression only knows two classes, so on its own it would label ANY photo as Early or
Late Blight. Before classifying, the API checks that the image looks like the training data:

  1. CNN distance  – the image's EfficientNet-B0 embedding (already computed for the classifier) is
                     L2-normalised and its Mahalanobis distance to the distribution of the dataset
                     embeddings (originals + augmented field-style copies) is measured. Images far
                     from every potato blight leaf the model has seen are rejected.
  2. Plant colour  – some of the image must be leaf-coloured (green / yellow / brown tissue).

The distance threshold is calibrated on held-out dataset images, so real blight photos are almost
never rejected. Build (or rebuild) the reference without retraining the classifier:

    python leaf_guard.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

BASE_DIR = Path(__file__).resolve().parent
GUARD_PATH = BASE_DIR / "models" / "leaf_guard.npz"

CALIBRATION_QUANTILE = 0.995  # of held-out dataset distances
THRESHOLD_FACTOR = 1.2  # tolerance on top of that quantile for real phone / field photos
MIN_PLANT_SHARE_FLOOR = 0.15


# --------------------------------------------------------------------------- scoring
def plant_share(rgb: np.ndarray) -> float:
    """Share of pixels that look like leaf tissue: green, yellow or brown with some saturation."""
    small = cv2.resize(rgb, (128, 128), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    leafy = (h >= 5) & (h <= 90) & (s >= 40) & (v >= 30)  # brown (≈10) .. yellow (≈30) .. green (≈60)
    dark_lesion = (v < 70) & (s >= 30) & (h <= 35)
    return float((leafy | dark_lesion).mean())


def _normalise(x: np.ndarray) -> np.ndarray:
    x = x.astype(np.float64)
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def _distance(embeddings: np.ndarray, mean: np.ndarray, precision: np.ndarray) -> np.ndarray:
    z = _normalise(embeddings) - mean
    return np.sqrt(np.maximum(np.einsum("ij,jk,ik->i", z, precision, z), 0.0))


class LeafGuard:
    def __init__(self, path: Path = GUARD_PATH) -> None:
        self.path = path
        self._data: dict[str, np.ndarray] | None = None
        self._mtime: float | None = None

    def _load(self) -> dict[str, np.ndarray] | None:
        if not self.path.exists():
            return None
        mtime = self.path.stat().st_mtime
        if self._data is None or self._mtime != mtime:
            with np.load(self.path) as data:
                self._data = {key: data[key].astype(np.float64) for key in data.files}
            self._mtime = mtime
        return self._data

    @property
    def available(self) -> bool:
        return self._load() is not None

    def check(self, rgb: np.ndarray, cnn_embedding: np.ndarray) -> dict[str, Any]:
        """Returns {"is_leaf", "distance", "threshold", "plant_share", "reason"}."""
        data = self._load()
        share = plant_share(rgb)
        if data is None:  # guard not built yet -> do not block predictions
            return {"is_leaf": True, "distance": None, "threshold": None, "plant_share": share, "reason": None}
        distance = float(_distance(cnn_embedding.reshape(1, -1), data["mean"], data["precision"])[0])
        threshold = float(data["threshold"])
        reason = None
        if share < float(data["min_plant_share"]):
            reason = "no_leaf_colour"
        elif distance > threshold:
            reason = "unfamiliar_image"
        return {"is_leaf": reason is None, "distance": distance, "threshold": threshold, "plant_share": share, "reason": reason}


# --------------------------------------------------------------------------- building
def build(fit_rows: np.ndarray, holdout_rows: np.ndarray, all_rows: np.ndarray, shares: np.ndarray) -> dict[str, np.ndarray]:
    """CNN embeddings: fit_rows calibrate the reference, holdout_rows (never in fit_rows) set the
    threshold, all_rows form the final reference. shares: plant_share() of the dataset images."""
    from sklearn.covariance import LedoitWolf

    def fit(rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        rows = _normalise(rows)
        mean = rows.mean(axis=0)
        return mean, LedoitWolf().fit(rows - mean).precision_

    mean, precision = fit(fit_rows)
    held = _distance(holdout_rows, mean, precision)
    threshold = float(np.quantile(held, CALIBRATION_QUANTILE) * THRESHOLD_FACTOR)
    min_share = float(min(MIN_PLANT_SHARE_FLOOR, np.quantile(shares, 0.005) * 0.8))

    # Final reference fitted on every image; it is slightly tighter than the calibration fit, so the
    # threshold chosen above stays on the lenient side.
    mean, precision = fit(all_rows)
    return {
        "mean": mean.astype(np.float32),
        "precision": precision.astype(np.float32),
        "threshold": np.float32(threshold),
        "min_plant_share": np.float32(min_share),
        "holdout_distance_quantiles": np.quantile(held, [0.5, 0.99, 0.995, 1.0]).astype(np.float32),
    }


def save(data: dict[str, np.ndarray], path: Path = GUARD_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".leaf_guard.tmp.npz")
    np.savez_compressed(tmp, **data)
    os.replace(tmp, path)


def main() -> None:
    """Builds models/leaf_guard.npz from backend/dataset/ without retraining the classifier."""
    from joblib import Parallel, delayed

    import cnn_features
    from augmentation import augment
    from feature_extraction import FEATURE_CONFIG
    from train_model import DEFAULT_DATASET, load_dataset, load_limited

    frame, _ = load_dataset(DEFAULT_DATASET)
    paths = frame["path"].tolist()
    print(f"Loading {len(paths)} images ...", flush=True)
    images = Parallel(n_jobs=-1, prefer="threads")(delayed(load_limited)(p) for p in paths)
    n = len(images)
    holdout = np.zeros(n, dtype=bool)
    holdout[np.random.default_rng(42).choice(n, size=n // 5, replace=False)] = True

    print("Embedding dataset images ...", flush=True)
    embeddings = cnn_features.embed(images, FEATURE_CONFIG["cnn"])
    print("Embedding augmented field-style copies ...", flush=True)
    augmented_images = Parallel(n_jobs=-1, prefer="threads")(
        delayed(augment)(images[i], images[(i * 7919 + 13) % n], np.random.default_rng(5_000_000 + i)) for i in range(n)
    )
    augmented = cnn_features.embed(augmented_images, FEATURE_CONFIG["cnn"])
    shares = np.array([plant_share(img) for img in images])

    data = build(
        np.vstack([embeddings[~holdout], augmented[~holdout]]),
        np.vstack([embeddings[holdout], augmented[holdout]]),
        np.vstack([embeddings, augmented]),
        shares,
    )
    save(data)
    q = data["holdout_distance_quantiles"]
    print(f"Held-out distance  median {q[0]:.1f} | 99% {q[1]:.1f} | 99.5% {q[2]:.1f} | max {q[3]:.1f}")
    print(f"Distance threshold {float(data['threshold']):.1f} | min plant share {float(data['min_plant_share']):.3f}")
    print(f"Saved {GUARD_PATH}")


if __name__ == "__main__":
    sys.exit(main())
