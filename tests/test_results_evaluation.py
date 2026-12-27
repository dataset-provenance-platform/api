import csv
import hashlib
import io

import pytest

from app.integrations.training import EvaluationStatus
from app.worker import loops
from tests.fakes import MODEL
from tests.world import World, ok, refused

req = pytest.mark.req


def table(response) -> list[dict[str, str]]:
    assert response.is_success, response.text
    assert response.headers["content-type"].startswith("text/csv")
    return list(csv.DictReader(io.StringIO(response.text.lstrip("\ufeff"))))


@req("FR-101", "FR-102", "FR-103a", "FR-103b", "FR-104", "NFR-SEC-008")
def test_results_can_be_downloaded_and_checked(world: World) -> None:
    owners, researcher, requests, job_id = world.fl_job()
    path = f"/jobs/{job_id}/results"
    refused(researcher.get(path), 409, "job_not_completed")
    world.finish_fl(job_id, requests)
    shown = ok(researcher.get(path))
    assert (shown["accuracy"], shown["macroF1"]) == (0.81, 0.79)
    assert shown["safeguards"] == "None" and shown["communicationBytes"] == 2400
    assert len(shown["licenses"]) == 3 and shown["licenses"][0]["license"]["conditions"]
    model = researcher.get(f"{path}/model")
    assert model.content == MODEL
    assert hashlib.sha256(model.content).hexdigest() == shown["resultHash"]
    completed = [a for e, a in world.chain.events if a.get("eventType") == "Completed"]
    assert {a["resultHash"] for a in completed} == {shown["resultHash"]}

    metrics = researcher.get(f"{path}/metrics")
    assert "attachment" in metrics.headers["content-disposition"]
    body = metrics.json()
    assert len(body["metrics"]) == 2 and len(body["datasets"]) == 3
    assert body["datasets"][0]["attribution"]
    for action in ("model-download", "metrics-download"):
        entry = world.audit(action)[0]
        assert entry["target"] == job_id and entry["actorPseudonym"] == researcher.pseudonym


@req("FR-105", "FR-106")
def test_a_baseline_is_compared_with_the_fl_job(world: World) -> None:
    _, researcher, requests, job_id = world.fl_job()
    refused(world.admin.post("/admin/evaluations", {"jobId": job_id}), 409, "job_not_comparable")
    world.finish_fl(job_id, requests)
    assert [j["id"] for j in ok(world.admin.get("/admin/evaluations/candidates"))] == [job_id]
    refused(researcher.post("/admin/evaluations", {"jobId": job_id}), 403)
    evaluation = ok(world.admin.post("/admin/evaluations", {"jobId": job_id}), 201)
    refused(world.admin.post("/admin/evaluations", {"jobId": job_id}), 409)
    export = f"/admin/evaluations/{evaluation['id']}/export"
    refused(world.admin.get(export), 409, "evaluation_not_completed")

    loops.run_evaluations(world.container)
    body, model = world.evaluator.started[0]
    assert body["hyperparameters"]["rounds"] == 2 and model == MODEL
    assert body["trainingExamples"] == 200
    world.evaluator.outcome = EvaluationStatus(
        state="Completed",
        result={
            "federated": {"accuracy": 0.8, "macroF1": 0.78},
            "baseline": {
                "accuracy": 0.85,
                "macroF1": 0.84,
                "trainingSeconds": 30.0,
                "communicationBytes": 90_000,
            },
            "testExamples": 376,
            "trainingExamples": 600,
            "dataset": "Synthetic",
        },
    )
    loops.run_evaluations(world.container)
    rows = table(world.admin.get(export))
    assert [row["approach"] for row in rows] == ["Federated Learning", "Centralized baseline"]
    assert rows[0]["communication_volume_bytes"] == "2400" and rows[1]["accuracy"] == "0.85"
    assert rows[0]["test_examples"] == "376"


@req("FR-105")
def test_a_failed_baseline_gives_its_reason(world: World) -> None:
    _, _, requests, job_id = world.fl_job()
    world.finish_fl(job_id, requests)
    ok(world.admin.post("/admin/evaluations", {"jobId": job_id}))
    world.evaluator.down = True
    loops.run_evaluations(world.container)
    world.clock.advance(minutes=11)
    loops.run_evaluations(world.container)
    ok(world.admin.sign_in())
    shown = ok(world.admin.get("/admin/evaluations"))["items"][0]
    assert shown["state"] == "Failed" and "did not respond" in shown["failureReason"]


@req("FR-107", "NFR-PERF-005", "NFR-PORT-003")
def test_the_report_exports(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    refused(researcher.post("/jobs", world.c2d_body(request_id) | {"templateId": "none"}), 422)
    counts = {
        r["outcome"]: r["request_count"] for r in table(world.admin.get("/admin/exports/requests"))
    }
    assert counts["Approved"] == "1" and counts["Rejected"] == "0"
    attempts = table(world.admin.get("/admin/exports/refused-jobs"))
    assert attempts[0]["researcher_pseudonym"] == researcher.pseudonym and attempts[0]["reason"]
    sent = table(world.admin.get("/admin/exports/transactions"))
    assert len(sent) == 2
    assert float(sent[0]["confirmation_time_seconds"]) >= 0 and sent[0]["gas_used"] == "50000"
    assert len(world.audit("data-export")) == 3
