"""Client for the data-owner node agents (Table 3.5)."""

import uuid
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel


class NodeUnreachable(Exception):
    """The node did not answer, or answered with something that is not its protocol."""


class NodeRefused(Exception):
    """The node's own authorization checks refused a job."""


class NodeJobMissing(Exception):
    """The node does not know the job, for example because it restarted."""


class _NodeMessage(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class DatasetFacts(_NodeMessage):
    handle: str = Field(max_length=120)
    file_format: str = Field(alias="format", max_length=20)
    file_size_bytes: int = Field(ge=0)
    example_count: int = Field(ge=1)
    label_names: list[str] = Field(min_length=2)
    file_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class NodeHealth(_NodeMessage):
    agent_version: str
    node_id: str = Field(min_length=8, max_length=64)
    free_disk_bytes: int
    # Encrypts researchers' models for this node. It changes when the node restarts.
    model_key: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class EpochMetrics(_NodeMessage):
    epoch: int
    example_count: int
    accuracy: float
    macro_f1: float
    loss: float
    duration_seconds: float


class NodeJobStatus(_NodeMessage):
    state: str
    current_epoch: int = 0
    elapsed_seconds: float = 0
    metrics: list[EpochMetrics] = []
    failure_reason: str | None = None
    dataset_unavailable: bool = False
    result: dict[str, Any] | None = None


@dataclass(frozen=True)
class NodeAddress:
    base_url: str
    api_key: str


class NodeGateway(Protocol):
    def health(self, node: NodeAddress) -> NodeHealth: ...
    def datasets(self, node: NodeAddress) -> list[DatasetFacts]: ...
    def start_c2d(self, node: NodeAddress, body: dict[str, Any]) -> None: ...
    def start_fl_client(self, node: NodeAddress, body: dict[str, Any]) -> None: ...
    def job_status(self, node: NodeAddress, job_id: uuid.UUID) -> NodeJobStatus: ...
    def model(self, node: NodeAddress, job_id: uuid.UUID) -> bytes: ...
    def cancel(self, node: NodeAddress, job_id: uuid.UUID) -> None: ...


class HttpNodeGateway:
    def __init__(self, timeout_seconds: float) -> None:
        self._client = httpx.Client(timeout=timeout_seconds, follow_redirects=False)

    def _call(self, node: NodeAddress, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = self._client.request(
                method, node.base_url + path, headers={"X-Node-Key": node.api_key}, **options
            )
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise NodeUnreachable(type(error).__name__) from error
        if response.status_code == 403:
            raise NodeRefused(_message(response))
        if response.status_code == 404:
            raise NodeJobMissing(_message(response))
        if response.is_error:
            raise NodeUnreachable(f"HTTP {response.status_code}")
        return response

    def health(self, node: NodeAddress) -> NodeHealth:
        return self._parse(NodeHealth, self._call(node, "GET", "/health"))

    def datasets(self, node: NodeAddress) -> list[DatasetFacts]:
        response = self._call(node, "GET", "/datasets")
        try:
            return [DatasetFacts.model_validate(item) for item in response.json()]
        except (ValueError, TypeError) as error:
            raise NodeUnreachable("The node sent an unexpected answer") from error

    def start_c2d(self, node: NodeAddress, body: dict[str, Any]) -> None:
        self._call(node, "POST", "/c2d/jobs", json=body)

    def start_fl_client(self, node: NodeAddress, body: dict[str, Any]) -> None:
        self._call(node, "POST", "/fl/clients", json=body)

    def job_status(self, node: NodeAddress, job_id: uuid.UUID) -> NodeJobStatus:
        return self._parse(NodeJobStatus, self._call(node, "GET", f"/c2d/jobs/{job_id}"))

    def model(self, node: NodeAddress, job_id: uuid.UUID) -> bytes:
        return self._call(node, "GET", f"/c2d/jobs/{job_id}/model").content

    def cancel(self, node: NodeAddress, job_id: uuid.UUID) -> None:
        self._call(node, "POST", f"/jobs/{job_id}/cancel")

    @staticmethod
    def _parse[Message: BaseModel](kind: type[Message], response: httpx.Response) -> Message:
        try:
            return kind.model_validate(response.json())
        except (ValidationError, ValueError) as error:
            raise NodeUnreachable("The node sent an unexpected answer") from error


def _message(response: httpx.Response) -> str:
    try:
        return str(response.json()["message"])[:300]
    except (ValueError, KeyError, TypeError):
        return f"HTTP {response.status_code}"
