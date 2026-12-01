"""
Image preprocessing shared by training, validation, testing and live prediction.

Every image goes through exactly these steps: decode -> fix phone (EXIF) rotation -> RGB -> resize to
300 x 300 -> float32 pixel values from 0 to 255. Do NOT divide by 255: the Keras EfficientNetB3 network
contains its own rescaling and ImageNet normalisation layers, and they are part of the saved model.

Predictions use two views of every image: the full image and its centre (70 % of the width and height).
The class probabilities of both views are averaged. Training uses one (augmented) view per image.

This module needs only Pillow and NumPy, so the API can use it without TensorFlow.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageOps

IMAGE_SIZE = 300
VIEW_SHARES = (1.0, 0.7)  # the first view must be the full image (the leaf guard uses it)


def load_rgb_from_bytes(data: bytes) -> np.ndarray:
    """Decodes image bytes into an RGB uint8 array. Raises ValueError for unreadable data."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            return np.asarray(img.convert("RGB"), dtype=np.uint8)
    except Exception as exc:  # Pillow raises many different exception types
        raise ValueError("The file could not be decoded as an image.") from exc


def load_rgb_from_path(path: str) -> np.ndarray:
    with open(path, "rb") as handle:
        return load_rgb_from_bytes(handle.read())


def preprocess(rgb: np.ndarray) -> np.ndarray:
    """RGB uint8 image of any size -> (300, 300, 3) float32 array with values 0-255."""
    image = Image.fromarray(np.ascontiguousarray(rgb, dtype=np.uint8))
    return np.asarray(image.resize((IMAGE_SIZE, IMAGE_SIZE), Image.Resampling.BILINEAR), dtype=np.float32)


def centre_crop(rgb: np.ndarray, share: float) -> np.ndarray:
    """Keeps the centre of the image; share = 0.7 keeps 70 % of the width and of the height."""
    h, w = rgb.shape[:2]
    ch, cw = max(1, int(h * share)), max(1, int(w * share))
    top, left = (h - ch) // 2, (w - cw) // 2
    return rgb[top : top + ch, left : left + cw]


def preprocess_views(rgb: np.ndarray) -> np.ndarray:
    """RGB image -> (views, 300, 300, 3). Average the predicted probabilities over the views."""
    return np.stack([preprocess(centre_crop(rgb, share)) for share in VIEW_SHARES])
