"""Describes the layers in words, so that the web application can offer them (OM-02).

The limits come from the rules in `design.py`. They are written only once.
"""

from typing import Any

from app.modules.own_models import design as parts
from app.modules.own_models.design import ModelDesign, Part, TextSettings
from app.modules.own_models.schemas import (
    Choice,
    DesignOptions,
    LayerOption,
    SettingOption,
    StartingDesign,
)

# For each setting: its title, an explanation, and the value that a new layer starts with
Texts = dict[str, tuple[str, str, Any]]

_CHOICES = {
    "letter-groups": "Groups of letters",
    "characters": "Single characters",
    "words": "Whole words",
    "gru": "GRU: fewer numbers",
    "lstm": "LSTM: a longer memory",
    "relu": "ReLU",
    "gelu": "GELU",
    "tanh": "Tanh",
    "average": "Average",
    "maximum": "Maximum",
}

_TEXT: Texts = {
    "method": (
        "Pieces of a text",
        "Groups of letters suit Amharic well, because one word has many forms.",
        "letter-groups",
    ),
    "entries": (
        "Different pieces",
        "How many kinds of pieces the model can tell apart. More kinds need more numbers.",
        8_000,
    ),
    "length": ("Pieces that are read", "The rest of a longer text is ignored.", 400),
}

_LAYERS: tuple[tuple[type[Part], str, str, bool, Texts], ...] = (
    (
        parts.EmbeddingLayer,
        "Embedding",
        "Turns every piece of a text into a row of values that the model learns. Always first.",
        True,
        {"size": ("Values for each piece", "A longer row can hold more meaning.", 32)},
    ),
    (
        parts.PositionLayer,
        "Position",
        "Tells the model where in the text a piece stands. Attention needs this.",
        True,
        {},
    ),
    (
        parts.ConvolutionLayer,
        "Convolution",
        "Looks for short patterns of neighbouring pieces, wherever they appear in the text.",
        True,
        {
            "filters": ("Patterns for each width", "How many patterns it can learn.", 32),
            "widths": ("Widths", "How many neighbouring pieces one pattern covers.", [3, 4, 5]),
        },
    ),
    (
        parts.RecurrentLayer,
        "Recurrent",
        "Reads the text from start to end and remembers what came before.",
        True,
        {
            "cell": ("Kind of memory", "How the layer remembers.", "gru"),
            "units": ("Size of the memory", "Values that it remembers at each step.", 32),
            "bothDirections": ("Read in both directions", "Also reads from end to start.", True),
        },
    ),
    (
        parts.AttentionLayer,
        "Attention",
        "Lets every piece look at all others: one block of a transformer.",
        True,
        {
            "heads": ("Heads", "Relations that it looks for at the same time.", 2),
            "units": ("Inner size", "Width of the small network inside the block.", 64),
        },
    ),
    (
        parts.NormalizationLayer,
        "Normalization",
        "Keeps the values in a steady range. This helps designs with many layers.",
        False,
        {},
    ),
    (
        parts.ActivationLayer,
        "Activation",
        "Bends the values. Without it, two layers can learn no more than one.",
        False,
        {"function": ("Function", "ReLU is a good first choice.", "relu")},
    ),
    (
        parts.DropoutLayer,
        "Dropout",
        "Hides some values at random during training, so the model does not learn by heart.",
        False,
        {"share": ("Hidden share", "0.2 hides one value in five.", 0.2)},
    ),
    (
        parts.PoolingLayer,
        "Pooling",
        "Combines all pieces of the text into one row. Every design needs exactly one.",
        True,
        {"method": ("How to combine", "Maximum keeps the strongest signal.", "maximum")},
    ),
    (
        parts.DenseLayer,
        "Dense",
        "Connects every value with every unit, to combine what was found.",
        False,
        {"units": ("Units", "Values that leave the layer.", 32)},
    ),
)


def _setting(name: str, rules: dict[str, Any], texts: tuple[str, str, Any]) -> SettingOption:
    title, explanation, default = texts
    limits = rules.get("items", rules)
    kind = "choice" if "enum" in rules else rules["type"]
    return SettingOption(
        name=name,
        title=title,
        explanation=explanation,
        kind={"integer": "whole", "number": "decimal", "boolean": "switch", "array": "list"}.get(
            kind, "choice"
        ),
        minimum=limits.get("minimum"),
        maximum=limits.get("maximum"),
        max_items=rules.get("maxItems"),
        choices=[Choice(value=item, label=_CHOICES[item]) for item in rules.get("enum", [])],
        default=default,
    )


def _settings(part: type[Part], texts: Texts) -> list[SettingOption]:
    rules = part.model_json_schema(by_alias=True)["properties"]
    return [_setting(name, rules[name], text) for name, text in texts.items()]


def _layer(kind: type[Part], *values: Any) -> LayerOption:
    title, explanation, needs_positions, texts = values
    return LayerOption(
        type=kind.model_json_schema()["properties"]["type"]["const"],
        title=title,
        explanation=explanation,
        needs_positions=needs_positions,
        settings=_settings(kind, texts),
    )


def _start(title: str, explanation: str, text: tuple[str, int, int], *layers: Any) -> Any:
    method, entries, length = text
    design = {"text": {"method": method, "entries": entries, "length": length}, "layers": layers}
    return StartingDesign(
        title=title,
        explanation=explanation,
        design=ModelDesign.model_validate(design | {"layers": list(layers)}),
    )


_STARTING_DESIGNS = (
    _start(
        "Averages",
        "Small and fast. Averages the meaning of all letter groups, then combines them.",
        ("letter-groups", 16_000, 700),
        {"type": "embedding", "size": 32},
        {"type": "pooling", "method": "average"},
        {"type": "dense", "units": 64},
        {"type": "activation", "function": "relu"},
        {"type": "dropout", "share": 0.2},
    ),
    _start(
        "Patterns",
        "A convolutional network that looks for patterns of three to five characters.",
        ("characters", 2_000, 600),
        {"type": "embedding", "size": 32},
        {"type": "convolution", "filters": 48, "widths": [3, 4, 5]},
        {"type": "activation", "function": "relu"},
        {"type": "pooling", "method": "maximum"},
        {"type": "dropout", "share": 0.3},
    ),
    _start(
        "Reading in order",
        "A recurrent network that reads the words in both directions. Slower to train.",
        ("words", 16_000, 120),
        {"type": "embedding", "size": 48},
        {"type": "recurrent", "cell": "gru", "units": 32, "bothDirections": True},
        {"type": "pooling", "method": "maximum"},
        {"type": "dropout", "share": 0.3},
    ),
    _start(
        "Small transformer",
        "Attention over the first words of a text, as in large language models.",
        ("words", 16_000, 100),
        {"type": "embedding", "size": 48},
        {"type": "position"},
        {"type": "attention", "heads": 4, "units": 96},
        {"type": "normalization"},
        {"type": "pooling", "method": "average"},
        {"type": "dropout", "share": 0.2},
    ),
)

OPTIONS = DesignOptions(
    text_settings=_settings(TextSettings, _TEXT),
    layers=[_layer(*values) for values in _LAYERS],
    starting_designs=list(_STARTING_DESIGNS),
    max_layers=parts.MAX_LAYERS,
    max_length=parts.MAX_LENGTH,
)
