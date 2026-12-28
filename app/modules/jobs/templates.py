"""Training templates that are installed on the nodes (FR-079a).

The same IDs exist in the node agent, which refuses any other template.
"""

from app.core.states import TrainingMode

BOUNDS: dict[str, dict[str, float]] = {
    "epochs": {"minimum": 1, "maximum": 20, "default": 8},
    "rounds": {"minimum": 1, "maximum": 10, "default": 5},
    "localEpochs": {"minimum": 1, "maximum": 5, "default": 2},
    "learningRate": {"minimum": 0.0001, "maximum": 0.1, "default": 0.01},
    "batchSize": {"minimum": 8, "maximum": 128, "default": 32},
}

# Builds the network from a design that comes with the job as data (OM-01)
OWN_DESIGN = "own-design"

PARAMETERS = {
    TrainingMode.C2D: ("epochs", "learningRate", "batchSize"),
    TrainingMode.FL: ("rounds", "localEpochs", "learningRate", "batchSize"),
}

INSTALLED = (
    {
        "id": "text-embedding-bag",
        "name": "Embedding-bag text classifier",
        "version": "1.0",
        "bounds": BOUNDS,
        "description": "Averages learned vectors of character sequences. The fastest choice; "
        "works well for Amharic because it does not need a word list.",
    },
    {
        "id": "text-cnn",
        "name": "Convolutional text classifier",
        "version": "1.0",
        "bounds": BOUNDS,
        "description": "Looks for short character patterns with small convolution filters. "
        "Slower, and sensitive to the order of characters.",
    },
    {
        "id": OWN_DESIGN,
        "name": "Own model",
        "version": "1.0",
        # Deep and recurrent designs need smaller steps than the two small models above.
        "bounds": BOUNDS | {"learningRate": BOUNDS["learningRate"] | {"default": 0.003}},
        "description": "Builds and trains a model that you designed. The owner of each dataset "
        "has to allow the model first.",
    },
)
