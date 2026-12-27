"""The backend against the real contract on a local chain (SI-3, FR-068 to FR-073)."""

import os
import socket
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from app.core.context import Container
from app.integrations.chain import ChainUnavailable, Web3Chain
from app.worker import loops
from tests.world import World, ok, refused

CONTRACTS = Path(__file__).parents[2] / "contracts"
HARDHAT = CONTRACTS / "node_modules/.bin/hardhat"
PRIVATE_KEY = "0x" + "11" * 32

pytestmark = [
    pytest.mark.chain,
    pytest.mark.skipif(not HARDHAT.exists(), reason="the contracts repository is not installed"),
]


@dataclass
class LocalChain:
    folder: Path
    port: int
    process: subprocess.Popen[bytes] | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _environment(self) -> dict[str, str]:
        return os.environ | {
            "PLATFORM_PRIVATE_KEY": PRIVATE_KEY,
            "CHAIN_DATA_DIR": str(self.folder),
            "CONTRACT_ADDRESS_FILE": str(self.folder / "address"),
            "CHAIN_PORT": str(self.port),
            "CHAIN_RPC_URL": self.url,
        }

    def _command(self, script: str) -> list[str]:
        return [str(HARDHAT), "run", "--no-compile", f"scripts/{script}.ts"]

    def start(self) -> None:
        self.process = subprocess.Popen(
            self._command("chain"), cwd=CONTRACTS, env=self._environment()
        )
        for _ in range(120):
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.25)
        raise TimeoutError("The local chain did not start")

    def stop(self) -> None:
        assert self.process is not None
        self.process.terminate()
        self.process.wait(20)

    def deploy(self) -> str:
        subprocess.run(
            self._command("deploy"), cwd=CONTRACTS, env=self._environment(), check=True, timeout=60
        )
        return (self.folder / "address").read_text()


@pytest.fixture
def chain(tmp_path: Path, container: Container) -> Iterator[LocalChain]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    local = LocalChain(tmp_path / "chain", port)
    local.start()
    try:
        container.chain = Web3Chain(local.url, 31337, local.deploy(), PRIVATE_KEY)
        yield local
    finally:
        local.stop()


@pytest.mark.req(
    "SI-3", "FR-068", "FR-069b", "FR-073", "FR-080", "CI-2", "SI-2", "NFR-AVL-003", "NFR-PORT-004"
)
def test_the_whole_story_on_the_real_contract(chain: LocalChain, world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    form = owner.form()
    request_id = world.approved(owner, researcher)
    dataset_id = ok(owner.user.get("/datasets"))["items"][0]["id"]
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)), 201)["id"]
    world.work()
    world.finish_c2d(owner, job_id)

    records = world.chain_records()
    assert [r["state"] for r in records] == ["Confirmed"] * 4
    assert all(r["gasUsed"] > 21_000 and r["blockNumber"] for r in records)
    assert ok(owner.user.post(f"/provenance/{dataset_id}/verify"))["outcome"] == "Verified"
    assert ok(world.admin.post("/admin/blockchain-check"))["consistent"] is True

    # The chain stops: reading works, writing waits. Then it returns with the same history.
    chain.stop()
    with pytest.raises(ChainUnavailable):
        world.container.chain.status()
    ok(researcher.get("/catalog"))
    second = ok(owner.user.post("/datasets", form), 202)["id"]
    loops.send_transactions(world.container)
    assert world.chain_records()[0]["retryCount"] == 1
    chain.start()
    world.clock.advance(seconds=2)
    world.work()
    assert ok(owner.user.get(f"/datasets/{second}"))["state"] == "Active"
    assert ok(world.admin.post("/admin/blockchain-check"))["consistent"] is True

    ok(owner.user.post(f"/datasets/{dataset_id}/withdraw", {}))
    world.work()
    assert ok(owner.user.get("/datasets"))["total"] == 2
    refused(researcher.post("/jobs", world.c2d_body(request_id)), 409, "request_not_usable")


@pytest.mark.req("FR-034b")
def test_the_contract_refuses_a_fingerprint_it_already_holds(
    chain: LocalChain, world: World
) -> None:
    owner = world.owner()
    first = owner.form()
    owner.active_dataset(**first)
    container = world.container
    with container.context() as context:
        from app.modules.datasets.models import Dataset

        dataset = context.session.query(Dataset).one()
        version = context.services.datasets.current_version(dataset)
        used = version.fingerprint
    saved = ok(owner.user.post("/datasets", owner.form(datasetHandle="extra.csv")), 202)
    with container.context() as context:
        from app.modules.provenance.models import BlockchainRecord

        record = (
            context.session.query(BlockchainRecord)
            .filter(BlockchainRecord.dataset_id == saved["id"])
            .one()
        )
        record.arguments = record.arguments | {"fingerprint": used}
    world.work()
    refused(owner.user.get(f"/datasets/{saved['id']}"), 404)
    assert "An identical dataset is already registered." in owner.user.notifications()[0]
