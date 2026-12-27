"""Clients for the aggregation server and the evaluator."""

import uuid
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic.alias_generators import to_camel


class TrainingServiceUnavailable(Exception):
    """The service did not answer."""


class TrainingServiceRefused(Exception):
    """The service answered, but could not accept the call."""


class _Message(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class RoundMetrics(_Message):
    round: int
    responding_requests: list[str]
    example_count: int
    accuracy: float
    macro_f1: float
    loss: float
    duration_seconds: float
    bytes_sent: int
    bytes_received: int


class AggregationStatus(_Message):
    state: str
    current_round: int = 0
    elapsed_seconds: float = 0
    metrics: list[RoundMetrics] = []
    failure_reason: str | None = None
    safeguards: str = "None"
    result: dict[str, Any] | None = None


class EvaluationStatus(_Message):
    state: str
    failure_reason: str | None = None
    result: dict[str, Any] | None = None


class AggregationGateway(Protocol):
    def health(self) -> dict[str, Any]: ...
    def start(self, body: dict[str, Any]) -> None: ...
    def begin(self, job_id: uuid.UUID, request_ids: list[str]) -> None: ...
    def status(self, job_id: uuid.UUID) -> AggregationStatus: ...
    def model(self, job_id: uuid.UUID) -> bytes: ...
    def cancel(self, job_id: uuid.UUID) -> None: ...


class EvaluatorGateway(Protocol):
    def health(self) -> dict[str, Any]: ...
    def start(self, body: dict[str, Any], model: bytes) -> None: ...
    def status(self, evaluation_id: uuid.UUID) -> EvaluationStatus: ...


class _ServiceClient:
    def __init__(self, base_url: str, api_key: str, timeout_seconds: float) -> None:
        self._client = httpx.Client(
            base_url=base_url, headers={"X-Service-Key": api_key}, timeout=timeout_seconds
        )

    def _call(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = self._client.request(method, path, **options)
        except httpx.HTTPError as error:
            raise TrainingServiceUnavailable(type(error).__name__) from error
        if response.is_client_error:
            raise TrainingServiceRefused(f"HTTP {response.status_code}: {response.text[:200]}")
        if response.is_error:
            raise TrainingServiceUnavailable(f"HTTP {response.status_code}")
        return response

    def health(self) -> dict[str, Any]:
        return self._call("GET", "/health").json()

    @staticmethod
    def _parse[M: BaseModel](kind: type[M], response: httpx.Response) -> M:
        try:
            return kind.model_validate(response.json())
        except (ValidationError, ValueError) as error:
            raise TrainingServiceUnavailable("Unexpected answer") from error


class HttpAggregationGateway(_ServiceClient):
    def start(self, body: dict[str, Any]) -> None:
        self._call("POST", "/jobs", json=body)

    def begin(self, job_id: uuid.UUID, request_ids: list[str]) -> None:
        self._call("POST", f"/jobs/{job_id}/begin", json={"requestIds": request_ids})

    def status(self, job_id: uuid.UUID) -> AggregationStatus:
        return self._parse(AggregationStatus, self._call("GET", f"/jobs/{job_id}"))

    def model(self, job_id: uuid.UUID) -> bytes:
        return self._call("GET", f"/jobs/{job_id}/model").content

    def cancel(self, job_id: uuid.UUID) -> None:
        self._call("POST", f"/jobs/{job_id}/cancel")


class HttpEvaluatorGateway(_ServiceClient):
    def start(self, body: dict[str, Any], model: bytes) -> None:
        evaluation_id = body["evaluationId"]
        self._call("PUT", f"/evaluations/{evaluation_id}/model", content=model)
        self._call("POST", "/evaluations", json=body)

    def status(self, evaluation_id: uuid.UUID) -> EvaluationStatus:
        return self._parse(EvaluationStatus, self._call("GET", f"/evaluations/{evaluation_id}"))
