"""
Prepares the evaluated EfficientNetB3 model for the API and puts it into use.

    python export_model.py

1. Converts efficientnetb3.keras to efficientnetb3.onnx (same trained weights, much less memory than
   TensorFlow, so it can run on Render's free plan).
2. Compares both files on both views of every validation and test image. Any different final class, or a
   probability difference above 0.0001 in any view, stops the export.
3. Builds the leaf guard from training (reference) and validation (threshold) images, and reports how
   many test images it would wrongly reject.
4. Moves the new files from models/candidate/ to models/. Until this step the old model stays in use.
"""

from __future__ import annotations

import json
import os
import shutil

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import keras
import numpy as np
import onnxruntime as ort
import tensorflow as tf
import tf2onnx
from tensorflow.python.framework.convert_to_constants import convert_variables_to_constants_v2

import leaf_guard
from augmentation import augment
from dataset_preparation import RANDOM_STATE, load_split, log
from model_architecture import embedding_model
from preprocessing import IMAGE_SIZE, VIEW_SHARES, load_rgb_from_path, preprocess, preprocess_views
from train_model import CANDIDATE_DIR, MODEL_NAME, MODELS_DIR

ONNX_NAME = "efficientnetb3.onnx"
GUARD_NAME = "leaf_guard.npz"
MAX_DIFFERENCE = 1e-4
REQUIRED = [MODEL_NAME, "class_names.json", "training_history.json", "evaluation.json", "model_info.json"]


def convert(model: keras.Model, path) -> None:
    """model must return (probabilities, embedding). Variables are frozen into the graph first; without this,
    tf2onnx leaves EfficientNet's normalisation constants out of the file."""

    @tf.function(input_signature=[tf.TensorSpec((None, IMAGE_SIZE, IMAGE_SIZE, 3), tf.float32, name="image")])
    def serve(image):
        probabilities, embedding = model(image, training=False)
        return probabilities, embedding

    frozen = convert_variables_to_constants_v2(serve.get_concrete_function())
    tf2onnx.convert.from_graph_def(
        frozen.graph.as_graph_def(),
        input_names=[tensor.name for tensor in frozen.inputs],
        output_names=[tensor.name for tensor in frozen.outputs],
        opset=17,
        output_path=str(path),
    )


def main() -> None:
    missing = [name for name in REQUIRED if not (CANDIDATE_DIR / name).exists()]
    if missing:
        raise SystemExit(f"Missing in models/candidate/: {', '.join(missing)}. Run train_model.py and evaluate_model.py first.")
    versions = {
        json.loads((CANDIDATE_DIR / name).read_text(encoding="utf-8"))["model_version"]
        for name in ("training_history.json", "evaluation.json", "model_info.json")
    }
    if len(versions) != 1:
        raise SystemExit("The evaluation belongs to a different model. Run `python evaluate_model.py` again.")
    version = versions.pop()
    frame, _ = load_split()

    log("[1/4] Converting the .keras model to ONNX")
    model = embedding_model(keras.models.load_model(CANDIDATE_DIR / MODEL_NAME))
    onnx_path = CANDIDATE_DIR / ONNX_NAME
    convert(model, onnx_path)
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name

    def run(images: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        probabilities, embedding = session.run(None, {input_name: np.stack([preprocess(img) for img in images])})
        return probabilities, embedding

    def batches(files: list[str]):
        for start in range(0, len(files), 16):
            yield start, [load_rgb_from_path(f) for f in files[start : start + 16]]

    log("[2/4] Comparing ONNX with Keras on the validation and test images")
    embeddings: dict[str, np.ndarray] = {}
    shares: dict[str, np.ndarray] = {}
    largest, changed, compared = 0.0, 0, 0
    for split in ("validation", "test"):
        parts, split_shares = [], []
        for _, images in batches(frame.loc[frame["split"] == split, "file"].tolist()):
            views = np.concatenate([preprocess_views(img) for img in images])
            probabilities, embedding = session.run(None, {input_name: views})
            reference = model.predict_on_batch(views)[0]
            largest = max(largest, float(np.abs(probabilities - reference).max()))
            shape = (len(images), len(VIEW_SHARES), -1)
            final, final_reference = probabilities.reshape(shape).mean(axis=1), reference.reshape(shape).mean(axis=1)
            changed += int((final.argmax(axis=1) != final_reference.argmax(axis=1)).sum())
            compared += len(images)
            parts.append(embedding[:: len(VIEW_SHARES)])  # the leaf guard uses the full image only
            split_shares.extend(leaf_guard.plant_share(img) for img in images)
        embeddings[split] = np.vstack(parts)
        shares[split] = np.array(split_shares)
    log(f"  {compared} images: {changed} changed classes, largest probability difference {largest:.7f}")
    if changed or not largest <= MAX_DIFFERENCE:
        raise SystemExit("ONNX and Keras do not match. The model was not put into use.")

    log("[3/4] Building the leaf guard")
    parts, train_shares = [], []
    for start, images in batches(frame.loc[frame["split"] == "train", "file"].tolist()):
        parts.append(run(images)[1])
        varied = [augment(img, np.random.default_rng([RANDOM_STATE, 999, start + i])) for i, img in enumerate(images)]
        parts.append(run(varied)[1])  # other zoom levels, angles and light, as in real use
        train_shares.extend(leaf_guard.plant_share(img) for img in images)
    guard = leaf_guard.build(np.vstack(parts), embeddings["validation"], np.array(train_shares), version)
    np.savez_compressed(CANDIDATE_DIR / GUARD_NAME, **guard)
    distances = leaf_guard.distance(
        embeddings["test"], guard["mean"].astype(np.float64), guard["precision"].astype(np.float64)
    )
    rejected = int(((distances > guard["threshold"]) | (shares["test"] < guard["min_plant_share"])).sum())
    log(f"  Threshold {float(guard['threshold']):.1f}; wrongly rejects {rejected} of {len(distances)} test images")

    info_path = CANDIDATE_DIR / "model_info.json"
    info = json.loads(info_path.read_text(encoding="utf-8"))
    info["onnx_check"] = {"images": compared, "changed_classes": changed, "max_probability_difference": largest}
    info["leaf_guard"] = {"test_images": len(distances), "test_images_rejected": rejected}
    info_path.write_text(json.dumps(info, indent=2), encoding="utf-8")

    log("[4/4] Putting the new model into use")
    reports = MODELS_DIR / "reports"
    if reports.exists():
        shutil.rmtree(reports)
    shutil.move(str(CANDIDATE_DIR / "reports"), str(reports))
    # model_info.json is replaced last: the API reloads the model when that file changes.
    for name in [MODEL_NAME, ONNX_NAME, GUARD_NAME, "class_names.json", "training_history.json", "evaluation.json", "model_info.json"]:
        os.replace(CANDIDATE_DIR / name, MODELS_DIR / name)
    shutil.rmtree(CANDIDATE_DIR)
    log(f"Model {version} is ready. Start the API with: python app.py")


if __name__ == "__main__":
    main()
