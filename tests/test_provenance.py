import pytest

from app.worker import loops
from tests.world import World, ok, refused

req = pytest.mark.req


@req("FR-068", "FR-069a", "FR-069b", "FR-071", "FR-084")
def test_the_owner_sees_every_event_with_its_receipt(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"]
    world.work()
    world.finish_c2d(owner, job_id)
    dataset_id = ok(owner.user.get("/datasets"))["items"][0]["id"]
    timeline = ok(owner.user.get(f"/provenance/{dataset_id}"))
    assert [item["label"] for item in timeline["items"]] == [
        "Training job: Completed",
        "Training job: Started",
        "Access request: Approved",
        "Dataset registered",
    ]
    for item in timeline["items"]:
        assert item["transactionHash"] and item["blockNumber"] and item["recordedAt"]
    result_hash = ok(researcher.get(f"/jobs/{job_id}/results"))["resultHash"]
    assert timeline["items"][0]["resultHash"] == result_hash
    assert all(record["gasUsed"] for record in world.chain_records())


@req("FR-072", "NFR-SEC-002")
def test_a_researcher_sees_only_their_own_part(world: World) -> None:
    owner, first, second = world.owner(), world.researcher(), world.researcher()
    world.approved(owner, first)
    dataset_id = ok(owner.user.get("/datasets"))["items"][0]["id"]

    def labels(person):
        return [i["label"] for i in ok(person.get(f"/provenance/{dataset_id}"))["items"]]

    assert labels(first) == ["Access request: Approved", "Dataset registered"]
    assert labels(second) == ["Dataset registered"]
    ok(owner.user.post(f"/datasets/{dataset_id}/withdraw", {}))
    world.work()
    assert labels(first) == ["Access request: Closed", "Access request: Approved"]
    refused(second.get(f"/provenance/{dataset_id}"), 410)
    refused(world.owner().user.get(f"/provenance/{dataset_id}"), 410)


@req("FR-073", "FR-074")
def test_verify_compares_stored_data_with_the_chain(world: World) -> None:
    owner = world.owner()
    dataset_id = owner.active_dataset()
    path = f"/provenance/{dataset_id}/verify"
    verified = ok(world.researcher().post(path))
    assert verified["outcome"] == "Verified" and verified["computed"] == verified["onChain"]
    next(iter(world.chain.datasets.values()))["fingerprint"] = "0" * 64
    changed = ok(owner.user.post(path))
    assert changed["outcome"] == "Mismatch"
    assert changed["onChain"]["fingerprint"] == "0" * 64 != changed["computed"]["fingerprint"]
    assert world.audit("verification-mismatch")[0]["target"] == dataset_id
    assert "mismatch" in world.admin.notifications()[0]
    world.chain.down = True
    body = refused(owner.user.post(path), 502)
    assert body["message"] == "Verification unavailable, try again later"


@req("FR-070", "NFR-REL-001")
def test_three_retries_after_two_four_and_eight_seconds(world: World) -> None:
    owner = world.owner()
    world.chain.down = True
    ok(owner.user.post("/datasets", owner.form()), 202)

    def attempt(seconds: float) -> tuple[int, str]:
        world.clock.advance(seconds=seconds)
        loops.send_transactions(world.container)
        record = world.chain_records()[0]
        return record["retryCount"], record["state"]

    assert attempt(0) == (1, "Pending")
    assert attempt(1.9) == (1, "Pending")
    assert attempt(0.1) == (2, "Pending")
    assert attempt(4) == (3, "Pending")
    assert attempt(7.9) == (3, "Pending")
    assert attempt(0.1) == (3, "Failed")
    assert "blockchain transaction failed" in world.admin.notifications()[0]
    assert world.audit("transaction-failed")[0]["outcome"] == "Failed"


@req("FR-070", "FR-075")
def test_administrators_filter_and_retry_records(world: World) -> None:
    owner = world.owner()
    owner.active_dataset()
    confirmed = world.chain_records()[0]
    refused(world.admin.post(f"/admin/blockchain-records/{confirmed['id']}/retry"), 409)
    query = "/admin/blockchain-records?event=registerDataset&state=Confirmed"
    assert ok(world.admin.get(query))["total"] == 1
    assert ok(world.admin.get(f"{query}&dateTo=2001-01-01"))["total"] == 0
    today = world.clock.now().date()
    assert ok(world.admin.get(f"{query}&dateFrom={today}&dateTo={today}"))["total"] == 1
    refused(owner.user.get("/admin/blockchain-records"), 403)


@req("NFR-REL-001", "FR-069a")
def test_a_transaction_is_never_written_twice(world: World) -> None:
    """The worker stops after sending and before it stores the receipt."""
    owner = world.owner()
    ok(owner.user.post("/datasets", owner.form()), 202)
    container = world.container
    with container.context() as context:
        record_id = context.services.outbox.due()[0]
    with container.context() as context:
        assert context.services.outbox.prepare(record_id)
    with pytest.raises(RuntimeError), container.context() as context:
        context.services.outbox.submit(record_id)
        raise RuntimeError("the worker was stopped")
    assert world.chain.sends == 1 and world.chain_records()[0]["state"] == "Pending"
    world.work()
    assert world.chain.sends == 1 and len(world.chain.events) == 1
    assert world.chain_records()[0]["state"] == "Confirmed"


@req("FR-069a")
def test_waiting_for_a_block_is_not_a_failure(world: World) -> None:
    owner = world.owner()
    world.chain.mining = False
    ok(owner.user.post("/datasets", owner.form()), 202)
    for _ in range(6):
        world.clock.advance(seconds=30)
        loops.send_transactions(world.container)
    record = world.chain_records()[0]
    assert (record["state"], record["retryCount"]) == ("Pending", 0)
    world.chain.mining = True
    world.clock.advance(seconds=30)
    world.work()
    assert world.chain_records()[0]["state"] == "Confirmed"


@req("NFR-AVL-002", "NFR-REL-004", "SI-3")
def test_the_catalog_works_while_the_blockchain_is_down(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    dataset_id = owner.active_dataset()
    world.chain.down = True
    ok(researcher.get("/catalog"))
    ok(researcher.get(f"/catalog/{dataset_id}"))
    ok(researcher.get(f"/provenance/{dataset_id}"))
    ok(researcher.post("/requests", world.request_body(researcher, dataset_id)), 201)


@req("INV-09")
def test_records_are_compared_with_the_chain(world: World) -> None:
    world.owner().active_dataset()
    assert ok(world.admin.post("/admin/blockchain-check"))["consistent"] is True
    world.chain.receipts["0xunknown"] = next(iter(world.chain.receipts.values()))
    report = ok(world.admin.post("/admin/blockchain-check"))
    assert report["consistent"] is False and report["unknownToPlatform"] == ["0xunknown"]


@req("DC-3", "DC-8", "FR-014", "INV-01", "INV-05")
def test_the_chain_holds_only_hashes_ids_and_times(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"]
    world.work()
    world.finish_c2d(owner, job_id)
    allowed = {
        "datasetId", "fingerprint", "licenseRef", "ownerRef", "versionNo", "status", "requestId",
        "researcherRef", "decision", "expiresAt", "jobId", "eventType", "resultHash",
    }  # fmt: skip
    text = str(world.chain.events)
    assert {key for _, arguments in world.chain.events for key in arguments} <= allowed
    for person in (owner.user, researcher):
        for value in (person.pseudonym, person.full_name, person.email):
            assert value not in text
