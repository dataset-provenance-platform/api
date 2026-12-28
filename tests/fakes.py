"""In-memory stand-ins for the blockchain, the nodes and the training services."""

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.core.clock import Clock
from app.core.sealing import ServiceKey
from app.core.states import ChainEvent
from app.integrations.chain import (
    ChainStatus,
    ChainUnavailable,
    ContractReverted,
    OnChainDataset,
    Receipt,
    SignedTransaction,
)
from app.integrations.nodes import (
    DatasetFacts,
    NodeAddress,
    NodeHealth,
    NodeJobMissing,
    NodeJobStatus,
    NodeRefused,
    NodeUnreachable,
)
from app.integrations.training import (
    AggregationStatus,
    EvaluationStatus,
    TrainingServiceUnavailable,
)

LABELS = ["business", "health", "politics", "sports"]
MODEL = b"model-parameters"
RESULT = {
    "accuracy": 0.81,
    "macroF1": 0.79,
    "loss": 0.5,
    "trainingSeconds": 12.5,
    "trainingExamples": 200,
    "validationExamples": 50,
    "splitSeed": 42,
}


class FakeChain:
    """Follows the rules of ProvenanceRegistry.sol and ModelApprovals.sol."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.down = False
        self.mining = True
        self.datasets: dict[str, dict[str, Any]] = {}
        self.fingerprints: dict[str, str] = {}
        self.decisions: dict[str, dict[str, Any]] = {}
        self.models: dict[tuple[str, str], str] = {}
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.receipts: dict[str, Receipt] = {}
        self.nonce = 0
        self.sends = 0

    def _check(self) -> None:
        if self.down:
            raise ChainUnavailable("ConnectionError")

    def _validate(self, event: ChainEvent, a: dict[str, Any]) -> None:
        if event is ChainEvent.REGISTER_DATASET and a["fingerprint"] in self.fingerprints:
            raise ContractReverted("DuplicateFingerprint")
        if event is ChainEvent.RECORD_VERSION:
            if self.fingerprints.get(a["fingerprint"], a["datasetId"]) != a["datasetId"]:
                raise ContractReverted("DuplicateFingerprint")
            if a["versionNo"] != self.datasets[a["datasetId"]]["versionNo"] + 1:
                raise ContractReverted("UnexpectedVersion")
        is_new = event is ChainEvent.REGISTER_DATASET
        if not is_new and "datasetId" in a and a["datasetId"] not in self.datasets:
            raise ContractReverted("UnknownDataset")
        if event is ChainEvent.RECORD_JOB_EVENT and a["requestId"] not in self.decisions:
            raise ContractReverted("UnknownRequest")
        if event is ChainEvent.RECORD_MODEL_DECISION:
            assert set(a) == {"requestId", "modelRef", "decision"}
            if a["decision"] == "Approved" and not self.is_approved(a["requestId"]):
                raise ContractReverted("AccessNotApproved")

    def status(self) -> ChainStatus:
        self._check()
        return ChainStatus(31337, len(self.events), "0x" + "ab" * 20)

    def next_nonce(self) -> int:
        self._check()
        return self.nonce

    def sign(self, event: ChainEvent, arguments: dict[str, Any]) -> SignedTransaction:
        self._check()
        self._validate(event, arguments)
        raw = json.dumps({"event": event, "a": arguments, "nonce": self.nonce}).encode()
        return SignedTransaction("0x" + hashlib.sha256(raw).hexdigest(), raw, self.nonce)

    def send(self, raw: bytes) -> None:
        self._check()
        self.sends += 1
        if not self.mining:
            return
        sent = json.loads(raw)
        event, a = ChainEvent(sent["event"]), sent["a"]
        self._validate(event, a)
        if event in (ChainEvent.REGISTER_DATASET, ChainEvent.RECORD_VERSION):
            self.fingerprints[a["fingerprint"]] = a["datasetId"]
            self.datasets[a["datasetId"]] = {"versionNo": 1, "status": "Active"} | a
        elif event is ChainEvent.SET_DATASET_STATUS:
            self.datasets[a["datasetId"]]["status"] = a["status"]
        elif event is ChainEvent.RECORD_DECISION:
            self.decisions[a["requestId"]] = a
        elif event is ChainEvent.RECORD_MODEL_DECISION:
            self.models[a["requestId"], a["modelRef"]] = a["decision"]
        self.nonce += 1
        self.events.append((event, a))
        transaction_hash = "0x" + hashlib.sha256(raw).hexdigest()
        self.receipts[transaction_hash] = Receipt(True, len(self.events), 50_000)

    def receipt(self, transaction_hash: str) -> Receipt | None:
        self._check()
        return self.receipts.get(transaction_hash)

    def is_approved(self, request_id: str) -> bool:
        self._check()
        decision = self.decisions.get(request_id)
        return bool(
            decision
            and decision["decision"] == "Approved"
            and self.clock.now().timestamp() < decision["expiresAt"]
            and self.datasets[decision["datasetId"]]["status"] == "Active"
        )

    def is_model_approved(self, request_id: str, model_ref: str) -> bool:
        approved = self.is_approved(request_id)
        return approved and self.models.get((request_id, model_ref)) == "Approved"

    def fingerprint_exists(self, fingerprint: str) -> bool:
        self._check()
        return fingerprint in self.fingerprints

    def get_dataset(self, dataset_id: str) -> OnChainDataset | None:
        self._check()
        found = self.datasets.get(dataset_id)
        if not found:
            return None
        return OnChainDataset(
            found["fingerprint"], found["licenseRef"], found["versionNo"], found["status"]
        )

    def event_transactions(self) -> set[str]:
        self._check()
        return set(self.receipts)

    def names(self) -> list[str]:
        """Short names of the recorded events, in order."""
        keys = ("decision", "eventType", "status")
        return [next((a[k] for k in keys if k in a), event) for event, a in self.events]


@dataclass
class FakeNode:
    datasets: dict[str, DatasetFacts]
    agent_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    down: bool = False
    refuses: str | None = None
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)
    statuses: dict[str, NodeJobStatus] = field(default_factory=dict)
    cancelled: list[str] = field(default_factory=list)
    # Encrypts own models for this node, as in the real one
    key: ServiceKey = field(default_factory=ServiceKey)
    results: dict[str, bytes] = field(default_factory=dict)


class FakeNodes:
    def __init__(self) -> None:
        self.by_url: dict[str, FakeNode] = {}

    def add(self, url: str, *handles: str, labels: list[str] | None = None) -> FakeNode:
        node = FakeNode(
            {
                handle: DatasetFacts(
                    handle=handle,
                    file_format="CSV",
                    file_size_bytes=40_000,
                    example_count=250 + index,
                    label_names=labels or LABELS,
                )
                for index, handle in enumerate(handles)
            }
        )
        self.by_url[url] = node
        return node

    def _get(self, address: NodeAddress) -> FakeNode:
        node = self.by_url.get(address.base_url)
        if node is None or node.down:
            raise NodeUnreachable("ConnectError")
        return node

    def health(self, address: NodeAddress) -> NodeHealth:
        node = self._get(address)
        return NodeHealth(
            agent_version="1.0.0",
            node_id=node.agent_id,
            free_disk_bytes=10**9,
            model_key=node.key.public,
        )

    def datasets(self, address: NodeAddress) -> list[DatasetFacts]:
        return list(self._get(address).datasets.values())

    def _start(self, address: NodeAddress, body: dict[str, Any]) -> None:
        node = self._get(address)
        if node.refuses:
            raise NodeRefused(node.refuses)
        node.orders[body["jobId"]] = body
        node.statuses[body["jobId"]] = NodeJobStatus(state="Running")

    start_c2d = _start
    start_fl_client = _start

    def job_status(self, address: NodeAddress, job_id: uuid.UUID) -> NodeJobStatus:
        node = self._get(address)
        if str(job_id) not in node.statuses:
            raise NodeJobMissing("Unknown job")
        return node.statuses[str(job_id)]

    def model(self, address: NodeAddress, job_id: uuid.UUID) -> bytes:
        return self._get(address).results.get(str(job_id), MODEL)

    def cancel(self, address: NodeAddress, job_id: uuid.UUID) -> None:
        self._get(address).cancelled.append(str(job_id))


class FakeAggregation:
    def __init__(self) -> None:
        self.down = False
        self.jobs: dict[str, AggregationStatus] = {}
        self.started: list[dict[str, Any]] = []
        self.began: dict[str, list[str]] = {}
        self.cancelled: list[str] = []
        self.key = ServiceKey()
        self.results: dict[str, bytes] = {}

    def _check(self) -> None:
        if self.down:
            raise TrainingServiceUnavailable("ConnectError")

    def health(self) -> dict[str, Any]:
        self._check()
        return {"version": "1.0.0", "modelKey": self.key.public}

    def start(self, body: dict[str, Any]) -> None:
        self._check()
        self.started.append(body)
        self.jobs[body["jobId"]] = AggregationStatus(state="Running")

    def begin(self, job_id: uuid.UUID, request_ids: list[str]) -> None:
        self._check()
        self.began[str(job_id)] = request_ids

    def status(self, job_id: uuid.UUID) -> AggregationStatus:
        self._check()
        return self.jobs[str(job_id)]

    def model(self, job_id: uuid.UUID) -> bytes:
        return self.results.get(str(job_id), MODEL)

    def cancel(self, job_id: uuid.UUID) -> None:
        self._check()
        self.cancelled.append(str(job_id))


class FakeEvaluator:
    def __init__(self) -> None:
        self.down = False
        self.outcome = EvaluationStatus(state="Running")
        self.started: list[tuple[dict[str, Any], bytes]] = []
        self.key = ServiceKey()

    def health(self) -> dict[str, Any]:
        if self.down:
            raise TrainingServiceUnavailable("ConnectError")
        return {"version": "1.0.0", "modelKey": self.key.public}

    def start(self, body: dict[str, Any], model: bytes) -> None:
        if self.down:
            raise TrainingServiceUnavailable("ConnectError")
        self.started.append((body, model))

    def status(self, evaluation_id: uuid.UUID) -> EvaluationStatus:
        return self.outcome
