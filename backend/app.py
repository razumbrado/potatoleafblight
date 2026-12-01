"""
BlightVision Flask API - serves the trained EfficientNetB3 classifier.

    python app.py                 # local, http://localhost:8001
    gunicorn app:app ...          # Render (see render.yaml)

Environment variables (optional, see .env.example):
    PORT                port for `python app.py` (default 8001)
    HOST                address for `python app.py` (default 127.0.0.1)
    MODEL_RUNTIME       onnx (default) or keras, see prediction.py
    CORS_ORIGINS        comma-separated list of allowed frontend origins
    CORS_ORIGIN_REGEX   optional regex of additional allowed origins (e.g. Vercel deployments)
    MAX_UPLOAD_MB       maximum image size in megabytes (default 10)
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from flask import Flask, jsonify, request
from flask_cors import CORS
from werkzeug.exceptions import HTTPException


def _load_env_file() -> None:
    """Minimal .env support so no extra dependency is needed. Real environment variables win."""
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()

from prediction import (  # noqa: E402  (needs the .env values)
    ALGORITHM,
    BASELINE_PATH,
    EVALUATION_PATH,
    HISTORY_PATH,
    INFO_PATH,
    ModelNotAvailableError,
    NotPotatoLeafError,
    Predictor,
    read_json,
)

API_VERSION = "3.0.0"
MAX_UPLOAD_BYTES = int(float(os.getenv("MAX_UPLOAD_MB", "10")) * 1024 * 1024)
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
CORS_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174,"
        "http://localhost:5175,http://127.0.0.1:5175,http://localhost:4173,http://127.0.0.1:4173",
    ).split(",")
    if origin.strip()
]
# Flask-CORS matches regexes from the start only, so the pattern is closed with \Z to match the whole origin.
CORS_ORIGIN_REGEX = os.getenv("CORS_ORIGIN_REGEX") or None
_origins: list = [re.compile(rf"{re.escape(origin)}\Z") for origin in CORS_ORIGINS]
if CORS_ORIGIN_REGEX:
    _origins.append(re.compile(rf"(?:{CORS_ORIGIN_REGEX})\Z"))

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(name)s  %(message)s")
logger = logging.getLogger("blightvision")

app = Flask(__name__)
app.json.sort_keys = False
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES + 64 * 1024  # the image plus the multipart headers
CORS(app, origins=_origins, methods=["GET", "POST", "OPTIONS"])

# Load the model at start-up so the first prediction is not slowed down.
predictor = Predictor()
if predictor.is_available():
    logger.info("%s model %s loaded (%s)", ALGORITHM, predictor.model_version, predictor.runtime)
else:
    logger.warning("%s", predictor.load_error)


def error(status: int, detail: str, code: str | None = None):
    body = {"detail": detail}
    if code:
        body["code"] = code
    return jsonify(body), status


@app.errorhandler(ModelNotAvailableError)
def model_missing(exc: ModelNotAvailableError):
    return error(503, str(exc), "model_not_trained")


@app.errorhandler(413)
def too_large(_):
    return error(413, f"The image is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")


@app.errorhandler(HTTPException)
def http_error(exc: HTTPException):
    return error(exc.code or 500, exc.description or exc.name)


@app.errorhandler(Exception)
def unexpected_error(_: Exception):
    logger.exception("Unhandled server error")
    return error(500, "An unexpected server error occurred.", "server_error")


@app.get("/")
def root():
    return jsonify(service="BlightVision API", health="/api/health")


@app.get("/api/health")
def health():
    available = predictor.is_available()
    return jsonify(
        status="ok",
        api_version=API_VERSION,
        model_available=available,
        model=ALGORITHM,
        model_version=predictor.model_version if available else None,
        runtime=predictor.runtime,
        evaluation_available=EVALUATION_PATH.exists(),
        detail=None if available else predictor.load_error,
    )


@app.post("/api/predict")
def predict():
    upload = request.files.get("file")
    if upload is None:
        return error(422, "No image was uploaded. Send it as the form field 'file'.")
    filename = upload.filename or ""
    extension = os.path.splitext(filename)[1].lower()
    if upload.mimetype not in ALLOWED_TYPES and extension not in ALLOWED_EXTENSIONS:
        return error(415, "Unsupported file type. Upload a JPEG, PNG or WEBP image.")
    data = upload.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        return error(400, "The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        return too_large(None)

    try:
        result = predictor.predict(data)
    except NotPotatoLeafError as exc:
        logger.info("Rejected an upload as not a potato leaf: %s", exc.check)
        return error(422, str(exc), "not_potato_leaf")
    except ValueError as exc:
        return error(422, str(exc))
    logger.info("Predicted %s (%.4f)", result["predicted_class"], result["confidence"])
    return jsonify(result)


@app.get("/api/model/evaluation")
def model_evaluation():
    evaluation = read_json(EVALUATION_PATH)
    # Training curves and baselines are optional, and only shown if they belong to this model version.
    for key, path in (("training_history", HISTORY_PATH), ("baseline", BASELINE_PATH)):
        extra = read_json(path) if path.exists() else None
        matches = extra is not None and extra.get("model_version") == evaluation["model_version"]
        evaluation[key] = extra if matches else None
    return jsonify(evaluation)


@app.get("/api/model/info")
def model_info():
    info = read_json(INFO_PATH)
    info["model_loaded"] = predictor.is_available()
    return jsonify(info)


if __name__ == "__main__":
    from waitress import serve

    host, port = os.getenv("HOST", "127.0.0.1"), int(os.getenv("PORT", "8001"))
    logger.info("BlightVision API: http://localhost:%d (stop with Ctrl+C)", port)
    serve(app, host=host, port=port, threads=4)
