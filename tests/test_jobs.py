import jwt
import pytest

from app.integrations.nodes import EpochMetrics, NodeJobStatus
from app.integrations.training import AggregationStatus
from app.worker import loops
from tests.world import World, ok, refused

req = pytest.mark.req
FL = "Federated Learning"


@req("FR-077a", "FR-081", "FR-082", "FR-084", "UI-8")
def test_a_job_runs_from_queue_to_completion(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    created = ok(researcher.post("/jobs", world.c2d_body(request_id)), 201)
    assert (created["state"], created["progress"], created["progressTotal"]) == ("Queued", 0, 3)
    path = f"/jobs/{created['id']}"
    world.work()
    assert ok(researcher.get(path))["state"] == "Running"
    assert "started a Compute-to-Data job" in owner.user.notifications()[0]
    owner.node.statuses[created["id"]] = NodeJobStatus(
        state="Running",
        current_epoch=1,
        metrics=[
            EpochMetrics(
                epoch=1, example_count=50, accuracy=0.5, macro_f1=0.4, loss=1.1, duration_seconds=2
            )
        ],
    )
    world.clock.advance(seconds=9)
    world.work()
    running = ok(researcher.get(path))
    assert running["progress"] == 1 and running["elapsedSeconds"] == pytest.approx(10, abs=0.1)
    assert running["metrics"][0]["macroF1"] == 0.4 and len(running["datasetTitles"]) == 1
    world.finish_c2d(owner, created["id"])
    done = ok(researcher.get(path))
    assert done["state"] == "Completed" and len(done["metrics"]) == 3
    assert [item["state"] for item in done["chain"]] == ["Confirmed", "Confirmed"]
    assert "Completed" in researcher.notifications()[0]


@req("CI-3", "NFR-SEC-002")
def test_the_node_receives_a_signed_order(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"]
    world.work()
    order = owner.node.orders[job_id]
    assert set(order) == {
        "jobId", "requestId", "datasetHandle", "templateId", "hyperparameters", "jobToken",
    }  # fmt: skip
    claims = jwt.decode(order["jobToken"], options={"verify_signature": False})
    assert claims["aud"] == owner.node.agent_id and claims["exp"] - claims["iat"] == 300
    for key in ("jobId", "requestId", "datasetHandle", "templateId", "hyperparameters"):
        assert claims[key] == order[key]


@req("FR-077b")
def test_the_mode_must_match_the_request(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher, FL)
    refused(researcher.post("/jobs", world.c2d_body(request_id)), 422, "mode_mismatch")


@req("FR-079a", "FR-079b", "DC-7")
@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"templateId": "my-own-code"}, "templateId"),
        ({"hyperparameters": {"epochs": 0}}, "hyperparameters.epochs"),
        ({"hyperparameters": {"epochs": 2.5}}, "hyperparameters.epochs"),
        ({"hyperparameters": {"learningRate": 5}}, "hyperparameters.learningRate"),
        ({"hyperparameters": {"batchSize": 100_000}}, "hyperparameters.batchSize"),
        ({"hyperparameters": {"rounds": 3}}, "hyperparameters.rounds"),
    ],
)
def test_template_and_settings_are_limited(world: World, change: dict, field: str) -> None:
    owner, researcher = world.owner(), world.researcher()
    body = world.c2d_body(world.approved(owner, researcher))
    values = body["hyperparameters"] | change.get("hyperparameters", {})
    body |= change | {"hyperparameters": values}
    details = refused(researcher.post("/jobs", body), 422)["details"]
    assert field in [item["field"] for item in details]
    assert world.audit("job-refused")[0]["actorPseudonym"] == researcher.pseudonym


@req("FR-080", "FR-107")
def test_the_blockchain_has_the_last_word(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    decisions = world.chain.decisions
    saved = dict(decisions)
    decisions.clear()
    refused(researcher.post("/jobs", world.c2d_body(request_id)), 403, "not_approved_on_chain")
    decisions.update(saved)
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)), 201)["id"]
    for decision in decisions.values():
        decision["decision"] = "Revoked"
    world.work()
    job = ok(researcher.get(f"/jobs/{job_id}"))
    assert job["state"] == "Failed" and "does not confirm" in job["failureReason"]
    assert owner.node.orders == {}
    assert len(world.audit("job-refused")) == 2


@req("FR-118", "FR-077a", "NFR-SEC-001")
def test_jobs_belong_to_their_researcher(world: World) -> None:
    owner, researcher, other = world.owner(), world.researcher(), world.researcher()
    request_id = world.approved(owner, researcher)
    refused(other.post("/jobs", world.c2d_body(request_id)), 403)
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"]
    for path in (f"/jobs/{job_id}", f"/jobs/{job_id}/results", f"/jobs/{job_id}/results/model"):
        refused(other.get(path), 403)
    refused(other.post(f"/jobs/{job_id}/cancel"), 403)


