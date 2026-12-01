"""
Data augmentation for TRAINING images only (never validation, test or uploaded images).

Every training image gets a new random variation in every epoch:

  * 90-degree rotations and flips
  * one of: random zoom / crop (at least 45 % of the photo stays visible), zoom out (the leaf looks
    farther away; the border is filled with a mirrored copy of the photo), or neither
  * moderate brightness, contrast and saturation changes, occasional slight blur
  * sometimes a low resolution, like small pictures from the internet or messaging apps

Hue is not changed, because lesion colour helps to tell Early Blight from Late Blight.
"""

from __future__ import annotations

import cv2
import numpy as np

MIN_CROP_AREA = 0.45
MIN_ZOOM_OUT = 0.45  # smallest size of the photo inside the frame
LOW_RESOLUTION = (160, 320)  # longest side in pixels


def random_crop(rgb: np.ndarray, rng: np.random.Generator, min_area: float = MIN_CROP_AREA) -> np.ndarray:
    h, w = rgb.shape[:2]
    area = rng.uniform(min_area, 1.0)
    side = float(np.sqrt(area))  # keeps the aspect ratio of the photo
    ch, cw = max(1, int(round(h * side))), max(1, int(round(w * side)))
    y = int(rng.integers(0, h - ch + 1))
    x = int(rng.integers(0, w - cw + 1))
    return rgb[y : y + ch, x : x + cw]


def zoom_out(rgb: np.ndarray, scale: float, x: float = 0.5, y: float = 0.5) -> np.ndarray:
    """Shrinks the photo inside a frame of the same size. x and y (0-1) set its position."""
    h, w = rgb.shape[:2]
    sh, sw = max(2, round(h * scale)), max(2, round(w * scale))
    small = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA)
    top, left = round((h - sh) * y), round((w - sw) * x)
    return cv2.copyMakeBorder(small, top, h - sh - top, left, w - sw - left, cv2.BORDER_REFLECT_101)


def reduce_resolution(rgb: np.ndarray, longest_side: int) -> np.ndarray:
    scale = longest_side / max(rgb.shape[:2])
    if scale >= 1:
        return rgb
    return cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def photometric(rgb: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    img = rgb.astype(np.float32) * rng.uniform(0.8, 1.2)  # brightness
    mean = img.mean()
    img = np.clip((img - mean) * rng.uniform(0.8, 1.2) + mean, 0, 255).astype(np.uint8)  # contrast
    hsv = cv2.cvtColor(img, cv2.COLOR_RGB2HSV).astype(np.float32)
    hsv[..., 1] = np.clip(hsv[..., 1] * rng.uniform(0.85, 1.15), 0, 255)  # saturation
    img = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)
    if rng.random() < 0.15:
        img = cv2.GaussianBlur(img, (3, 3), 0)
    return img


def augment(rgb: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    img = np.rot90(rgb, int(rng.integers(4)))
    if rng.random() < 0.5:
        img = np.fliplr(img)
    img = np.ascontiguousarray(img)
    view = rng.random()
    if view < 0.55:
        img = random_crop(img, rng)
    elif view < 0.80:
        img = zoom_out(img, rng.uniform(MIN_ZOOM_OUT, 0.9), rng.random(), rng.random())
    img = photometric(np.ascontiguousarray(img), rng)
    if rng.random() < 0.25:
        img = reduce_resolution(img, int(rng.integers(LOW_RESOLUTION[0], LOW_RESOLUTION[1] + 1)))
    return img
