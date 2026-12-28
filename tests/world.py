"""Acts as users in tests, through the real HTTP interface."""

import itertools
from dataclasses import dataclass
from typing import Any

import numpy as np
from fastapi.testclient import TestClient
from httpx import Response

from app.core.clock import ManualClock
from app.core.context import Container
from app.core.sealing import seal
from app.core.states import ChainState
from app.integrations.nodes import EpochMetrics, NodeJobStatus
from app.integrations.training import AggregationStatus, RoundMetrics
from app.modules.own_models.design import ModelDesign, arrays_of, follow, output_arrays
from app.modules.own_models.package import Package, write
from app.worker import loops
from tests.fakes import (
    LABELS,
    RESULT,
    FakeAggregation,
    FakeChain,
    FakeEvaluator,
    FakeNode,
    FakeNodes,
)

# Words of a design that must never reach anyone except its researcher
DESIGN = {
    "text": {"method": "letter-groups", "entries": 4321, "length": 321},
    "layers": [
        {"type": "embedding", "size": 24},
        {"type": "pooling", "method": "average"},
        {"type": "dense", "units": 77},
        {"type": "activation", "function": "gelu"},
    ],
}
PASSWORD = "correct-horse-1"
USE = "We will train a small classifier to compare sampling methods for a course report. " * 2
REASON = "This reason is long enough to be accepted."
_numbers = itertools.count(1)


def ok(response: Response, status: int | None = None) -> Any:
    assert response.is_success, response.text
    if status:
        assert response.status_code == status, response.text
    return response.json()


def refused(response: Response, status: int, code: str | None = None) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"code", "message", "details", "correlationId"}
    if code:
        assert body["code"] == code, body
    return body


@dataclass
class User:
    """A signed-in person. Requests carry the session's CSRF token."""

    client: TestClient
    pseudonym: str
    full_name: str
    email: str
    csrf: str = ""

    def get(self, path: str, **options: Any) -> Response:
        return self.client.get(f"/api{path}", **options)

    def post(self, path: str, json: Any = None, **options: Any) -> Response:
        headers = {"X-CSRF-Token": self.csrf}
        return self.client.post(f"/api{path}", json=json, headers=headers, **options)

    def put(self, path: str, json: Any) -> Response:
        return self.client.put(f"/api{path}", json=json, headers={"X-CSRF-Token": self.csrf})

    def sign_in(self, password: str = PASSWORD) -> Response:
        body = {"email": self.email, "password": password}
        response = self.client.post("/api/auth/sign-in", json=body)
        if response.is_success:
            self.csrf = response.json()["csrfToken"]
        return response

    def notifications(self) -> list[str]:
        return [item["message"] for item in ok(self.get("/notifications"))["items"]]


