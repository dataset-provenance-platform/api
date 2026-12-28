import uuid
from typing import Any, Literal

from pydantic import Field

from app.core.schemas import Body, ChainView, ErrorDetail, Schema, UtcTime
from app.core.states import ModelRequestState, RequestState, StartingPoint
from app.core.text import shared_text
from app.modules.own_models.design import ModelDesign
from app.modules.own_models.package import MAX_BYTES


class Choice(Schema):
    value: str
    label: str


class SettingOption(Schema):
    name: str
    title: str
    explanation: str
    kind: Literal["whole", "decimal", "choice", "switch", "list"]
    minimum: float | None
    maximum: float | None
    max_items: int | None
    choices: list[Choice]
    default: Any


class LayerOption(Schema):
    type: str
    title: str
    explanation: str
    # True for layers that must stand before the pooling layer, and for the pooling layer
    needs_positions: bool
    settings: list[SettingOption]


class StartingDesign(Schema):
    title: str
    explanation: str
    design: ModelDesign


class DesignOptions(Schema):
    """Everything that a researcher can choose while designing a model."""

    text_settings: list[SettingOption]
    layers: list[LayerOption]
    starting_designs: list[StartingDesign]
    max_layers: int
    # The longest useful text for each way to divide a text
    max_length: dict[str, int]


class DesignBody(Body):
    design: ModelDesign


class LayerView(Schema):
    """What one layer does to a text."""

    index: int
    # Also the name of its arrays in a result file
    name: str
    # None once pooling has combined the positions of the text
    positions: int | None
    size: int
    learned_numbers: int


class DesignCheck(Schema):
    """Whether a design can be trained, and how large it is (OM-04)."""

    layers: list[LayerView]
    learned_numbers: int
    max_learned_numbers: int
    # Values that training keeps in memory for one text
    intermediate_values: int
    max_intermediate_values: int
    problems: list[ErrorDetail]


class ModelNaming(Body):
    name: shared_text(3, 80)  # type: ignore[valid-type]
    purpose: shared_text(20, 500) = Field(  # type: ignore[valid-type]
        description="What the model is for. The owner of a dataset reads this."
    )


class ModelCreation(ModelNaming):
    design: ModelDesign
    starting_weights: str | None = Field(
        default=None,
        max_length=4 * MAX_BYTES // 3 + 4,
        description="Optional NumPy .npz file in Base64, with the arrays that the design needs",
    )


class ModelFromResult(ModelNaming):
    job_id: uuid.UUID


class ModelFacts(Schema):
    """What the owner of a dataset is told about a model (OM-08). It never shows the design."""

    id: uuid.UUID
    name: str
    purpose: str
    fingerprint: str
    layer_count: int
    learned_numbers: int
    starts_from: StartingPoint
    created_at: UtcTime


class ModelReference(Schema):
    """An own model in the history of a job. The researcher may have deleted it since."""

    id: uuid.UUID
    name: str
    fingerprint: str
    is_deleted: bool


class RequestModelView(Schema):
    """A model that a researcher asked to train under one access request."""

    model: ModelFacts
    state: ModelRequestState
    reason: str | None
    asked_at: UtcTime
    decided_at: UtcTime | None
    chain: ChainView | None


class ModelUse(Schema):
    """An access request in which the researcher asked for this model."""

    request_id: uuid.UUID
    dataset_title: str
    request_state: RequestState
    state: ModelRequestState
    reason: str | None
    asked_at: UtcTime
    decided_at: UtcTime | None
    chain: ChainView | None


class ModelView(ModelFacts):
    """The whole model, for its researcher only."""

    design: ModelDesign
    check: DesignCheck
    # Labels that the output layer starts with, when the starting weights include one
    label_names: list[str] | None
    uses: list[ModelUse]
    # Why the model cannot be deleted now
    kept_because: str | None
