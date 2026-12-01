"""
EfficientNetB3 transfer-learning architecture.

    image 300x300x3 -> EfficientNetB3 (ImageNet weights, no top) -> Global Average Pooling -> Dropout
                    -> Dense(2, softmax)
"""

from __future__ import annotations

import keras

from preprocessing import IMAGE_SIZE

BACKBONE_NAME = "efficientnetb3"
EMBEDDING_LAYER = "global_average_pooling"
DROPOUT_RATE = 0.3
FINE_TUNE_FROM = "block6a"  # blocks 6, 7 and the top convolution are unfrozen for fine-tuning


def build_backbone() -> keras.Model:
    return keras.applications.EfficientNetB3(
        include_top=False, weights="imagenet", input_shape=(IMAGE_SIZE, IMAGE_SIZE, 3), name=BACKBONE_NAME
    )


def build_model(num_classes: int = 2) -> keras.Model:
    backbone = build_backbone()
    backbone.trainable = False  # stage 1: only the new classification head learns
    inputs = keras.Input((IMAGE_SIZE, IMAGE_SIZE, 3), name="image")
    # training=False keeps BatchNormalization in inference mode, also during fine-tuning.
    x = backbone(inputs, training=False)
    x = keras.layers.GlobalAveragePooling2D(name=EMBEDDING_LAYER)(x)
    x = keras.layers.Dropout(DROPOUT_RATE, name="dropout")(x)
    outputs = keras.layers.Dense(num_classes, activation="softmax", name="predictions")(x)
    return keras.Model(inputs, outputs, name="blightvision_efficientnetb3")


def unfreeze_upper_layers(model: keras.Model) -> int:
    """Stage 2: unfreezes the upper blocks (not BatchNormalization). Returns the number of unfrozen layers."""
    backbone = model.get_layer(BACKBONE_NAME)
    backbone.trainable = True
    reached = False
    unfrozen = 0
    for layer in backbone.layers:
        reached = reached or layer.name.startswith(FINE_TUNE_FROM)
        layer.trainable = reached and not isinstance(layer, keras.layers.BatchNormalization)
        if layer.trainable and layer.weights:
            unfrozen += 1
    if not unfrozen:
        raise RuntimeError(f"No layer starting with '{FINE_TUNE_FROM}' was found in EfficientNetB3.")
    return unfrozen


def embedding_model(model: keras.Model) -> keras.Model:
    """Same network with two outputs: class probabilities and the 1,536 pooled features (leaf guard)."""
    return keras.Model(model.input, [model.output, model.get_layer(EMBEDDING_LAYER).output])
