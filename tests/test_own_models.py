"""Researchers' own models (docs/own-models.md, OM-01 to OM-21)."""

import io
import json
from base64 import b64decode, b64encode
from pathlib import Path
from typing import Any

import jwt
import numpy as np
import pytest
from sqlalchemy import text

from app.core.sealing import CannotOpen, ServiceKey
from app.integrations.training import EvaluationStatus
from app.modules.own_models.design import ModelDesign
from app.modules.own_models.options import OPTIONS
from app.modules.own_models.package import fingerprint, read
from app.worker import loops
from tests.fakes import LABELS
from tests.world import DESIGN, REASON, Owner, User, World, ok, refused

req = pytest.mark.req
TRAINING = Path(__file__).parents[2] / "federated-learning"
# Parts of the design that only its researcher may see
SECRETS = ("4321", "gelu", '"units"', "embedding")


def npz(**arrays: Any) -> str:
    buffer = io.BytesIO()
    np.savez(buffer, **arrays)
    return b64encode(buffer.getvalue()).decode()


# Shared code


@req("OM-03")
@pytest.mark.skipif(not TRAINING.exists(), reason="the federated-learning repository is not here")
@pytest.mark.parametrize(
    ("mine", "theirs"),
    [
        ("app/modules/own_models/design.py", "training/design.py"),
        ("app/modules/own_models/package.py", "training/package.py"),
        ("app/modules/own_models/pytorch_code.py", "training/pytorch_code.py"),
        ("app/core/sealing.py", "common/sealing.py"),
    ],
)
def test_the_backend_and_the_nodes_follow_the_same_rules(mine: str, theirs: str) -> None:
    assert Path(mine).read_text() == (TRAINING / theirs).read_text()


# Designing


@req("OM-02", "OM-04")
def test_the_options_describe_every_layer_of_the_rules(world: World) -> None:
    options = ok(world.researcher().get("/models/options"))
    schema = ModelDesign.model_json_schema(by_alias=True)
    known = schema["$defs"]
    assert {f"{item['type'].title()}Layer" for item in options["layers"]} == {
        name for name in known if name.endswith("Layer")
    }
    for item in options["layers"]:
        rules = known[f"{item['type'].title()}Layer"]["properties"]
        assert {setting["name"] for setting in item["settings"]} == rules.keys() - {"type"}
    # What the options offer is accepted: every default, and every starting design.
    defaults = [
        {"type": item["type"]} | {part["name"]: part["default"] for part in item["settings"]}
        for item in options["layers"]
    ]
    values = {part["name"]: part["default"] for part in options["textSettings"]}
    ModelDesign.model_validate({"text": values, "layers": defaults})
    assert len(OPTIONS.starting_designs) >= 3
    researcher = world.researcher()
    for start in options["startingDesigns"]:
        checked = ok(researcher.post("/models/check", {"design": start["design"]}))
        assert checked["problems"] == [], start["title"]


@req("OM-03", "OM-04")
def test_a_design_is_checked_while_it_is_made(world: World) -> None:
    researcher = world.researcher()
    checked = ok(researcher.post("/models/check", {"design": DESIGN}))
    assert [(x["index"], x["positions"], x["size"]) for x in checked["layers"]] == [
        (0, 321, 24), (1, None, 24), (2, None, 77), (3, None, 77),
    ]  # fmt: skip
    assert checked["learnedNumbers"] == 4321 * 24 + 24 * 77 + 77
    assert checked["learnedNumbers"] < checked["maxLearnedNumbers"]
    # Without pooling: the design is readable, but it cannot be trained yet.
    unfinished = DESIGN | {"layers": [DESIGN["layers"][0], DESIGN["layers"][2]]}
    checked = ok(researcher.post("/models/check", {"design": unfinished}))
    assert "pooling" in checked["problems"][0]["message"]
    body = refused(researcher.post("/models", world.model_body(design=unfinished)), 422)
    assert body["code"] == "design_not_valid" and body["details"][0]["field"] == "design.layers"


