"""
Evaluates the trained EfficientNetB3 model on the held-out test split.

    python evaluate_model.py

Every number comes from the model's real predictions. The test images were not used for training,
early stopping or choosing the best epoch.

Outputs (in models/candidate/, next to the trained model):
    evaluation.json, model_info.json           read by the API / Model Evaluation page
    reports/classification_report.txt
    reports/confusion_matrix.png
    reports/training_accuracy.png, validation_accuracy.png, training_loss.png, validation_loss.png
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import keras
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import tensorflow as tf
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_recall_fscore_support,
    roc_auc_score,
)

from dataset_preparation import CLASSES, RANDOM_STATE, load_split, log
from preprocessing import IMAGE_SIZE, VIEW_SHARES, load_rgb_from_path, preprocess_views
from train_model import CANDIDATE_DIR, MODEL_NAME

# Late Blight is the positive class for the single precision / recall / F1 figures because it spreads
# faster, so missing it is the costlier mistake. Per-class values are in the classification report.
POSITIVE_CLASS = "Late Blight"


def predict(model: keras.Model, files: list[str]) -> np.ndarray:
    """Class probabilities, averaged over the two views of every image (as in the API)."""
    parts = []
    for start in range(0, len(files), 8):
        views = np.stack([preprocess_views(load_rgb_from_path(f)) for f in files[start : start + 8]])
        probabilities = model.predict_on_batch(views.reshape(-1, IMAGE_SIZE, IMAGE_SIZE, 3))
        parts.append(probabilities.reshape(len(views), len(VIEW_SHARES), -1).mean(axis=1))
    return np.vstack(parts)


def confidence_bins(confidence: np.ndarray, correct: np.ndarray) -> list[dict]:
    bins = []
    for low, high in [(0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.0001)]:
        mask = (confidence >= low) & (confidence < high)
        bins.append(
            {
                "range": [low, min(high, 1.0)],
                "images": int(mask.sum()),
                "accuracy": float(correct[mask].mean()) if mask.any() else None,
            }
        )
    return bins


def save_curves(record: dict, reports: Path) -> None:
    """One chart per curve, with a line where fine-tuning starts."""
    stages = [stage["history"] for stage in record["stages"]]
    boundary = len(stages[0]["loss"])
    for key, title, name in [
        ("accuracy", "Training Accuracy", "training_accuracy"),
        ("val_accuracy", "Validation Accuracy", "validation_accuracy"),
        ("loss", "Training Loss", "training_loss"),
        ("val_loss", "Validation Loss", "validation_loss"),
    ]:
        values = [value for history in stages for value in history[key]]
        fig, ax = plt.subplots(figsize=(7, 4.2))
        ax.plot(range(1, len(values) + 1), values, color="#2f6f4f", marker="o", markersize=4, linewidth=2)
        ax.axvline(boundary + 0.5, color="#8a8a8a", linestyle="--", linewidth=1, label="Fine-tuning starts")
        ax.set(title=f"EfficientNetB3 - {title}", xlabel="Epoch", ylabel="Accuracy" if "accuracy" in key else "Loss")
        ax.grid(alpha=0.25)
        ax.legend(frameon=False)
        fig.tight_layout()
        fig.savefig(reports / f"{name}.png", dpi=150)
        plt.close(fig)


def save_confusion_matrix(matrix: np.ndarray, reports: Path) -> None:
    fig, ax = plt.subplots(figsize=(5.2, 4.6))
    ax.imshow(matrix, cmap="Greens", vmin=0)
    ax.set_xticks(range(len(CLASSES)), CLASSES)
    ax.set_yticks(range(len(CLASSES)), CLASSES)
    ax.set(title="EfficientNetB3 - Confusion Matrix (test set)", xlabel="Predicted", ylabel="Actual")
    for (row, column), value in np.ndenumerate(matrix):
        color = "white" if value > matrix.max() / 2 else "black"
        ax.text(column, row, str(value), ha="center", va="center", fontsize=16, color=color)
    fig.tight_layout()
    fig.savefig(reports / "confusion_matrix.png", dpi=150)
    plt.close(fig)


def main() -> None:
    model_path = CANDIDATE_DIR / MODEL_NAME
    if not model_path.exists():
        raise SystemExit("No newly trained model found in models/candidate/. Run `python train_model.py` first.")
    record = json.loads((CANDIDATE_DIR / "training_history.json").read_text(encoding="utf-8"))
    class_names = json.loads((CANDIDATE_DIR / "class_names.json").read_text(encoding="utf-8"))
    frame, summary = load_split()
    if record["split_created_at"] != summary["created_at"]:
        raise SystemExit("The split was recreated after training, so the test images may not be unseen. Train again.")
    if class_names != CLASSES:
        raise SystemExit(f"class_names.json {class_names} does not match {CLASSES}.")

    reports = CANDIDATE_DIR / "reports"
    reports.mkdir(exist_ok=True)
    model = keras.models.load_model(model_path)
    train = frame[frame["split"] == "train"]
    validation = frame[frame["split"] == "validation"]
    test = frame[frame["split"] == "test"]
    log(f"Predicting {len(train)} training images (without augmentation) ...")
    train_pred = predict(model, train["file"].tolist()).argmax(axis=1)
    log(f"Predicting {len(validation)} validation images ...")
    validation_pred = predict(model, validation["file"].tolist()).argmax(axis=1)
    log(f"Predicting {len(test)} held-out test images ...")
    probabilities = predict(model, test["file"].tolist())

    actual = test["target"].to_numpy()
    predicted = probabilities.argmax(axis=1)
    positive = CLASSES.index(POSITIVE_CLASS)
    labels = list(range(len(CLASSES)))
    precision, recall, f1, _ = precision_recall_fscore_support(
        actual, predicted, average="binary", pos_label=positive, zero_division=0
    )
    matrix = confusion_matrix(actual, predicted, labels=labels)
    options = {"labels": labels, "target_names": CLASSES, "zero_division": 0}
    report = classification_report(actual, predicted, output_dict=True, **options)
    report_text = classification_report(actual, predicted, digits=4, **options)

    def block(name: str) -> dict:
        row = report[name]
        return {
            "precision": float(row["precision"]),
            "recall": float(row["recall"]),
            "f1_score": float(row["f1-score"]),
            "support": int(row["support"]),
        }

    counts = summary["counts"]
    totals = {split: sum(counts[split].values()) for split in counts}
    evaluation = {
        "model_version": record["model_version"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "positive_class": POSITIVE_CLASS,
        "classes": CLASSES,
        "training_accuracy": float(accuracy_score(train["target"], train_pred)),
        "validation_accuracy": float(accuracy_score(validation["target"], validation_pred)),
        "testing_accuracy": float(accuracy_score(actual, predicted)),
        "precision": float(precision),
        "recall": float(recall),
        "f1_score": float(f1),
        "macro_f1_score": float(f1_score(actual, predicted, average="macro")),
        "roc_auc": float(roc_auc_score(actual == positive, probabilities[:, positive])),
        "confidence_reliability": confidence_bins(probabilities.max(axis=1), predicted == actual),
        "confusion_matrix": {"labels": CLASSES, "matrix": matrix.tolist()},  # rows = actual, columns = predicted
        "classification_report": {
            "per_class": {name: block(name) for name in CLASSES},
            "macro_avg": block("macro avg"),
            "weighted_avg": block("weighted avg"),
        },
        "classification_report_text": report_text,
        "misclassified": [
            {"file": path, "actual": CLASSES[a], "predicted": CLASSES[p], "confidence": float(prob.max())}
            for path, a, p, prob in zip(test["path"], actual, predicted, probabilities)
            if a != p
        ],
        "dataset": {
            "total_images": summary["total_images"],
            "class_distribution": {name: sum(counts[split][name] for split in counts) for name in CLASSES},
            "training_images": totals["train"],
            "validation_images": totals["validation"],
            "testing_images": totals["test"],
            "training_distribution": counts["train"],
            "validation_distribution": counts["validation"],
            "testing_distribution": counts["test"],
            "rejected_files": len(summary["rejected_files"]),
            "duplicate_groups": summary["duplicate_groups"],
            "images_in_duplicate_groups": summary["images_in_duplicate_groups"],
            "label_conflicts": summary["label_conflicts"],
        },
        "tuning": None,
    }
    info = {
        "algorithm": "EfficientNetB3",
        "implementation": f"TensorFlow {tf.__version__} / Keras {keras.__version__}",
        "model_version": record["model_version"],
        "training_date": record["trained_at"],
        "classes": CLASSES,
        "dataset_size": summary["total_images"],
        "train_test_split": {
            "train": 0.70,
            "validation": 0.15,
            "test": 0.15,
            "actual_train_ratio": round(totals["train"] / summary["total_images"], 4),
            "actual_validation_ratio": round(totals["validation"] / summary["total_images"], 4),
            "actual_test_ratio": round(totals["test"] / summary["total_images"], 4),
            "strategy": summary["strategy"],
            "random_state": RANDOM_STATE,
        },
        "architecture": (
            "EfficientNetB3 (ImageNet weights, include_top=False) + Global Average Pooling + Dropout + Dense (2, softmax)"
        ),
        "learning_type": "Supervised learning with transfer learning and fine-tuning",
        "hyperparameters": record["hyperparameters"],
        "image_size": IMAGE_SIZE,
        "prediction_views": list(VIEW_SHARES),
        "parameters": int(model.count_params()),
        "selected_stage": record["selected_stage"],
        "epochs": {stage["name"]: {"run": stage["epochs_run"], "max": stage["max_epochs"]} for stage in record["stages"]},
        "training_seconds": record["training_seconds"],
    }

    (CANDIDATE_DIR / "evaluation.json").write_text(json.dumps(evaluation, indent=2), encoding="utf-8")
    (CANDIDATE_DIR / "model_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    (reports / "classification_report.txt").write_text(report_text, encoding="utf-8")
    save_curves(record, reports)
    save_confusion_matrix(matrix, reports)

    log("\n" + report_text)
    log(pd.DataFrame(matrix, index=[f"actual {c}" for c in CLASSES], columns=[f"pred {c}" for c in CLASSES]).to_string())
    log(f"\nTraining accuracy : {evaluation['training_accuracy']:.4f}")
    log(f"Testing accuracy  : {evaluation['testing_accuracy']:.4f}")
    log(f"Precision / Recall / F1 (positive class {POSITIVE_CLASS}): {precision:.4f} / {recall:.4f} / {f1:.4f}")
    log("Next: python export_model.py")


if __name__ == "__main__":
    main()
