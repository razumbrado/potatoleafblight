"""
Dataset preparation: finds the images, groups photos of the same leaf and creates the
70 % training / 15 % validation / 15 % testing split.

    python dataset_preparation.py            # writes models/dataset_split.json

No image is moved, copied or changed. The split is a list of file names, so training and evaluation
always use exactly the same images.

Leakage protection
------------------
The dataset contains several photos of many leaves (other angle, distance or light). Such photos must
not be in different splits, so they are put in one group and every group goes to one split only:

  1. Candidates: the 40 most similar images of every image, by ImageNet EfficientNetB3 features.
     These features only shortlist pairs; they do not decide that two photos match.
  2. Check: SIFT keypoints of each pair are matched and verified geometrically (RANSAC). A pair with at
     least 8 keypoints that agree on one position / scale / rotation is treated as the same leaf.
  3. Flipped / rotated copies are found with a perceptual hash that ignores flips and 90-degree turns.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from PIL import Image

from preprocessing import load_rgb_from_bytes, load_rgb_from_path, preprocess

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATASET = BASE_DIR / "dataset"
SPLIT_PATH = BASE_DIR / "models" / "dataset_split.json"

CLASSES = ["Early Blight", "Late Blight"]  # index 0 and 1 of the softmax output
FOLDER_ALIASES = {"earlyblight": "Early Blight", "lateblight": "Late Blight"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
SPLITS = ["train", "validation", "test"]

RANDOM_STATE = 42
SPLIT_RATIOS = {"train": 0.70, "validation": 0.15, "test": 0.15}
MIN_IMAGES_PER_CLASS = 20
NEIGHBOURS = 40
MIN_INLIERS = 8
HASH_DISTANCE = 4


def log(message: str) -> None:
    print(message, flush=True)


# ------------------------------------------------------------------------------- loading
def find_class_folders(dataset: Path) -> dict[str, Path]:
    if not dataset.is_dir():
        raise SystemExit(f"Dataset folder not found: {dataset}")
    found: dict[str, Path] = {}
    for child in sorted(p for p in dataset.iterdir() if p.is_dir()):
        label = FOLDER_ALIASES.get("".join(ch for ch in child.name.lower() if ch.isalnum()))
        if label is None:
            log(f"  ! Ignoring folder '{child.name}' (not a class folder)")
        elif label in found:
            raise SystemExit(f"Two folders map to '{label}': {found[label].name} and {child.name}. Keep only one.")
        else:
            found[label] = child
    missing = [label for label in CLASSES if label not in found]
    if missing:
        raise SystemExit(f"Missing class folder(s) in {dataset}: {', '.join(missing)}")
    return found


def inspect_image(path: Path) -> tuple[str | None, str | None]:
    """Returns (SHA-256, None) for a usable image or (None, reason)."""
    data = path.read_bytes()
    try:
        rgb = load_rgb_from_bytes(data)
    except ValueError:
        return None, "unreadable"
    if min(rgb.shape[:2]) < 32:
        return None, f"too small ({rgb.shape[1]}x{rgb.shape[0]})"
    return hashlib.sha256(data).hexdigest(), None


def load_dataset(dataset: Path) -> tuple[pd.DataFrame, list[dict[str, str]]]:
    """Returns the usable images (path relative to the dataset folder, label, sha256) and the rejected files."""
    folders = find_class_folders(dataset)
    candidates: list[tuple[Path, str]] = []
    rejected: list[dict[str, str]] = []
    for label in CLASSES:
        for path in sorted(folders[label].rglob("*")):
            if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
                candidates.append((path, label))
            elif path.is_file() and path.name.lower() != "readme.md":
                rejected.append({"file": path.relative_to(dataset).as_posix(), "reason": "not an image extension"})
    results = Parallel(n_jobs=-1, prefer="threads")(delayed(inspect_image)(path) for path, _ in candidates)
    rows = []
    for (path, label), (digest, problem) in zip(candidates, results):
        name = path.relative_to(dataset).as_posix()
        if problem:
            rejected.append({"file": name, "reason": problem})
        else:
            rows.append({"path": name, "label": label, "sha256": digest})
    if not rows:
        raise SystemExit("No usable images were found.")
    frame = pd.DataFrame(rows)
    counts = frame["label"].value_counts()
    if any(counts.get(label, 0) < MIN_IMAGES_PER_CLASS for label in CLASSES):
        raise SystemExit(f"Each class needs at least {MIN_IMAGES_PER_CLASS} usable images. Found: {counts.to_dict()}")
    return frame, rejected


# ------------------------------------------------------------------------------- grouping
class UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, a: int, b: int) -> None:
        self.parent[self.find(a)] = self.find(b)


def flip_invariant_hash(path: Path) -> int:
    gray = np.asarray(Image.fromarray(load_rgb_from_path(str(path))).convert("L").resize((64, 64), Image.Resampling.LANCZOS))
    values = []
    for turns in range(4):
        for variant in (np.rot90(gray, turns), np.fliplr(np.rot90(gray, turns))):
            small = np.asarray(
                Image.fromarray(np.ascontiguousarray(variant)).resize((9, 8), Image.Resampling.LANCZOS), dtype=np.int16
            )
            values.append(int("".join("1" if bit else "0" for bit in (small[:, 1:] > small[:, :-1]).ravel()), 2))
    return min(values)


def hash_pairs(paths: list[Path]) -> list[tuple[int, int]]:
    hashes = np.array(Parallel(n_jobs=-1, prefer="threads")(delayed(flip_invariant_hash)(p) for p in paths), dtype=np.uint64)
    pairs = []
    for i in range(len(hashes) - 1):
        different = np.unpackbits((hashes[i + 1 :] ^ hashes[i]).view(np.uint8).reshape(-1, 8), axis=1).sum(axis=1)
        pairs.extend((i, int(j)) for j in np.flatnonzero(different <= HASH_DISTANCE) + i + 1)
    return pairs


def candidate_pairs(paths: list[Path]) -> list[tuple[int, int]]:
    import keras

    from model_architecture import build_backbone

    backbone = build_backbone()
    model = keras.Model(backbone.input, keras.layers.GlobalAveragePooling2D()(backbone.output))
    parts = []
    for start in range(0, len(paths), 32):
        batch = np.stack([preprocess(load_rgb_from_path(str(p))) for p in paths[start : start + 32]])
        parts.append(model.predict_on_batch(batch))
    features = np.vstack(parts)
    features /= np.linalg.norm(features, axis=1, keepdims=True)
    similarity = features @ features.T
    np.fill_diagonal(similarity, -1)
    k = min(NEIGHBOURS, len(paths) - 1)
    nearest = np.argpartition(-similarity, k - 1, axis=1)[:, :k]
    return sorted({(min(i, int(j)), max(i, int(j))) for i in range(len(paths)) for j in nearest[i]})


def sift_features(path: Path) -> tuple[np.ndarray, np.ndarray]:
    gray = cv2.cvtColor(load_rgb_from_path(str(path)), cv2.COLOR_RGB2GRAY)
    scale = 512 / max(gray.shape)
    gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    keypoints, descriptors = cv2.SIFT_create(600).detectAndCompute(gray, None)
    if descriptors is None:
        return np.zeros((0, 2), np.float32), np.zeros((0, 128), np.float32)
    root_sift = np.sqrt(descriptors / np.maximum(descriptors.sum(axis=1, keepdims=True), 1e-6))
    return np.array([kp.pt for kp in keypoints], dtype=np.float32), root_sift.astype(np.float32)


def count_inliers(a: tuple[np.ndarray, np.ndarray], b: tuple[np.ndarray, np.ndarray]) -> int:
    """Number of keypoints in two photos that agree on one geometric transformation."""
    (points_a, desc_a), (points_b, desc_b) = a, b
    if len(desc_a) < 10 or len(desc_b) < 10:
        return 0
    similarity = desc_a @ desc_b.T
    top2 = np.argpartition(-similarity, 1, axis=1)[:, :2]
    values = np.take_along_axis(similarity, top2, axis=1)
    best = np.where(values[:, 1] > values[:, 0], top2[:, 1], top2[:, 0])
    nearest = np.sqrt(np.maximum(2 - 2 * values.max(axis=1), 0))
    second = np.sqrt(np.maximum(2 - 2 * values.min(axis=1), 1e-9))
    keep = nearest < 0.8 * second  # ratio test: the best match must clearly beat the second best
    if keep.sum() < MIN_INLIERS:
        return 0
    matrix, mask = cv2.estimateAffinePartial2D(
        points_a[keep], points_b[best[keep]], method=cv2.RANSAC, ransacReprojThreshold=8
    )
    if matrix is None or not 0.25 < float(np.hypot(matrix[0, 0], matrix[1, 0])) < 4:
        return 0
    return len(np.unique(best[keep][mask.ravel() == 1]))


def group_related_images(paths: list[Path], digests: list[str]) -> tuple[np.ndarray, list[tuple[int, int]]]:
    """Returns a group number per image and the list of related pairs."""
    log("  Shortlisting similar images ...")
    candidates = candidate_pairs(paths)
    log(f"  Checking {len(candidates)} pairs with SIFT + RANSAC (a few minutes) ...")
    cv2.setNumThreads(1)
    features = Parallel(n_jobs=-1, prefer="threads")(delayed(sift_features)(p) for p in paths)
    inliers = Parallel(n_jobs=-1, prefer="threads", batch_size=64)(
        delayed(count_inliers)(features[a], features[b]) for a, b in candidates
    )
    related = {pair for pair, count in zip(candidates, inliers) if count >= MIN_INLIERS}
    related.update(hash_pairs(paths))
    first_seen: dict[str, int] = {}
    for index, digest in enumerate(digests):  # byte-identical files
        if digest in first_seen:
            related.add((first_seen[digest], index))
        else:
            first_seen[digest] = index

    union = UnionFind(len(paths))
    for a, b in related:
        union.join(a, b)
    roots = [union.find(i) for i in range(len(paths))]
    numbers = {root: number for number, root in enumerate(dict.fromkeys(roots))}
    return np.array([numbers[root] for root in roots]), sorted(related)


# ------------------------------------------------------------------------------- splitting
def make_split(labels: np.ndarray, groups: np.ndarray) -> np.ndarray:
    """Stratified 70 / 15 / 15 split in which no group is divided.

    Groups are visited in a fixed random order, groups with several photos first. Each one goes to the split
    that is proportionally the least full for its classes; single photos then fill each class to its target.
    """
    one_hot = np.stack([labels == label for label in CLASSES], axis=1).astype(int)
    targets = np.array([SPLIT_RATIOS[split] for split in SPLITS])[:, None] * one_hot.sum(axis=0)[None, :]
    filled = np.zeros_like(targets)
    members: dict[int, list[int]] = {}
    for index, group in enumerate(groups.tolist()):
        members.setdefault(group, []).append(index)
    order = np.random.default_rng(RANDOM_STATE).permutation(sorted(members)).tolist()
    order.sort(key=lambda group: len(members[group]) == 1)  # stable: keeps the random order within both parts

    result = np.empty(len(labels), dtype=object)
    for group in order:
        size = one_hot[members[group]].sum(axis=0)
        fullness = ((filled + size) / targets * size).sum(axis=1)
        choice = int(np.argmin(fullness))
        filled[choice] += size
        result[members[group]] = SPLITS[choice]
    return result.astype(str)

def load_split(path: Path = SPLIT_PATH, dataset: Path = DEFAULT_DATASET) -> tuple[pd.DataFrame, dict]:
    """Reads the saved split; stops if an image was added, removed or changed since it was created."""
    if not path.exists():
        raise SystemExit("models/dataset_split.json not found. Run `python dataset_preparation.py` first.")
    data = json.loads(path.read_text(encoding="utf-8"))
    frame = pd.DataFrame(data["images"])
    current, _ = load_dataset(dataset)
    columns = ["path", "label", "sha256"]
    if set(map(tuple, current[columns].to_numpy())) != set(map(tuple, frame[columns].to_numpy())):
        raise SystemExit(
            "The dataset changed after the split was created. Run `python dataset_preparation.py` again, then retrain."
        )
    if frame.groupby("group")["split"].nunique().max() != 1:
        raise SystemExit("Data leakage: a group of related images is in more than one split.")
    frame["file"] = [str(dataset / name) for name in frame["path"]]
    frame["target"] = [CLASSES.index(label) for label in frame["label"]]
    return frame, data["summary"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the leakage-safe 70 / 15 / 15 split.")
    parser.parse_args()
    dataset = DEFAULT_DATASET

    log(f"[1/3] Checking images in {dataset}")
    frame, rejected = load_dataset(dataset)
    for item in rejected:
        log(f"  ! Skipped {item['file']}: {item['reason']}")
    log(f"  {len(frame)} usable images: {frame['label'].value_counts().to_dict()}")

    log("[2/3] Grouping photos of the same leaf")
    groups, related = group_related_images([dataset / p for p in frame["path"]], frame["sha256"].tolist())
    frame["group"] = groups
    sizes = Counter(groups.tolist())
    multiple = [size for size in sizes.values() if size > 1]
    labels = frame["label"].to_numpy()
    conflicts = [[frame["path"][a], frame["path"][b]] for a, b in related if labels[a] != labels[b]]
    log(f"  {len(sizes)} groups; {sum(multiple)} images share a group with another image (largest group: {max(sizes.values())})")
    for a, b in conflicts:
        log(f"  ! Related images with different labels, please check: {a} / {b}")

    log("[3/3] Creating the 70 / 15 / 15 split")
    frame["split"] = make_split(labels, groups)
    if frame.groupby("group")["split"].nunique().max() != 1:
        raise RuntimeError("A group was divided between splits.")
    counts = {
        split: {label: int(((frame["split"] == split) & (frame["label"] == label)).sum()) for label in CLASSES}
        for split in SPLITS
    }
    for split in SPLITS:
        total = sum(counts[split].values())
        log(f"  {split:<10} {total:>5} ({total / len(frame):.1%})  {counts[split]}")

    summary = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "random_state": RANDOM_STATE,
        "strategy": (
            "Stratified 70 / 15 / 15 split by class, group-aware: "
            "photos of the same leaf stay together"
        ),
        "total_images": int(len(frame)),
        "counts": counts,
        "rejected_files": rejected,
        "groups": len(sizes),
        "duplicate_groups": len(multiple),
        "images_in_duplicate_groups": int(sum(multiple)),
        "largest_group": int(max(sizes.values())),
        "label_conflicts": conflicts,
    }
    SPLIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SPLIT_PATH.with_name(".dataset_split.json.tmp")
    tmp.write_text(json.dumps({"summary": summary, "images": frame.to_dict(orient="records")}, indent=1), encoding="utf-8")
    os.replace(tmp, SPLIT_PATH)
    log(f"Saved {SPLIT_PATH}")


if __name__ == "__main__":
    main()