@req("FR-081", "DC-5")
def test_one_job_per_node_in_arrival_order(world: World) -> None:
    owner, other, researcher = world.owner(), world.owner(), world.researcher()
    requests = [world.approved(o, researcher) for o in (owner, owner, other)]
    jobs = []
    for request_id in requests:
        world.clock.advance(seconds=1)
        jobs.append(ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"])
    world.work()

    def states() -> list[str]:
        return [ok(researcher.get(f"/jobs/{job_id}"))["state"] for job_id in jobs]

    assert states() == ["Running", "Queued", "Running"]
    world.finish_c2d(owner, jobs[0])
    world.work()
    assert states() == ["Completed", "Running", "Running"]


@req("FR-083a", "FR-083b", "FR-086")
def test_cancelling_a_running_job_reaches_the_node(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"]
    world.work()
    owner.node.down = True
    assert ok(researcher.post(f"/jobs/{job_id}/cancel"))["state"] == "Cancelled"
    world.work()
    assert owner.node.cancelled == []
    owner.node.down = False
    world.work()
    world.work()
    assert owner.node.cancelled == [job_id]
    assert world.chain.names()[-1] == "Cancelled"
    refused(researcher.post(f"/jobs/{job_id}/cancel"), 409, "job_ended")


@req("FR-083a")
def test_a_queued_job_can_be_cancelled(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    job_id = ok(researcher.post("/jobs", world.c2d_body(world.approved(owner, researcher))))["id"]
    ok(researcher.post(f"/jobs/{job_id}/cancel"))
    world.work()
    assert owner.node.orders == {} and owner.node.cancelled == []


@req("FR-027c")
def test_a_running_job_may_finish_after_a_withdrawal(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    running = ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"]
    world.work()
    dataset_id = ok(owner.user.get("/datasets"))["items"][0]["id"]
    ok(owner.user.post(f"/datasets/{dataset_id}/withdraw", {}))
    world.work()
    assert owner.node.cancelled == []
    world.finish_c2d(owner, running)
    assert ok(researcher.get(f"/jobs/{running}"))["state"] == "Completed"


@req("FR-086", "FR-115", "NFR-PERF-004")
def test_the_time_limit_is_set_by_an_administrator(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    assert ok(world.admin.get("/admin/settings")) == {"maxRuntimeMinutes": 60}
    for minutes in (9, 241):
        refused(world.admin.put("/admin/settings", {"maxRuntimeMinutes": minutes}), 422)
    for minutes in (10, 240):
        ok(world.admin.put("/admin/settings", {"maxRuntimeMinutes": minutes}))
    ok(world.admin.put("/admin/settings", {"maxRuntimeMinutes": 20}))
    job_id = ok(researcher.post("/jobs", world.c2d_body(world.approved(owner, researcher))))["id"]
    world.work()
    world.clock.advance(minutes=19)
    world.work()
    assert ok(researcher.get(f"/jobs/{job_id}"))["state"] == "Running"
    world.clock.advance(minutes=1)
    world.work()
    job = ok(researcher.get(f"/jobs/{job_id}"))
    assert (job["state"], job["failureReason"]) == ("Failed", "time limit reached")
    assert owner.node.cancelled == [job_id]


@req("NFR-AVL-003", "FR-081")
def test_an_unreachable_node_is_tried_for_ten_minutes(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    job_id = ok(researcher.post("/jobs", world.c2d_body(world.approved(owner, researcher))))["id"]
    owner.node.down = True
    loops.run_jobs(world.container)
    for _ in range(9):
        world.clock.advance(seconds=60)
        loops.run_jobs(world.container)
    assert ok(researcher.get(f"/jobs/{job_id}"))["state"] == "Queued"
    world.clock.advance(seconds=60)
    loops.run_jobs(world.container)
    job = ok(researcher.get(f"/jobs/{job_id}"))
    assert job["state"] == "Failed" and "after 10 minutes" in job["failureReason"]


@req("NFR-AVL-003")
def test_a_node_that_returns_in_time_gets_the_job(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    job_id = ok(researcher.post("/jobs", world.c2d_body(world.approved(owner, researcher))))["id"]
    owner.node.down = True
    loops.run_jobs(world.container)
    owner.node.down = False
    world.clock.advance(seconds=60)
    world.work()
    assert ok(researcher.get(f"/jobs/{job_id}"))["state"] == "Running"


@req("FR-087", "FR-084")
def test_a_refusal_by_the_node_fails_the_job(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    job_id = ok(researcher.post("/jobs", world.c2d_body(world.approved(owner, researcher))))["id"]
    owner.node.refuses = "The template is not installed"
    world.work()
    job = ok(researcher.get(f"/jobs/{job_id}"))
    assert job["state"] == "Failed" and "The template is not installed" in job["failureReason"]
    assert world.chain.names()[-1] == "Failed"


def test_the_owner_hears_about_an_unreadable_dataset(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    job_id = ok(researcher.post("/jobs", world.c2d_body(world.approved(owner, researcher))))["id"]
    world.work()
    owner.node.statuses[job_id] = NodeJobStatus(
        state="Failed", failure_reason="The dataset cannot be read", dataset_unavailable=True
    )
    world.work()
    assert "could not be read on your node" in owner.user.notifications()[0]


@req("FR-078", "DC-6")
def test_fl_needs_three_nodes_with_the_same_labels(world: World) -> None:
    owners, researcher = [world.owner() for _ in range(3)], world.researcher()
    requests = [world.approved(owner, researcher, FL) for owner in owners]
    same_node = world.approved(owners[0], researcher, FL)
    other_labels = world.owner(labels=["a", "b"])
    odd = world.approved(other_labels, researcher, FL)
    refused(researcher.post("/jobs", world.fl_body(requests[:2])), 422)
    refused(researcher.post("/jobs", world.fl_body([requests[0]] * 3)), 422)
    body = [*requests[:2], same_node]
    refused(researcher.post("/jobs", world.fl_body(body)), 422, "same_node")
    message = refused(
        researcher.post("/jobs", world.fl_body([*requests[:2], odd])), 422, "different_labels"
    )["message"]
    assert "different label names" in message
    ok(researcher.post("/jobs", world.fl_body(requests)), 201)


@req("FR-094", "FR-098", "FR-099", "FR-102")
def test_an_fl_job_records_every_round(world: World) -> None:
    owners, researcher, requests, job_id = world.fl_job()
    started = world.aggregation.started[0]
    assert (started["rounds"], started["clients"], started["roundTimeoutSeconds"]) == (2, 3, 300)
    assert sorted(world.aggregation.began[job_id]) == sorted(requests)
    for owner in owners:
        assert owner.node.orders[job_id]["aggregationServer"]
        assert "started a Federated Learning job" in owner.user.notifications()[0]
    world.finish_fl(job_id, requests)
    job = ok(researcher.get(f"/jobs/{job_id}"))
    assert job["state"] == "Completed"
    second = job["metrics"][1]
    assert second["clientCount"] == 2 and len(second["missingDatasets"]) == 1
    assert (second["bytesSent"], second["bytesReceived"]) == (600, 600)
    assert world.chain.names().count("Completed") == 3


@req("FR-095")
def test_fl_continues_only_with_three_accepting_nodes(world: World) -> None:
    owners, researcher = [world.owner() for _ in range(4)], world.researcher()
    requests = [world.approved(owner, researcher, FL) for owner in owners]
    owners[3].node.refuses = "Not approved"
    first = ok(researcher.post("/jobs", world.fl_body(requests)))["id"]
    world.work()
    job = ok(researcher.get(f"/jobs/{first}"))
    assert job["state"] == "Running" and len(world.aggregation.began[first]) == 3
    assert [p["status"] for p in job["participants"]].count("Training") == 3
    ok(researcher.post(f"/jobs/{first}/cancel"))
    world.work()
    owners[2].node.refuses = "Not approved"
    second = ok(researcher.post("/jobs", world.fl_body(requests)))["id"]
    world.work()
    world.work()
    failed = ok(researcher.get(f"/jobs/{second}"))
    assert failed["state"] == "Failed" and "only 2 of 4 nodes" in failed["failureReason"]
    assert second in world.aggregation.cancelled and second in owners[0].node.cancelled


@req("FR-099")
def test_an_fl_failure_names_its_cause(world: World) -> None:
    _, researcher, requests, job_id = world.fl_job()
    reason = f"fewer than 2 nodes returned an update; no answer from {requests[0]}"
    world.aggregation.jobs[job_id] = AggregationStatus(state="Failed", failure_reason=reason)
    world.work()
    job = ok(researcher.get(f"/jobs/{job_id}"))
    title = next(p["datasetTitle"] for p in job["participants"] if p["requestId"] == requests[0])
    assert job["failureReason"].endswith(f"no answer from “{title}”")


@req("NFR-AVL-003", "NFR-REL-005", "FR-094")
def test_a_stopped_aggregation_server_fails_the_job(world: World) -> None:
    owners, researcher, _, job_id = world.fl_job()
    world.aggregation.down = True
    world.work()
    assert ok(researcher.get(f"/jobs/{job_id}"))["state"] == "Running"
    world.clock.advance(minutes=3)
    world.work()
    job = ok(researcher.get(f"/jobs/{job_id}"))
    assert job["state"] == "Failed" and "aggregation server" in job["failureReason"]
    assert all(owner.node.cancelled == [job_id] for owner in owners)


@req("FR-085")
def test_owners_see_jobs_on_their_datasets(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    job_id = ok(researcher.post("/jobs", world.c2d_body(world.approved(owner, researcher))))["id"]
    world.work()
    world.finish_c2d(owner, job_id)
    row = ok(owner.user.get("/jobs/on-datasets"))["items"][0]
    assert row["id"] == job_id and row["researcherPseudonym"] == researcher.pseudonym
    assert row["mode"] == "Compute-to-Data" and row["state"] == "Completed"
    assert row["startedAt"] and row["endedAt"]
    assert ok(world.owner().user.get("/jobs/on-datasets"))["total"] == 0
    refused(owner.user.get(f"/jobs/{job_id}/results"), 403)