class World:
    def __init__(self, app: Any, container: Container, admin: tuple[str, str]) -> None:
        self.app = app
        self.container = container
        self.admin = self._signed_in(*admin, "Root Administrator")

    # Typed access to the stand-ins

    @property
    def clock(self) -> ManualClock:
        return self.container.clock  # type: ignore[return-value]

    @property
    def chain(self) -> FakeChain:
        return self.container.chain  # type: ignore[return-value]

    @property
    def nodes(self) -> FakeNodes:
        return self.container.nodes  # type: ignore[return-value]

    @property
    def aggregation(self) -> FakeAggregation:
        return self.container.aggregation  # type: ignore[return-value]

    @property
    def evaluator(self) -> FakeEvaluator:
        return self.container.evaluator  # type: ignore[return-value]

    # People

    def visitor(self) -> TestClient:
        return TestClient(self.app, raise_server_exceptions=False)

    def _signed_in(self, email: str, pseudonym: str, name: str) -> User:
        user = User(self.visitor(), pseudonym, name, email)
        ok(user.sign_in())
        return user

    def person(self, role: str, institution: str = "Secret Institute of Testing") -> User:
        number = next(_numbers)
        name, email = f"Realname Person{number}", f"person{number}@private.example"
        body = {
            "fullName": name,
            "email": email,
            "password": PASSWORD,
            "role": role,
            "institution": institution,
        }
        made = ok(self.visitor().post("/api/auth/register", json=body), 201)
        return self._signed_in(email, made["pseudonym"], name)

    def researcher(self) -> User:
        return self.person("Researcher")

    def owner(self, **node: Any) -> "Owner":
        user = self.person("Dataset Owner")
        number = next(_numbers)
        url = f"http://node-{number}:7001"
        fake = self.nodes.add(url, "news.csv", "extra.csv", **node)
        body = {
            "name": f"Node {number}",
            "baseUrl": url,
            "apiKey": "node-secret-key-000",
            "ownerPseudonym": user.pseudonym,
        }
        node_id = ok(self.admin.post("/admin/nodes", body), 201)["id"]
        return Owner(self, user, node_id, fake)

    # The worker

    def work(self) -> None:
        """One pass of every background task that a user's action can depend on."""
        self.clock.advance(seconds=1)
        loops.send_transactions(self.container)
        loops.run_jobs(self.container)
        loops.send_transactions(self.container)

    # Whole flows

    def approved(
        self,
        owner: "Owner",
        researcher: User,
        mode: str = "Compute-to-Data",
        days: int = 30,
        model: dict[str, Any] | None = None,
    ) -> str:
        """A confirmed approval on a new dataset of the owner. Returns the request ID."""
        dataset_id = owner.active_dataset()
        body = self.request_body(researcher, dataset_id, mode, days)
        decision: dict[str, Any] = {"decision": "Approve"}
        if model:
            body["modelId"], decision["allowModel"] = model["id"], True
        request_id = ok(researcher.post("/requests", body))["id"]
        ok(owner.user.post(f"/requests/incoming/{request_id}/decision", decision))
        self.work()
        return request_id

    @staticmethod
    def request_body(
        researcher: User, dataset_id: str, mode: str = "Compute-to-Data", days: int = 30
    ) -> dict[str, Any]:
        dataset = ok(researcher.get(f"/catalog/{dataset_id}"))
        return {
            "datasetId": dataset_id,
            "intendedUse": USE,
            "category": "Staff research",
            "trainingMode": mode,
            "requestedDays": days,
            "acceptLicense": True,
            "licenseReference": dataset["license"]["licenseReference"],
        }

    @staticmethod
    def model_body(**changes: Any) -> dict[str, Any]:
        number = next(_numbers)
        return {
            "name": f"Topic model {number}",
            "purpose": "Compares two ways to find the topic of a short news text.",
            "design": DESIGN,
        } | changes

    def own_model(self, researcher: User, **changes: Any) -> dict[str, Any]:
        """A saved design of the researcher."""
        return ok(researcher.post("/models", self.model_body(**changes)), 201)

    def own_body(self, request_id: str, model: dict[str, Any], **values: float) -> dict[str, Any]:
        body = self.c2d_body(request_id, **values)
        return body | {"templateId": "own-design", "modelId": model["id"]}

    @staticmethod
    def trained() -> bytes:
        """The result file of the own model, as a node writes it."""
        design = ModelDesign.model_validate(DESIGN)
        stages, _ = follow(design)
        shapes = arrays_of(stages) | output_arrays(stages, len(LABELS))
        weights = {name: np.full(shape, 0.5, np.float32) for name, shape in shapes.items()}
        return write(Package(design, "", weights, LABELS))

    def sealed_result(self, job_id: str, content: bytes) -> bytes:
        return seal(self.container.model_box.results.public, content, job_id)

    @staticmethod
    def c2d_body(request_id: str, **parameters: float) -> dict[str, Any]:
        values = {"epochs": 3, "learningRate": 0.01, "batchSize": 32} | parameters
        return {
            "mode": "Compute-to-Data",
            "requestIds": [request_id],
            "templateId": "text-embedding-bag",
            "hyperparameters": values,
        }

    @staticmethod
    def fl_body(request_ids: list[str], **parameters: float) -> dict[str, Any]:
        values = {"rounds": 2, "localEpochs": 1, "learningRate": 0.01, "batchSize": 32}
        return {
            "mode": "Federated Learning",
            "requestIds": request_ids,
            "templateId": "text-embedding-bag",
            "hyperparameters": values | parameters,
        }

    def finish_c2d(self, owner: "Owner", job_id: str, epochs: int = 3) -> None:
        owner.node.statuses[job_id] = NodeJobStatus(
            state="Completed",
            current_epoch=epochs,
            metrics=[
                EpochMetrics(
                    epoch=n,
                    example_count=50,
                    accuracy=0.6,
                    macro_f1=0.5,
                    loss=1 / n,
                    duration_seconds=1.0,
                )
                for n in range(1, epochs + 1)
            ],
            result=RESULT,
        )
        self.work()

    def fl_job(self) -> tuple[list["Owner"], User, list[str], str]:
        """A Running FL job over three owners."""
        owners, researcher = [self.owner() for _ in range(3)], self.researcher()
        requests = [self.approved(owner, researcher, "Federated Learning") for owner in owners]
        job_id = ok(researcher.post("/jobs", self.fl_body(requests)), 201)["id"]
        self.work()
        return owners, researcher, requests, job_id

    def finish_fl(self, job_id: str, requests: list[str]) -> None:
        self.aggregation.jobs[job_id] = AggregationStatus(
            state="Completed",
            current_round=2,
            metrics=[self.round(1, requests), self.round(2, requests[:2])],
            result=RESULT | {"communicationBytes": 2400},
        )
        self.work()

    @staticmethod
    def round(number: int, requests: list[str]) -> RoundMetrics:
        return RoundMetrics(
            round=number,
            responding_requests=requests,
            example_count=150,
            accuracy=0.7,
            macro_f1=0.65,
            loss=0.8,
            duration_seconds=2.0,
            bytes_sent=600,
            bytes_received=600,
        )

    def chain_records(self, state: ChainState | None = None) -> list[dict[str, Any]]:
        query = f"?state={state}" if state else ""
        return ok(self.admin.get(f"/admin/blockchain-records{query}"))["items"]

    def audit(self, action: str) -> list[dict[str, Any]]:
        return ok(self.admin.get(f"/admin/audit?action={action}"))["items"]


@dataclass
class Owner:
    world: World
    user: User
    node_id: str
    node: FakeNode

    def form(self, **changes: Any) -> dict[str, Any]:
        number = next(_numbers)
        licenses = ok(self.user.get("/licenses"))
        return {
            "nodeId": self.node_id,
            "datasetHandle": "news.csv",
            "title": f"የአማርኛ ዜና Amharic news {number}",
            "description": f"Amharic news articles sorted by topic, for classification. {number}.",
            "languages": ["Amharic"],
            "subjectCode": "news-media",
            "provenanceNotes": "Collected from public news sites from 2019 to 2021 and cleaned.",
            "declaredOwnerName": f"Hidden Declared Lab {number}",
            "licenseTemplateId": licenses[0]["id"],
        } | changes

    def edit_form(self, form: dict[str, Any], **changes: Any) -> dict[str, Any]:
        kept = {key: value for key, value in form.items() if key != "nodeId"}
        return kept | {"versionNote": "Improved the description."} | changes

    def active_dataset(self, **changes: Any) -> str:
        dataset_id = ok(self.user.post("/datasets", self.form(**changes)), 202)["id"]
        self.world.work()
        assert ok(self.user.get(f"/datasets/{dataset_id}"))["state"] == "Active"
        return dataset_id
