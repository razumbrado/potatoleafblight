"""
Leaf guard: rejects images that are not potato leaves with blight (people, phones, tables, walls, ...).

EfficientNetB3 is trained on two classes only, so on its own it would label ANY photo as Early or Late
Blight. The guard does not choose the disease; it only checks whether the image resembles the dataset:

  1. CNN distance  - the 1,536 pooled EfficientNetB3 features of the full image are L2-normalised and their Mahalanobis
                     distance to the training images is measured. Images that are too far are rejected.
  2. Plant colour  - some of the image must be leaf-coloured (green / yellow / brown tissue).

The reference uses training images only and the threshold validation images only, so the share of
test images that is rejected is an honest check. export_model.py builds the guard for every new model.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

CALIBRATION_QUANTILE = 0.995  # of the validation distances
# Tolerance on top of that quantile for photos from other cameras and places. 1.2 rejected a real Late Blight
# photo with the first model. With 1.5 the limit of the current model is about 130; the closest of the non-leaf
# images checked had 159. Check this again after every new training.
THRESHOLD_FACTOR = 1.5
MIN_PLANT_SHARE_FLOOR = 0.15


# --------------------------------------------------------------------------- scoring
def plant_share(rgb: np.ndarray) -> float:
    """Share of pixels that look like leaf tissue: green, yellow or brown with some saturation."""
    small = cv2.resize(rgb, (128, 128), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    leafy = (h >= 5) & (h <= 90) & (s >= 40) & (v >= 30)  # brown (about 10) .. yellow (30) .. green (60)
    dark_lesion = (v < 70) & (s >= 30) & (h <= 35)
    return float((leafy | dark_lesion).mean())


def _normalise(x: np.ndarray) -> np.ndarray:
    x = x.astype(np.float64)
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def distance(embeddings: np.ndarray, mean: np.ndarray, precision: np.ndarray) -> np.ndarray:
    z = _normalise(embeddings) - mean
    return np.sqrt(np.maximum(((z @ precision) * z).sum(axis=1), 0.0))


class LeafGuard:
    def __init__(self, path: Path) -> None:
        with np.load(path) as data:
            self.model_version = str(data["model_version"])
            self.mean = data["mean"].astype(np.float64)
            self.precision = data["precision"].astype(np.float64)
            self.threshold = float(data["threshold"])
            self.min_plant_share = float(data["min_plant_share"])

    def check(self, rgb: np.ndarray, embedding: np.ndarray) -> dict[str, Any]:
        """Returns {"is_leaf", "distance", "threshold", "plant_share", "reason"}."""
        share = plant_share(rgb)
        value = float(distance(embedding.reshape(1, -1), self.mean, self.precision)[0])
        reason = None
        if share < self.min_plant_share:
            reason = "no_leaf_colour"
        elif not value <= self.threshold:  # also rejects NaN
            reason = "unfamiliar_image"
        return {
            "is_leaf": reason is None,
            "distance": value,
            "threshold": self.threshold,
            "plant_share": share,
            "reason": reason,
        }


# --------------------------------------------------------------------------- building
def build(
    train_embeddings: np.ndarray, validation_embeddings: np.ndarray, train_shares: np.ndarray, model_version: str
) -> dict[str, np.ndarray]:
    from sklearn.covariance import LedoitWolf

    rows = _normalise(train_embeddings)
    mean = rows.mean(axis=0)
    precision = LedoitWolf().fit(rows - mean).precision_
    held_out = distance(validation_embeddings, mean, precision)
    return {
        "model_version": np.array(model_version),
        "mean": mean.astype(np.float32),
        "precision": precision.astype(np.float32),
        "threshold": np.float32(np.quantile(held_out, CALIBRATION_QUANTILE) * THRESHOLD_FACTOR),
        "min_plant_share": np.float32(min(MIN_PLANT_SHARE_FLOOR, np.quantile(train_shares, 0.005) * 0.8)),
    }
