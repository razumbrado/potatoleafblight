"""
Baseline for comparison with EfficientNetB3: a custom 3-block CNN trained from scratch.
It is NOT used by the API for predictions.

    python baseline_model.py      # after export_model.py; writes models/baseline.json and baseline_cnn.keras

    image 300x300x3 -> rescale to 0-1
      -> block 1: Conv 32 (3x3), BatchNormalization, ReLU, MaxPooling
      -> block 2: Conv 64 (3x3), BatchNormalization, ReLU, MaxPooling
      -> block 3: Conv 128 (3x3), BatchNormalization, ReLU, MaxPooling
      -> Global Average Pooling -> Dropout -> Dense (2, softmax)

Same as EfficientNetB3: data split, input size, augmentation, sampling, batch size, optimizer (Adam), loss,
maximum number of epochs (45 = 30 + 15), choice of the best epoch (lowest validation loss) and two-view
prediction. Different: no pretrained weights, one training stage, and more patience before the learning rate
is reduced or training stops, because a network trained from scratch learns more slowly.

The test images are used once, after training. The exact McNemar test compares both models on the same test
images. It treats the images as independent, but some show the same leaf, so its p-value is only approximate.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import keras
import numpy as np
from scipy.stats import binomtest
from sklearn.metrics import accuracy_score, confusion_matrix, precision_recall_fscore_support

from dataset_preparation import CLASSES, RANDOM_STATE, load_split, log
from evaluate_model import POSITIVE_CLASS, predict
from model_architecture import DROPOUT_RATE
from preprocessing import IMAGE_SIZE
from train_model import (
    FINE_TUNE_EPOCHS,
    INITIAL_EPOCHS,
    INITIAL_LEARNING_RATE,
    MODELS_DIR,
    REDUCE_LR_FACTOR,
    LeafSequence,
    compile_model,
)

NAME = "Custom 3-Block CNN"
BLOCK_FILTERS = (32, 64, 128)
MAX_EPOCHS = INITIAL_EPOCHS + FINE_TUNE_EPOCHS
STOP_PATIENCE = 10
REDUCE_LR_PATIENCE = 4
CHECKPOINT = MODELS_DIR / ".baseline_checkpoint.keras"


def build_baseline(num_classes: int = len(CLASSES)) -> keras.Model:
    inputs = keras.Input((IMAGE_SIZE, IMAGE_SIZE, 3), name="image")
    x = keras.layers.Rescaling(1 / 255, name="rescaling")(inputs)
    for number, filters in enumerate(BLOCK_FILTERS, start=1):
        x = keras.layers.Conv2D(filters, 3, padding="same", use_bias=False, name=f"block{number}_conv")(x)
        x = keras.layers.BatchNormalization(name=f"block{number}_bn")(x)
        x = keras.layers.Activation("relu", name=f"block{number}_relu")(x)
        x = keras.layers.MaxPooling2D(2, name=f"block{number}_pool")(x)
    x = keras.layers.GlobalAveragePooling2D(name="global_average_pooling")(x)
    x = keras.layers.Dropout(DROPOUT_RATE, name="dropout")(x)
    outputs = keras.layers.Dense(num_classes, activation="softmax", name="predictions")(x)
    return keras.Model(inputs, outputs, name="custom_3_block_cnn")


def train(model: keras.Model, frame) -> dict:
    compile_model(model, INITIAL_LEARNING_RATE)
    monitor = {"monitor": "val_loss", "mode": "min", "verbose": 1}
    result = model.fit(
        LeafSequence(frame[frame["split"] == "train"], training=True),
        validation_data=LeafSequence(frame[frame["split"] == "validation"]),
        epochs=MAX_EPOCHS,
        verbose=2,
        callbacks=[
            keras.callbacks.ModelCheckpoint(str(CHECKPOINT), save_best_only=True, **monitor),
            keras.callbacks.EarlyStopping(patience=STOP_PATIENCE, **monitor),
            keras.callbacks.ReduceLROnPlateau(
                factor=REDUCE_LR_FACTOR, patience=REDUCE_LR_PATIENCE, min_lr=INITIAL_LEARNING_RATE / 100, **monitor
            ),
        ],
    )
    return {key: [float(v) for v in values] for key, values in result.history.items()}


def main() -> None:
    evaluation = json.loads((MODELS_DIR / "evaluation.json").read_text(encoding="utf-8"))
    history = json.loads((MODELS_DIR / "training_history.json").read_text(encoding="utf-8"))
    frame, summary = load_split()
    if history["split_created_at"] != summary["created_at"] or history["model_version"] != evaluation["model_version"]:
        raise SystemExit("The split, training history and evaluation do not belong together. Train and export again.")

    test = frame[frame["split"] == "test"]
    wrong_files = {item["file"] for item in evaluation["misclassified"]}
    main_correct = ~test["path"].isin(wrong_files).to_numpy()
    if not np.isclose(main_correct.mean(), evaluation["testing_accuracy"]):
        raise SystemExit("evaluation.json does not match the test split.")

    keras.utils.set_random_seed(RANDOM_STATE)
    started = time.perf_counter()
    model = build_baseline()
    log(f"Training the {NAME} from scratch ({model.count_params():,} parameters, at most {MAX_EPOCHS} epochs)")
    epochs = train(model, frame)
    seconds = round(time.perf_counter() - started, 1)

    best = int(np.argmin(epochs["val_loss"]))
    model = keras.models.load_model(CHECKPOINT, compile=False)
    log(f"Best epoch: {best + 1} of {len(epochs['loss'])} (validation loss {epochs['val_loss'][best]:.4f})")

    validation = frame[frame["split"] == "validation"]
    validation_pred = predict(model, validation["file"].tolist()).argmax(axis=1)
    log(f"Predicting {len(test)} held-out test images ...")
    actual = test["target"].to_numpy()
    predicted = predict(model, test["file"].tolist()).argmax(axis=1)

    precision, recall, f1, _ = precision_recall_fscore_support(
        actual, predicted, average="binary", pos_label=CLASSES.index(POSITIVE_CLASS), zero_division=0
    )
    correct = predicted == actual
    only_main = int((main_correct & ~correct).sum())
    only_baseline = int((~main_correct & correct).sum())
    different = only_main + only_baseline
    baseline = {
        "name": NAME,
        "description": "Trained from scratch, without pretrained weights",
        "parameters": int(model.count_params()),
        "block_filters": list(BLOCK_FILTERS),
        "max_epochs": MAX_EPOCHS,
        "epochs_run": len(epochs["loss"]),
        "best_epoch": best + 1,
        "best_val_loss": epochs["val_loss"][best],
        "validation_accuracy": float(accuracy_score(validation["target"], validation_pred)),
        "training_seconds": seconds,
        "testing_accuracy": float(accuracy_score(actual, predicted)),
        "precision": float(precision),
        "recall": float(recall),
        "f1_score": float(f1),
        "confusion_matrix": confusion_matrix(actual, predicted, labels=list(range(len(CLASSES)))).tolist(),
        "wrong": int((~correct).sum()),
        "only_efficientnetb3_correct": only_main,
        "only_baseline_correct": only_baseline,
        "mcnemar_p_value": float(binomtest(only_main, different, 0.5).pvalue) if different else 1.0,
        "history": epochs,
    }
    result = {
        "model_version": evaluation["model_version"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "positive_class": POSITIVE_CLASS,
        "test_images": int(len(actual)),
        "baselines": [baseline],
    }

    model.save(MODELS_DIR / "baseline_cnn.keras", include_optimizer=False)
    CHECKPOINT.unlink()
    tmp = MODELS_DIR / ".baseline.json.tmp"
    tmp.write_text(json.dumps(result, indent=2), encoding="utf-8")
    os.replace(tmp, MODELS_DIR / "baseline.json")
    log(json.dumps({key: value for key, value in baseline.items() if key != "history"}, indent=1))
    log(f"EfficientNetB3 test accuracy: {evaluation['testing_accuracy']:.4f}. Saved models/baseline.json")


if __name__ == "__main__":
    main()
