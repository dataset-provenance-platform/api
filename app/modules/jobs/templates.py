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

PARAMETERS = {
    TrainingMode.C2D: ("epochs", "learningRate", "batchSize"),
    TrainingMode.FL: ("rounds", "localEpochs", "learningRate", "batchSize"),
}

INSTALLED = (
    {
        "id": "text-embedding-bag",
        "name": "Embedding-bag text classifier",
        "version": "1.0",
        "description": "Averages learned vectors of character sequences. The fastest choice; "
        "works well for Amharic because it does not need a word list.",
    },
    {
        "id": "text-cnn",
        "name": "Convolutional text classifier",
        "version": "1.0",
        "description": "Looks for short character patterns with small convolution filters. "
        "Slower, and sensitive to the order of characters.",
    },
)
