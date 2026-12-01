# Training images

Place real potato leaf photos here, one folder per class:

```
Early_Blight/   Early Blight leaf images (.jpg, .jpeg, .png, .webp, .bmp)
Late_Blight/    Late Blight leaf images
```

Then run `dataset_preparation.py`, `train_model.py`, `evaluate_model.py` and `export_model.py` (in this order)
with Python from the `backend` folder. Image files are excluded from git (see `.gitignore`).