@req("OM-02", "OM-04", "FR-079a", "DC-7", "UI-4")
@pytest.mark.parametrize(
    ("layer", "field", "words"),
    [
        ({"type": "python", "code": "import os"}, "design.layers.2", "does not exist"),
        ({"type": "dense", "units": 9_999}, "design.layers.2.units", "512 or less"),
        ({"type": "dense", "units": 32, "code": "x"}, "design.layers.2.code", "not accepted"),
        ({"type": "dense"}, "design.layers.2.units", "required"),
        ({"type": "activation", "function": "eval"}, "design.layers.2.function", "listed"),
    ],
)
def test_program_code_and_unknown_settings_are_refused(
    world: World, layer: dict[str, Any], field: str, words: str
) -> None:
    design = DESIGN | {"layers": [*DESIGN["layers"][:2], layer]}
    details = refused(world.researcher().post("/models", world.model_body(design=design)), 422)[
        "details"
    ]
    assert details[0]["field"] == field and words in details[0]["message"]


# Saving


@req("OM-06", "OM-07", "OM-20")
def test_a_model_is_stored_encrypted_and_opened_only_by_its_researcher(world: World) -> None:
    researcher, other = world.researcher(), world.researcher()
    model = world.own_model(researcher)
    assert model["layerCount"] == 4 and model["startsFrom"] == "Random values"
    shown = ok(researcher.get(f"/models/{model['id']}"))
    assert shown["design"] == DESIGN and shown["uses"] == [] and shown["keptBecause"] is None
    assert ok(researcher.get("/models"))[0]["fingerprint"] == model["fingerprint"]
    assert ok(researcher.get(f"/models/{model['id']}/design")) == DESIGN
    # The same design gets another fingerprint, so nobody can recognize a design by its hash.
    assert world.own_model(researcher)["fingerprint"] != model["fingerprint"]

    with world.container.context() as context:
        stored = bytes(context.session.scalar(text("SELECT package FROM own_model LIMIT 1")))
    for word in SECRETS:
        assert word.encode() not in stored
    for path in ("", "/design", "/code"):
        refused(other.get(f"/models/{model['id']}{path}"), 403)
        refused(world.admin.get(f"/models/{model['id']}{path}"), 403, "role_not_permitted")
    refused(other.post(f"/models/{model['id']}/delete"), 403)
    assert world.audit("own-model-create")[0]["target"]


