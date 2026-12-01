# BlightVision backend – EfficientNetB3 classifier (Python + Flask)

A TensorFlow/Keras **EfficientNetB3** CNN that classifies potato leaf photos as **Early Blight** or **Late
Blight**, and the Flask API that the React app calls.

```
backend/
  dataset/                 Early_Blight/ and Late_Blight/ images (not in git)
  models/
    efficientnetb3.keras   trained model
    efficientnetb3.onnx    the same trained weights for ONNX Runtime (used by the API)
    class_names.json       class names, in the order of the softmax outputs
    dataset_split.json     which image is in which split
    training_history.json  accuracy and loss of every epoch, training settings
    evaluation.json        metrics on the held-out test split
    model_info.json        model, dataset and split description
    leaf_guard.npz         reference used to reject images that are not potato blight leaves
    baseline.json          results of the Custom 3-Block CNN on the same test images
    baseline_cnn.keras     the trained Custom 3-Block CNN (comparison only)
    reports/               accuracy / loss curves, confusion matrix, classification report
  preprocessing.py         image preprocessing used everywhere (training, testing, prediction)
  augmentation.py          random changes to training images only
  dataset_preparation.py   1. groups photos of the same leaf, creates the 70 / 15 / 15 split
  model_architecture.py    EfficientNetB3 + new classification head, unfreezing for fine-tuning
  train_model.py           2. initial training and fine-tuning
  evaluate_model.py        3. test metrics and charts
  export_model.py          4. ONNX conversion + check, leaf guard, puts the new model into use
  baseline_model.py        5. Custom 3-Block CNN, for comparison only (never used by the API)
  leaf_guard.py            "is this a potato blight leaf?" check
  prediction.py            loads the model and predicts one image
  app.py                   Flask API
  requirements.txt         training + local development (TensorFlow)
  requirements-deploy.txt  API only (ONNX Runtime, no TensorFlow)
```

## How it works

1. **Preprocessing** – decode, fix phone rotation (EXIF), RGB, resize to 300 × 300, pixel values 0–255. The
   network has its own rescaling and normalisation layers, so pixels are not divided by 255. Training,
   evaluation and the API all use the same `preprocess()` function. **Predictions use two views**: the full image and its
   centre (70 % of the width and height). Their probabilities are averaged. Evaluation, the ONNX check, the baseline
   and the API all use the same `preprocess_views()` function; training uses one augmented view per image.
2. **Model** – EfficientNetB3 (`weights="imagenet"`, `include_top=False`, 300 × 300 × 3) → Global Average Pooling →
   Dropout (0.3) → Dense (2 neurons, softmax).
3. **Initial training** (at most 30 epochs) – EfficientNetB3 is frozen; only the new head learns. Adam, 0.001.
4. **Fine-tuning** (at most 15 epochs) – starts from the best initial epoch. Block 6 and everything above it are
   also trained, except BatchNormalization. Adam, 0.00005.
5. Both stages use sparse categorical crossentropy, EarlyStopping, ModelCheckpoint and ReduceLROnPlateau on the
   validation loss. The epoch with the **lowest validation loss** of both stages is kept, so fine-tuning is
   only used if it helped.

### Dataset

1,000 Early Blight and 1,000 Late Blight smartphone photos from smallholder potato farms, selected from:

> *Irish potato imagery dataset for detection of early and late blight diseases* (Tanzania), Zenodo DOI
> [10.5281/zenodo.8286529](https://zenodo.org/records/8286529), licensed **CC BY 4.0** – credit the authors
> when you use or publish results based on it.

### Data leakage

The dataset has several photos of many leaves. If one photo were used for training and another photo of the
same leaf for testing, the test result would look better than it really is.

`dataset_preparation.py` finds these photos by matching SIFT keypoints and checking their positions (RANSAC),
and puts them in one group. A group is never divided between splits. It also finds identical files and
flipped / rotated copies. No automatic method is perfect, so a few related photos may be missed.

The check also lists related photos with **different labels** (`label_conflicts` in `dataset_split.json`). Ask a
plant expert about these. Labels are never changed automatically.

The check used for the previous Logistic Regression model did not find these photos. Its reported accuracy was
measured on a different split with related photos on both sides, so **do not compare it directly** with the
EfficientNetB3 result.

### How the current model was chosen

The first model (`ENB3-20261130-030254`, one view, 98.00 % test accuracy) made all six of its test errors on
Early Blight. The training images have far fewer groups of Early Blight leaves (225) than of Late Blight leaves (562).
A second model was therefore trained with:

- every leaf group in a class equally likely to be drawn (the classes stay balanced),
- extra zoomed-out and low-resolution versions of the training images,
- a higher fine-tuning learning rate (0.00005 instead of 0.00001) that is reduced more slowly.

Before this training, four rules were set for replacing the first model, based on the normal validation images with
one view. The second model **passed two and failed two**: accuracy was 97.33 % (at least 97.67 % was needed) and
validation loss was 0.0613 (below 0.0610 was needed). It passed the rules for Early Blight recall (96.67 %) and Late
Blight recall (98.00 %).

Two-view prediction was then compared on the validation images. These results were seen **before** the final choice,
so this was a new decision and not a pass of the original rules:

| Validation images | Accuracy | Early recall | Late recall | Accuracy, simulated distance |
| --- | --- | --- | --- | --- |
| First model, one view | 97.67 % | 95.33 % | 100.00 % | 70.67 % |
| First model, two views | 99.00 % | 98.00 % | 100.00 % | 86.67 % |
| Second model, one view | 97.33 % | 96.67 % | 98.00 % | 97.33 % |
| **Second model, two views (used)** | 98.33 % | 98.67 % | 98.00 % | 97.67 % |

The last option was chosen because its two recalls are similar and it handles simulated distance better. That
simulation uses the same kind of zoom-out as the second model's training, so it favours the second model.

Only this option was then evaluated on the test images. They had already been used to evaluate the first model, so
**they are no longer a completely new test**. Use new, expert-labelled photos for stronger evidence.

### Evaluation

- The test split is not used for training, early stopping or choosing the best epoch.
- The single precision, recall and F1 values use **Late Blight** as the positive class. The classification
  report has the values of both classes.
- **Do not change settings and retrain repeatedly to improve the test result.** Use the validation results for
  decisions; otherwise the test set is no longer unseen.

### Baseline

`baseline_model.py` trains a **Custom 3-Block CNN** from scratch, without pretrained weights: three blocks of
Conv (32, 64, 128 filters, 3 x 3) + BatchNormalization + ReLU + MaxPooling, then Global Average Pooling, Dropout and
Dense (2, softmax). It has 94,178 parameters.

It uses the same split, 300 x 300 input, augmentation, sampling, batch size, optimizer, loss, two-view prediction and
choice of the best epoch (lowest validation loss) as EfficientNetB3. It can train for at most 45 epochs (EfficientNetB3:
30 + 15), in one stage. Because it starts from scratch, it has more patience before the learning rate is reduced or
training stops. The test images are used once, after training.

It is only a comparison: the API never uses it. The exact McNemar p-value is approximate, because some test images
show the same leaf. Run the script again after every new training; the website hides a baseline that belongs to
another model version. The baseline replaced two earlier ones that used Logistic Regression.

### ONNX and the leaf guard

TensorFlow needs more memory than Render's free plan (512 MB) provides. `export_model.py` converts the trained
`.keras` file to ONNX, which contains the **same trained EfficientNetB3 weights**. It compares both files on every
validation and test image, and stops if a class changes or a probability differs by more than 0.0001.

The model only knows two classes. The leaf guard rejects images that are very different from the training
photos. It does not choose the disease, and it can make mistakes. The test metrics describe the classifier without
the guard; `model_info.json` records how many test images the guard rejects.

## Setup (Windows, Python 3.11)

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

TensorFlow does not support GPUs on native Windows since version 2.11, so training uses the CPU.

## Train, evaluate and export

Run these in order. Training can take a few hours; keep the laptop plugged in and awake.

```powershell
.\.venv\Scripts\python.exe dataset_preparation.py   # only when the dataset has changed
.\.venv\Scripts\python.exe train_model.py
.\.venv\Scripts\python.exe evaluate_model.py
.\.venv\Scripts\python.exe export_model.py
.\.venv\Scripts\python.exe baseline_model.py
```

New files stay in `models/candidate/` until `export_model.py` finishes its checks. Until then the API keeps using
the current model; afterwards it loads the new model on the next request. Commit `dataset_split.json` with the
model, because it records exactly which images were used for testing.

## Run

```powershell
.\.venv\Scripts\python.exe app.py      # API:     http://localhost:8001/api/health
npm run dev                            # website: http://localhost:5173 (second terminal, project folder)
```

Or double-click `start-blightvision.bat`. The root `.env` must contain `VITE_API_BASE_URL=http://localhost:8001`.

To use the `.keras` file with TensorFlow instead of ONNX:

```powershell
$env:MODEL_RUNTIME = "keras"
.\.venv\Scripts\python.exe app.py
```

## Test

```powershell
curl.exe -F "file=@dataset/Late_Blight/lateblt0.jpg" http://localhost:8001/api/predict
```

- **Detection page** – upload a leaf and click *Analyze Image*. The result shows the photo, the disease and the
  confidence.
- **Model Evaluation page** – shows the metrics from `evaluation.json`.
- **Automatic check** – with the API and website running, `npm run verify:model` (project folder) checks that the
  website shows exactly what the API returned.

A correct answer for an image from the dataset is not proof of accuracy, because the model may have been trained on
it. Use new photos to try the system.

## API

| Method and path | Description |
| --- | --- |
| `GET /api/health` | Status, model version and runtime |
| `POST /api/predict` | Form field `file` (JPEG / PNG / WEBP, at most 10 MB) |
| `GET /api/model/evaluation` | `evaluation.json` plus `training_history` and `baseline` (`null` if missing or from another model version) |
| `GET /api/model/info` | `model_info.json` plus `model_loaded` |

`POST /api/predict` returns `predicted_class`, `confidence` (0–1, as stored in the database),
`confidence_percentage` (0–100), `probabilities`, `model`, `model_version` and `inference_ms`.

Errors return `{"detail": "..."}`, some with a `code`: `400` empty file, `413` too large, `415` wrong file type,
`422` no file, unreadable image or not a potato blight leaf (`not_potato_leaf`), `503` no trained model
(`model_not_trained`), `500` unexpected error.

Optional settings (`backend/.env`, see `.env.example`): `PORT`, `HOST`, `MODEL_RUNTIME`, `CORS_ORIGINS`,
`CORS_ORIGIN_REGEX`, `MAX_UPLOAD_MB`.

## Deploy to Render

`render.yaml` installs `requirements-deploy.txt` and starts `gunicorn app:app` with one worker.

**If the Render service was not created from the Blueprint**, Render ignores `render.yaml`. Change its *Start
Command* in the dashboard yourself, at the same time as the push (the old `uvicorn main:app` command no longer works):

```
gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 120
```

and set `MODEL_RUNTIME=onnx`, `ORT_THREADS=1`, `PYTHON_VERSION=3.11.8` and
`CORS_ORIGIN_REGEX=https://.*[.]vercel[.]app`.

1. Commit the code and the new files in `models/` (including the `.keras` and `.onnx` files), then push.
2. When the deploy has finished, open `https://<service-name>.onrender.com/api/health`. It must show
   `"model": "EfficientNetB3"` and `"model_available": true`.
3. Analyze a photo on the website and check the memory use under *Metrics* in Render.

Vercel (website) and Render (API) deploy separately. While only one of them is updated, the Model Evaluation page
may show an error. If the deploy fails, use *Rollback* in Render.

Free services sleep after 15 minutes without traffic and take about a minute to wake.

## Limitations

- Only Early Blight and Late Blight; there is no healthy class. Other leaf diseases may still get one of the
  two labels, because the leaf guard cannot reject every other image.
- All photos come from one dataset (Tanzania). Results on other varieties, cameras or places can be worse.
- Confidence is the softmax output of the model, not a guarantee that the prediction is correct.
