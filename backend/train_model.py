"""
Trains EfficientNetB3 with transfer learning (supervised learning on the labelled leaf images).

    python dataset_preparation.py   # once, or whenever the dataset changes
    python train_model.py
    python evaluate_model.py
    python export_model.py

Stage 1 (at most 30 epochs): the ImageNet layers are frozen, only the new classification head learns.
Stage 2 (at most 15 epochs): the upper EfficientNetB3 blocks are also trained, with a smaller learning rate.

Training images are drawn so that both classes are equally common and, within a class, every leaf group is
equally likely. A leaf with many photos therefore does not count more than a leaf with one photo.

Both stages use Adam, sparse categorical crossentropy, EarlyStopping, ModelCheckpoint and ReduceLROnPlateau.
The epoch with the lowest validation loss of both stages is saved. The test split is never used here.

Outputs (in models/candidate/; export_model.py moves them to models/ after its checks pass):
    efficientnetb3.keras, class_names.json, training_history.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import keras
import numpy as np
import pandas as pd
from joblib import Parallel, delayed

from augmentation import augment
from dataset_preparation import CLASSES, RANDOM_STATE, load_split, log
from model_architecture import DROPOUT_RATE, FINE_TUNE_FROM, build_model, unfreeze_upper_layers
from preprocessing import IMAGE_SIZE, load_rgb_from_path, preprocess

MODELS_DIR = Path(__file__).resolve().parent / "models"
CANDIDATE_DIR = MODELS_DIR / "candidate"
MODEL_NAME = "efficientnetb3.keras"

BATCH_SIZE = 16
INITIAL_EPOCHS = 30
FINE_TUNE_EPOCHS = 15
INITIAL_LEARNING_RATE = 1e-3
FINE_TUNE_LEARNING_RATE = 5e-5
REDUCE_LR_FACTOR = 0.5


class LeafSequence(keras.utils.PyDataset):
    """Loads batches of images. Only the training split is created with training=True (shuffle + augmentation)."""

    def __init__(self, frame: pd.DataFrame, training: bool = False) -> None:
        super().__init__()
        self.files = frame["file"].to_numpy()
        self.targets = frame["target"].to_numpy(dtype=np.int32)
        self.weights = 1 / frame.groupby("group")["group"].transform("size").to_numpy()
        self.training = training
        self.epoch = 0
        self.order = np.arange(len(self.files))
        self._shuffle()

    def _shuffle(self) -> None:
        if not self.training:
            return
        rng = np.random.default_rng([RANDOM_STATE, self.epoch])
        parts = []
        for target in np.unique(self.targets):
            index = np.flatnonzero(self.targets == target)
            chance = self.weights[index] / self.weights[index].sum()  # every leaf group is equally likely
            parts.append(rng.choice(index, size=len(self.files) // len(CLASSES), p=chance))
        self.order = rng.permutation(np.concatenate(parts))

    def __len__(self) -> int:
        return math.ceil(len(self.order) / BATCH_SIZE)

    def _load(self, position: int) -> np.ndarray:
        rgb = load_rgb_from_path(self.files[self.order[position]])
        if self.training:  # seeded by position, so an image drawn twice in one epoch gets different changes
            rgb = augment(rgb, np.random.default_rng([RANDOM_STATE, self.epoch, position]))
        return preprocess(rgb)

    def __getitem__(self, batch: int) -> tuple[np.ndarray, np.ndarray]:
        positions = range(batch * BATCH_SIZE, min((batch + 1) * BATCH_SIZE, len(self.order)))
        images = Parallel(n_jobs=4, prefer="threads")(delayed(self._load)(p) for p in positions)
        return np.stack(images), self.targets[self.order[list(positions)]]

    def on_epoch_end(self) -> None:
        self.epoch += 1
        self._shuffle()


def compile_model(model: keras.Model, learning_rate: float) -> None:
    model.compile(
        optimizer=keras.optimizers.Adam(learning_rate=learning_rate),
        loss="sparse_categorical_crossentropy",
        metrics=["accuracy"],
    )


def callbacks(checkpoint: Path, stop_patience: int, min_learning_rate: float) -> list[keras.callbacks.Callback]:
    return [
        keras.callbacks.ModelCheckpoint(str(checkpoint), monitor="val_loss", mode="min", save_best_only=True, verbose=1),
        keras.callbacks.EarlyStopping(
            monitor="val_loss", mode="min", patience=stop_patience, restore_best_weights=True, verbose=1
        ),
        keras.callbacks.ReduceLROnPlateau(
            monitor="val_loss", mode="min", factor=REDUCE_LR_FACTOR, patience=2, min_lr=min_learning_rate, verbose=1
        ),
    ]


def run_stage(model, name, train_data, val_data, epochs, learning_rate, patience, checkpoint) -> dict:
    compile_model(model, learning_rate)
    started = time.perf_counter()
    result = model.fit(
        train_data,
        validation_data=val_data,
        epochs=epochs,
        callbacks=callbacks(checkpoint, patience, learning_rate / 100),
        verbose=2,
    )
    history = {key: [float(v) for v in values] for key, values in result.history.items()}
    best = int(np.argmin(history["val_loss"]))
    return {
        "name": name,
        "max_epochs": epochs,
        "epochs_run": len(history["loss"]),
        "initial_learning_rate": learning_rate,
        "best_epoch": best + 1,
        "best_val_loss": history["val_loss"][best],
        "best_val_accuracy": history["val_accuracy"][best],
        "seconds": round(time.perf_counter() - started, 1),
        "history": history,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Train EfficientNetB3 (transfer learning + fine-tuning).")
    parser.add_argument("--epochs", type=int, default=INITIAL_EPOCHS, help="Maximum stage 1 epochs (default 30)")
    parser.add_argument("--fine-tune-epochs", type=int, default=FINE_TUNE_EPOCHS, help="Maximum stage 2 epochs (default 15)")
    args = parser.parse_args()
    if not 1 <= args.epochs <= INITIAL_EPOCHS or not 1 <= args.fine_tune_epochs <= FINE_TUNE_EPOCHS:
        parser.error(f"use 1-{INITIAL_EPOCHS} initial epochs and 1-{FINE_TUNE_EPOCHS} fine-tuning epochs")

    keras.utils.set_random_seed(RANDOM_STATE)
    started = time.perf_counter()
    frame, summary = load_split()
    log(f"Images per split and class: {summary['counts']}")

    train_data = LeafSequence(frame[frame["split"] == "train"], training=True)
    val_data = LeafSequence(frame[frame["split"] == "validation"])

    if CANDIDATE_DIR.exists():  # left over from an earlier run; the live model in models/ is not touched
        shutil.rmtree(CANDIDATE_DIR)
    CANDIDATE_DIR.mkdir(parents=True)
    checkpoints = [CANDIDATE_DIR / "stage1.keras", CANDIDATE_DIR / "stage2.keras"]

    model = build_model(len(CLASSES))
    log("\nStage 1: training the classification head (EfficientNetB3 frozen)")
    stage1 = run_stage(model, "initial_training", train_data, val_data, args.epochs, INITIAL_LEARNING_RATE, 6, checkpoints[0])

    model = keras.models.load_model(checkpoints[0])  # fine-tuning starts from the best stage 1 epoch
    unfrozen = unfreeze_upper_layers(model)
    log(f"\nStage 2: fine-tuning from {FINE_TUNE_FROM} upwards ({unfrozen} layers unfrozen; BatchNormalization stays frozen)")
    stage2 = run_stage(
        model, "fine_tuning", train_data, val_data, args.fine_tune_epochs, FINE_TUNE_LEARNING_RATE, 4, checkpoints[1]
    )

    stages = [stage1, stage2]
    best = int(np.argmin([stage["best_val_loss"] for stage in stages]))
    # The checkpoints also contain Adam's optimizer state, which predictions do not need and which makes the
    # fine-tuned file larger than GitHub's 100 MB limit. The final model is saved without it.
    final_model = keras.models.load_model(checkpoints[best], compile=False)
    final_model.save(CANDIDATE_DIR / MODEL_NAME, include_optimizer=False)
    for checkpoint in checkpoints:
        checkpoint.unlink()

    trained_at = datetime.now(timezone.utc)
    record = {
        "model_version": f"ENB3-{trained_at:%Y%m%d-%H%M%S}",
        "trained_at": trained_at.isoformat(),
        "keras_version": keras.__version__,
        "split_created_at": summary["created_at"],
        "selected_stage": stages[best]["name"],
        "selection_rule": "lowest validation loss",
        "hyperparameters": {
            "optimizer": "Adam",
            "loss": "sparse_categorical_crossentropy",
            "batch_size": BATCH_SIZE,
            "dropout": DROPOUT_RATE,
            "initial_learning_rate": INITIAL_LEARNING_RATE,
            "fine_tune_learning_rate": FINE_TUNE_LEARNING_RATE,
            "fine_tune_from": FINE_TUNE_FROM,
            "reduce_lr_factor": REDUCE_LR_FACTOR,
            "sampling": "class-balanced, every leaf group equally likely",
            "max_initial_epochs": args.epochs,
            "max_fine_tune_epochs": args.fine_tune_epochs,
            "random_state": RANDOM_STATE,
        },
        "image_size": IMAGE_SIZE,
        "training_seconds": round(time.perf_counter() - started, 1),
        "stages": stages,
    }
    (CANDIDATE_DIR / "class_names.json").write_text(json.dumps(CLASSES, indent=2), encoding="utf-8")
    (CANDIDATE_DIR / "training_history.json").write_text(json.dumps(record, indent=2), encoding="utf-8")

    for stage in stages:
        log(
            f"{stage['name']}: {stage['epochs_run']} of max {stage['max_epochs']} epochs, best epoch {stage['best_epoch']}, "
            f"val_loss {stage['best_val_loss']:.4f}, val_accuracy {stage['best_val_accuracy']:.4f}"
        )
    log(f"Selected: {record['selected_stage']} | version {record['model_version']} | {record['training_seconds'] / 60:.1f} min")
    log("Next: python evaluate_model.py")


if __name__ == "__main__":
    main()
