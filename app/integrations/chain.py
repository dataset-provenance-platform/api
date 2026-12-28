"""Access to the platform's smart contracts."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import requests
from eth_account import Account
from web3 import HTTPProvider, Web3
from web3.contract import Contract
from web3.exceptions import (
    ContractCustomError,
    ContractLogicError,
    TransactionNotFound,
    Web3Exception,
)

from app.core.states import ChainEvent


def _abi(name: str) -> list[dict[str, Any]]:
    return json.loads((Path(__file__).parent / f"{name}.abi.json").read_text())


REGISTRY_ABI, MODELS_ABI = _abi("provenance_registry"), _abi("model_approvals")

DATASET_STATUS = {"Active": 1, "Withdrawn": 2}
DECISION = {"Approved": 1, "Rejected": 2, "Revoked": 3, "Closed": 4}
MODEL_DECISION = {"Approved": 1, "Rejected": 2}
JOB_EVENT = {"Started": 1, "Completed": 2, "Failed": 3, "Cancelled": 4}
_STATUS_NAMES = {number: name for name, number in DATASET_STATUS.items()}
ZERO = "0" * 64


class ChainUnavailable(Exception):
    """The blockchain node cannot be reached or did not answer properly."""


class ContractReverted(Exception):
    """The contract refused a call."""

    def __init__(self, error: str) -> None:
        super().__init__(error)
        self.error = error

    @property
    def is_duplicate(self) -> bool:
        return self.error.startswith("DuplicateFingerprint")


@dataclass(frozen=True)
class SignedTransaction:
    hash: str
    raw: bytes
    nonce: int


@dataclass(frozen=True)
class Receipt:
    succeeded: bool
    block_number: int
    gas_used: int


@dataclass(frozen=True)
class OnChainDataset:
    fingerprint: str
    license_reference: str
    version_no: int
    status: str


@dataclass(frozen=True)
class ChainStatus:
    chain_id: int
    latest_block: int
    contract_address: str


class ChainGateway(Protocol):
    def status(self) -> ChainStatus: ...
    def sign(self, event: ChainEvent, arguments: dict[str, Any]) -> SignedTransaction: ...
    def send(self, raw: bytes) -> None: ...
    def receipt(self, transaction_hash: str) -> Receipt | None: ...
    def next_nonce(self) -> int: ...
    def is_approved(self, request_id: str) -> bool: ...
    def is_model_approved(self, request_id: str, model_ref: str) -> bool: ...
    def fingerprint_exists(self, fingerprint: str) -> bool: ...
    def get_dataset(self, dataset_id: str) -> OnChainDataset | None: ...
    def event_transactions(self) -> set[str]: ...


def _b32(value: str) -> bytes:
    return bytes.fromhex(value)


def contract_arguments(event: ChainEvent, a: dict[str, Any]) -> list[Any]:
    """Turn the stored JSON arguments into the values of Table 3.4."""
    match event:
        case ChainEvent.REGISTER_DATASET:
            return [_b32(a[k]) for k in ("datasetId", "fingerprint", "licenseRef", "ownerRef")]
        case ChainEvent.RECORD_VERSION:
            hashes = [_b32(a[k]) for k in ("datasetId", "fingerprint", "licenseRef")]
            return [*hashes, a["versionNo"]]
        case ChainEvent.SET_DATASET_STATUS:
            return [_b32(a["datasetId"]), DATASET_STATUS[a["status"]]]
        case ChainEvent.RECORD_DECISION:
            hashes = [_b32(a[k]) for k in ("requestId", "datasetId", "researcherRef")]
            return [*hashes, DECISION[a["decision"]], _b32(a["licenseRef"]), a["expiresAt"]]
        case ChainEvent.RECORD_JOB_EVENT:
            hashes = [_b32(a[k]) for k in ("jobId", "requestId")]
            return [*hashes, JOB_EVENT[a["eventType"]], _b32(a.get("resultHash") or ZERO)]
        case ChainEvent.RECORD_MODEL_DECISION:
            hashes = [_b32(a[k]) for k in ("requestId", "modelRef")]
            return [*hashes, MODEL_DECISION[a["decision"]]]


def _is_error(entry: dict[str, Any]) -> bool:
    return entry["type"] == "error"


def _selector(entry: dict[str, Any]) -> str:
    """The first four bytes that identify a custom error in revert data."""
    signature = f"{entry['name']}({','.join(item['type'] for item in entry['inputs'])})"
    return Web3.keccak(text=signature)[:4].hex()


class Web3Chain:
    def __init__(
        self, rpc_url: str, chain_id: int, address: str, private_key: str, model_address: str = ""
    ) -> None:
        provider = HTTPProvider(
            rpc_url, request_kwargs={"timeout": 5}, exception_retry_configuration=None
        )
        self._web3 = Web3(provider)
        self._chain_id = chain_id
        self._account = Account.from_key(private_key)
        self._address = Web3.to_checksum_address(address)
        self._contract = self._web3.eth.contract(address=self._address, abi=REGISTRY_ABI)
        self._models = (
            self._web3.eth.contract(address=Web3.to_checksum_address(model_address), abi=MODELS_ABI)
            if model_address
            else None
        )
        self._error_names = {
            _selector(entry): entry["name"]
            for entry in [*REGISTRY_ABI, *MODELS_ABI]
            if _is_error(entry)
        }

    @property
    def _model_contract(self) -> Contract:
        if self._models is None:
            raise ChainUnavailable("The contract for researchers' models is not deployed")
        return self._models

    @contextmanager
    def _translate(self) -> Iterator[None]:
        try:
            yield
        except ContractCustomError as error:
            raise ContractReverted(self._error_name(str(error.data or error.message))) from error
        except ContractLogicError as error:
            raise ContractReverted(error.message or "Reverted") from error
        except (requests.RequestException, Web3Exception, OSError) as error:
            raise ChainUnavailable(type(error).__name__) from error

    def _error_name(self, data: str) -> str:
        return self._error_names.get(data.removeprefix("0x")[:8], "Reverted")

    def status(self) -> ChainStatus:
        with self._translate():
            chain_id = self._web3.eth.chain_id
            if chain_id != self._chain_id:
                raise ChainUnavailable(f"Unexpected chain ID {chain_id}")
            if not self._web3.eth.get_code(self._address):
                raise ChainUnavailable("The contract is not deployed at the configured address")
            return ChainStatus(chain_id, self._web3.eth.block_number, self._address)

    def next_nonce(self) -> int:
        with self._translate():
            return self._web3.eth.get_transaction_count(self._account.address, "pending")

    def sign(self, event: ChainEvent, arguments: dict[str, Any]) -> SignedTransaction:
        with self._translate():
            is_model = event is ChainEvent.RECORD_MODEL_DECISION
            contract = self._model_contract if is_model else self._contract
            call = contract.functions[event.value](*contract_arguments(event, arguments))
            sender = {"from": self._account.address}
            # Estimating runs the call first, so a revert is found before anything is sent.
            gas = call.estimate_gas(sender)
            nonce = self._web3.eth.get_transaction_count(self._account.address, "pending")
            transaction = call.build_transaction(
                sender | {"nonce": nonce, "chainId": self._chain_id, "gas": gas * 12 // 10}
            )
            signed = self._account.sign_transaction(transaction)
            return SignedTransaction(signed.hash.to_0x_hex(), bytes(signed.raw_transaction), nonce)

    def send(self, raw: bytes) -> None:
        with self._translate():
            self._web3.eth.send_raw_transaction(raw)

    def receipt(self, transaction_hash: str) -> Receipt | None:
        with self._translate():
            try:
                found = self._web3.eth.get_transaction_receipt(transaction_hash)
            except TransactionNotFound:
                return None
            return Receipt(found["status"] == 1, found["blockNumber"], found["gasUsed"])

    def is_approved(self, request_id: str) -> bool:
        with self._translate():
            return self._contract.functions.isApproved(_b32(request_id)).call()

    def is_model_approved(self, request_id: str, model_ref: str) -> bool:
        with self._translate():
            values = (_b32(request_id), _b32(model_ref))
            return self._model_contract.functions.isModelApproved(*values).call()

    def fingerprint_exists(self, fingerprint: str) -> bool:
        with self._translate():
            return self._contract.functions.fingerprintExists(_b32(fingerprint)).call()

    def get_dataset(self, dataset_id: str) -> OnChainDataset | None:
        with self._translate():
            try:
                values = self._contract.functions.getDataset(_b32(dataset_id)).call()
            except ContractCustomError as error:
                if self._error_name(str(error.data or error.message)) == "UnknownDataset":
                    return None
                raise
        fingerprint, license_reference, version_no, status = values
        return OnChainDataset(
            fingerprint.hex(), license_reference.hex(), version_no, _STATUS_NAMES[status]
        )

    def event_transactions(self) -> set[str]:
        """Hashes of every transaction that produced an event of one of the contracts."""
        addresses = [self._address, *([self._models.address] if self._models else [])]
        with self._translate():
            logs = self._web3.eth.get_logs({"address": addresses, "fromBlock": 0})
            return {log["transactionHash"].to_0x_hex() for log in logs}


class UnconfiguredChain:
    """Used until the contract is deployed: every call reports the chain as unavailable."""

    def __getattr__(self, name: str) -> Any:
        def unavailable(*_: Any, **__: Any) -> Any:
            raise ChainUnavailable("No contract address is configured")

        return unavailable