@req("OM-06")
def test_names_are_unique_and_the_number_of_models_is_limited(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    researcher = world.researcher()
    model = world.own_model(researcher, name="News topics")
    refused(researcher.post("/models", world.model_body(name="News topics")), 422, "name_taken")
    ok(researcher.post(f"/models/{model['id']}/delete"))
    world.own_model(researcher, name="News topics")
    world.own_model(world.researcher(), name="News topics")
    monkeypatch.setattr("app.modules.own_models.service.MAX_MODELS", 1)
    refused(researcher.post("/models", world.model_body()), 409, "too_many_models")


@req("OM-05", "OM-03")
def test_starting_weights_must_fit_the_design(world: World) -> None:
    researcher = world.researcher()
    good = {
        "embedding_1.weight": np.ones((4321, 24), np.float32),
        "dense_3.weight": np.ones((77, 24), np.float32),
        "dense_3.bias": np.ones(77, np.float32),
    }
    model = world.own_model(researcher, startingWeights=npz(**good))
    assert model["startsFrom"] == "Weights of the researcher"
    wrong = good | {"dense_3.bias": np.ones(78, np.float32)}
    raw_texts = np.array(["ሰላም", "ዓለም"])
    for content, words in (
        (npz(**wrong), "has the shape 78"),
        (npz(**good, texts=raw_texts), "does not have"),
        (b64encode(b"text,label\nx,y").decode(), "not a NumPy"),
        ("not base64!", "not sent correctly"),
    ):
        body = world.model_body(startingWeights=content)
        details = refused(researcher.post("/models", body), 422)["details"]
        assert details[0]["field"] == "startingWeights" and words in details[0]["message"]


@req("OM-17")
def test_the_code_of_a_design_can_be_downloaded(world: World) -> None:
    researcher = world.researcher()
    model = world.own_model(researcher)
    saved = researcher.get(f"/models/{model['id']}/code")
    unsaved = researcher.post("/models/code", {"design": DESIGN})
    assert saved.text == unsaved.text and "class Model(nn.Module)" in saved.text
    assert 'filename="model.py"' in saved.headers["content-disposition"]
    compile(saved.text, "model.py", "exec")


# Permission


def ask(world: World, owner: Owner, researcher: User, model: dict[str, Any], **more: Any) -> str:
    body = world.request_body(researcher, owner.active_dataset())
    return ok(researcher.post("/requests", body | {"modelId": model["id"]} | more))["id"]


@req("OM-08", "OM-09", "OM-11", "OM-20", "OM-21")
def test_the_owner_decides_on_the_model_together_with_the_access(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    model = world.own_model(researcher)
    request_id = ask(world, owner, researcher, model)
    assert "a model of their own" in owner.user.notifications()[0]
    path = f"/requests/incoming/{request_id}"
    shown = ok(owner.user.get(path))["models"][0]
    assert shown["state"] == "Pending" and shown["chain"] is None
    assert set(shown["model"]) == {
        "id", "name", "purpose", "fingerprint", "layerCount", "learnedNumbers", "startsFrom",
        "createdAt",
    }  # fmt: skip

    details = refused(owner.user.post(f"{path}/decision", {"decision": "Approve"}), 422)["details"]
    assert details[0]["field"] == "allowModel"
    decision = {"decision": "Approve", "allowModel": False}
    details = refused(owner.user.post(f"{path}/decision", decision), 422)["details"]
    assert details[0]["field"] == "modelReason"
    refused(
        owner.user.post(f"{path}/models/{model['id']}/decision", {"decision": "Approve"}),
        409,
        "request_pending",
    )
    decided = ok(owner.user.post(f"{path}/decision", {"decision": "Approve", "allowModel": True}))
    assert decided["models"][0]["state"] == "Approved"
    world.work()
    assert world.chain.names()[-2:] == ["Approved", "Approved"]
    own = ok(researcher.get(f"/requests/mine/{request_id}"))["models"][0]
    assert own["chain"]["state"] == "Confirmed" and own["chain"]["transactionHash"]
    assert "allowed your model" in researcher.notifications()[0]

    uses = ok(researcher.get(f"/models/{model['id']}"))["uses"]
    assert (uses[0]["requestId"], uses[0]["state"]) == (request_id, "Approved")
    dataset_id = decided["datasetId"]
    for reader in (owner.user, researcher, world.admin):
        entry = ok(reader.get(f"/provenance/{dataset_id}"))["items"][0]
        assert entry["label"] == "Researcher's model: Approved"
        assert entry["modelReference"] == model["fingerprint"]
    assert ok(world.admin.post("/admin/blockchain-check"))["consistent"] is True


@req("OM-09", "OM-01", "OM-11")
def test_the_owner_can_allow_the_access_but_not_the_model(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    model = world.own_model(researcher)
    request_id = ask(world, owner, researcher, model)
    decision = {"decision": "Approve", "allowModel": False, "modelReason": REASON}
    ok(owner.user.post(f"/requests/incoming/{request_id}/decision", decision))
    world.work()
    own = ok(researcher.get(f"/requests/mine/{request_id}"))
    assert own["canStartJob"] is True
    assert (own["models"][0]["state"], own["models"][0]["reason"]) == ("Rejected", REASON)
    refused(researcher.post("/jobs", world.own_body(request_id, model)), 409, "model_not_usable")
    # Installed templates need no extra permission.
    ok(researcher.post("/jobs", world.c2d_body(request_id)), 201)


@req("OM-10", "OM-20")
def test_a_researcher_asks_for_another_model_later(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    first, second = world.own_model(researcher), world.own_model(researcher)
    request_id = world.approved(owner, researcher, model=first)
    path = f"/requests/mine/{request_id}/models"
    refused(researcher.post(path, {"modelId": first["id"]}), 409, "model_approved")
    ok(researcher.post(path, {"modelId": second["id"]}))
    refused(researcher.post(path, {"modelId": second["id"]}), 409, "model_pending")
    assert "asks to train another model" in owner.user.notifications()[0]
    waiting = "/requests/incoming?open_model_question=true"
    assert [item["id"] for item in ok(owner.user.get(waiting))["items"]] == [request_id]
    refused(researcher.post(f"/models/{second['id']}/delete"), 409, "model_in_use")
    ok(researcher.post(f"{path}/{second['id']}/withdraw"))
    refused(researcher.post(f"{path}/{second['id']}/withdraw"), 404)

    ok(researcher.post(path, {"modelId": second["id"]}))
    decide = f"/requests/incoming/{request_id}/models/{second['id']}/decision"
    refused(owner.user.post(decide, {"decision": "Reject"}), 422)
    refused(world.owner().user.post(decide, {"decision": "Approve"}), 403)
    ok(owner.user.post(decide, {"decision": "Approve"}))
    assert ok(owner.user.get(waiting))["total"] == 0
    refused(owner.user.post(decide, {"decision": "Approve"}), 404)
    # Until the blockchain has the decision, it does not count.
    refused(researcher.post("/jobs", world.own_body(request_id, second)), 409, "model_not_usable")
    world.work()
    ok(researcher.post("/jobs", world.own_body(request_id, second)), 201)
    states = [
        item["state"] for item in ok(researcher.get(f"/requests/mine/{request_id}"))["models"]
    ]
    assert states == ["Approved", "Closed", "Approved"]


@req("OM-10", "OM-12")
def test_questions_end_together_with_the_access(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    model, other = world.own_model(researcher), world.own_model(world.researcher())

    def states(request_id: str) -> list[str]:
        shown = ok(researcher.get(f"/requests/mine/{request_id}"))
        return [item["state"] for item in shown["models"]]

    withdrawn = ask(world, owner, researcher, model)
    ok(researcher.post(f"/requests/mine/{withdrawn}/withdraw"))
    rejected = ask(world, owner, researcher, model)
    decision = {"decision": "Reject", "reason": REASON}
    ok(owner.user.post(f"/requests/incoming/{rejected}/decision", decision))
    revoked = world.approved(owner, researcher)
    ok(researcher.post(f"/requests/mine/{revoked}/models", {"modelId": model["id"]}))
    ok(owner.user.post(f"/requests/incoming/{revoked}/revoke", {"reason": REASON}))
    assert [states(item) for item in (withdrawn, rejected, revoked)] == [["Closed"]] * 3
    refused(
        researcher.post(f"/requests/mine/{revoked}/models", {"modelId": model["id"]}),
        409,
        "request_not_approved",
    )
    body = world.request_body(researcher, owner.active_dataset()) | {"modelId": other["id"]}
    refused(researcher.post("/requests", body), 403)
    ok(researcher.post(f"/models/{model['id']}/delete"))


@req("OM-07", "OM-08", "NFR-SEC-002", "NFR-SEC-004")
def test_nobody_else_ever_sees_the_design(world: World, caplog: pytest.LogCaptureFixture) -> None:
    owners, researcher, model, requests, job_id = own_fl_job(world)
    finish_fl(world, job_id, requests)
    ok(world.admin.post("/admin/evaluations", {"jobId": job_id}), 201)
    dataset_id = ok(owners[0].user.get("/datasets"))["items"][0]["id"]
    seen = [
        owners[0].user.get(path).text
        for path in (
            "/requests/incoming", f"/requests/incoming/{requests[0]}", "/jobs/on-datasets",
            f"/provenance/{dataset_id}", "/notifications", "/dashboard",
        )
    ]  # fmt: skip
    seen += [
        world.admin.get(path).text
        for path in (
            "/admin/audit", "/admin/blockchain-records", "/admin/evaluations",
            "/admin/evaluations/candidates", f"/provenance/{dataset_id}", "/jobs/on-datasets",
        )
    ]  # fmt: skip
    seen += [record.getMessage() for record in caplog.records]
    everything = "\n".join(seen)
    assert model["name"] in everything and model["fingerprint"] in everything
    for word in SECRETS:
        assert word not in everything, word


# Training


def own_fl_job(world: World) -> tuple[list[Owner], User, dict[str, Any], list[str], str]:
    owners, researcher = [world.owner() for _ in range(3)], world.researcher()
    model = world.own_model(researcher)
    mode = "Federated Learning"
    requests = [world.approved(owner, researcher, mode, model=model) for owner in owners]
    body = world.fl_body(requests) | {"templateId": "own-design", "modelId": model["id"]}
    job_id = ok(researcher.post("/jobs", body), 201)["id"]
    world.work()
    return owners, researcher, model, requests, job_id


def finish_fl(world: World, job_id: str, requests: list[str]) -> bytes:
    content = world.trained()
    world.aggregation.results[job_id] = world.sealed_result(job_id, content)
    world.finish_fl(job_id, requests)
    return content


@req("OM-01", "OM-12", "OM-13", "OM-14", "CI-3")
def test_the_order_of_an_own_model_can_be_read_only_by_its_node(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    model = world.own_model(researcher)
    request_id = world.approved(owner, researcher, model=model)
    created = ok(researcher.post("/jobs", world.own_body(request_id, model)), 201)
    assert created["ownModel"]["name"] == model["name"]
    refused(researcher.post(f"/models/{model['id']}/delete"), 409, "model_in_use")
    world.work()
    order = owner.node.orders[created["id"]]
    sealed = b64decode(order["model"]["package"])
    package = owner.node.key.open(sealed, created["id"])
    assert fingerprint(package) == order["model"]["reference"] == model["fingerprint"]
    assert read(package).design.model_dump(by_alias=True) == DESIGN
    with pytest.raises(CannotOpen):
        ServiceKey().open(sealed, created["id"])
    claims = jwt.decode(order["jobToken"], options={"verify_signature": False})
    assert claims["modelRef"] == model["fingerprint"]
    assert claims["resultKey"] == order["model"]["resultKey"]
    assert ok(owner.user.get("/jobs/on-datasets"))["items"][0]["ownModel"]["name"] == model["name"]


@req("OM-01", "OM-12")
def test_a_job_needs_a_model_only_for_its_template(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    model = world.own_model(researcher)
    request_id = world.approved(owner, researcher, model=model)
    templates = {item["id"]: item for item in ok(researcher.get("/jobs/templates"))}
    assert [key for key, item in templates.items() if item["needsModel"]] == ["own-design"]
    assert len(templates) == 3
    good = world.own_body(request_id, model)
    for body in (good | {"modelId": None}, good | {"templateId": "text-cnn"}):
        details = refused(researcher.post("/jobs", body), 422)["details"]
        assert details[0]["field"] == "modelId"
    foreign = world.own_model(world.researcher())
    refused(researcher.post("/jobs", good | {"modelId": foreign["id"]}), 403)


@req("OM-12")
def test_the_blockchain_has_the_last_word_about_a_model(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    model = world.own_model(researcher)
    request_id = world.approved(owner, researcher, model=model)
    saved = dict(world.chain.models)
    world.chain.models.clear()
    body = world.own_body(request_id, model)
    refused(researcher.post("/jobs", body), 403, "model_not_approved_on_chain")
    world.chain.models.update(saved)
    job_id = ok(researcher.post("/jobs", body), 201)["id"]
    world.chain.models.clear()
    world.work()
    job = ok(researcher.get(f"/jobs/{job_id}"))
    assert job["state"] == "Failed" and "does not confirm your model" in job["failureReason"]
    assert owner.node.orders == {}


@req("OM-07", "OM-15", "OM-17", "OM-18", "OM-19", "FR-104")
def test_a_result_is_stored_encrypted_and_can_be_trained_further(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    model = world.own_model(researcher)
    request_id = world.approved(owner, researcher, model=model)
    job_id = ok(researcher.post("/jobs", world.own_body(request_id, model)), 201)["id"]
    world.work()
    content = world.trained()
    owner.node.results[job_id] = world.sealed_result(job_id, content)
    world.finish_c2d(owner, job_id)

    results = f"/jobs/{job_id}/results"
    shown = ok(researcher.get(results))
    assert shown["ownModel"]["fingerprint"] == model["fingerprint"]
    downloaded = researcher.get(f"{results}/model").content
    assert downloaded == content and shown["resultHash"] == fingerprint(content)
    assert "class Model(nn.Module)" in researcher.get(f"{results}/code").text
    files = list(Path(world.container.settings.artifact_dir).iterdir())
    assert len(files) == 1 and files[0].suffix == ".encrypted"
    assert all(word.encode() not in files[0].read_bytes() for word in SECRETS)

    naming = {"name": "Second round", "purpose": "Goes on from the first training of this model."}
    better = ok(researcher.post("/models/from-result", naming | {"jobId": job_id}), 201)
    assert better["startsFrom"] == "An earlier result"
    assert better["fingerprint"] != model["fingerprint"]
    opened = ok(researcher.get(f"/models/{better['id']}"))
    assert opened["labelNames"] == LABELS and opened["design"] == DESIGN
    # It is a new model, so the owner decides again.
    refused(researcher.post("/jobs", world.own_body(request_id, better)), 409, "model_not_usable")

    # A deleted model stays in the history under its name, without its content.
    ok(researcher.post(f"/models/{model['id']}/delete"))
    refused(researcher.get(f"/models/{model['id']}"), 404)
    assert ok(researcher.get(results))["ownModel"]["isDeleted"] is True
    with world.container.context() as context:
        kept = context.session.scalar(text("SELECT count(package) FROM own_model"))
    assert kept == 1 and world.audit("own-model-delete")


@req("OM-15")
def test_a_result_of_another_design_is_refused(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    model = world.own_model(researcher, design=OPTIONS_DESIGN)
    request_id = world.approved(owner, researcher, model=model)
    for result in (b"not sealed", None):
        job_id = ok(researcher.post("/jobs", world.own_body(request_id, model)), 201)["id"]
        world.work()
        owner.node.results[job_id] = result or world.sealed_result(job_id, world.trained())
        world.finish_c2d(owner, job_id)
        job = ok(researcher.get(f"/jobs/{job_id}"))
        assert job["state"] == "Failed" and "cannot be read" in job["failureReason"]


OPTIONS_DESIGN = json.loads(OPTIONS.starting_designs[1].design.model_dump_json(by_alias=True))


@req("OM-14", "OM-15", "OM-16", "FR-105")
def test_federated_training_and_the_baseline_use_the_same_model(world: World) -> None:
    owners, researcher, model, requests, job_id = own_fl_job(world)
    order = world.aggregation.started[0]["model"]
    package = world.aggregation.key.open(b64decode(order["package"]), job_id)
    assert fingerprint(package) == model["fingerprint"]
    for owner in owners:
        sealed = b64decode(owner.node.orders[job_id]["model"]["package"])
        assert owner.node.key.open(sealed, job_id) == package
    content = finish_fl(world, job_id, requests)
    assert ok(researcher.get(f"/jobs/{job_id}"))["state"] == "Completed"

    assert ok(world.admin.get("/admin/evaluations/candidates"))[0]["id"] == job_id
    evaluation = ok(world.admin.post("/admin/evaluations", {"jobId": job_id}), 201)["id"]
    refused(researcher.post(f"/models/{model['id']}/delete"), 409, "model_in_use")
    loops.run_evaluations(world.container)
    body, trained = world.evaluator.started[0]
    assert world.evaluator.key.open(trained, evaluation) == content
    sealed = b64decode(body["model"]["package"])
    assert world.evaluator.key.open(sealed, evaluation) == package

    world.evaluator.outcome = EvaluationStatus(state="Failed", failure_reason="stopped")
    loops.run_evaluations(world.container)
    ok(researcher.post(f"/models/{model['id']}/delete"))
    assert ok(world.admin.get("/admin/evaluations/candidates")) == []
    refused(world.admin.post("/admin/evaluations", {"jobId": job_id}), 409, "model_deleted")


@req("OM-12", "OM-16")
def test_every_owner_of_a_federated_job_must_allow_the_model(world: World) -> None:
    owners, researcher = [world.owner() for _ in range(3)], world.researcher()
    model, mode = world.own_model(researcher), "Federated Learning"
    requests = [
        world.approved(owner, researcher, mode, model=model if index else None)
        for index, owner in enumerate(owners)
    ]
    body = world.fl_body(requests) | {"templateId": "own-design", "modelId": model["id"]}
    refused(researcher.post("/jobs", body), 409, "model_not_usable")
    assert world.aggregation.jobs == {}


@req("OM-14")
def test_a_node_without_support_refuses_an_own_model(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    model = world.own_model(researcher)
    request_id = world.approved(owner, researcher, model=model)
    answer = world.nodes.health

    def old_node(address: Any) -> Any:
        return answer(address).model_copy(update={"model_key": None})

    world.nodes.health = old_node  # type: ignore[method-assign]
    job_id = ok(researcher.post("/jobs", world.own_body(request_id, model)), 201)["id"]
    world.work()
    assert "too old" in ok(researcher.get(f"/jobs/{job_id}"))["failureReason"]
