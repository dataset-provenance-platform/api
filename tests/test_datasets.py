import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.integrations.nodes import DatasetFacts
from app.modules.datasets.fingerprint import duplicate_key
from app.worker import loops
from tests.fakes import LABELS
from tests.world import World, ok, refused

req = pytest.mark.req


@req("FR-019", "FR-020", "FR-023", "FR-024", "UI-7")
def test_registration_waits_for_the_blockchain(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    saved = ok(owner.user.post("/datasets", owner.form()), 202)
    assert (saved["state"], saved["versionNo"]) == ("Pending Chain", 1)
    path = f"/datasets/{saved['id']}"
    version = ok(owner.user.get(path))["versions"][0]
    assert version["chain"]["state"] == "Pending"
    assert (version["exampleCount"], version["labelNames"]) == (250, LABELS)
    refused(researcher.get(f"/catalog/{saved['id']}"), 410)

    world.work()
    dataset = ok(owner.user.get(path))
    assert dataset["state"] == "Active"
    chain = dataset["versions"][0]["chain"]
    assert chain["state"] == "Confirmed" and chain["transactionHash"].startswith("0x")
    ok(researcher.get(f"/catalog/{saved['id']}"))
    assert "is registered on the blockchain" in owner.user.notifications()[0]


@req("FR-019")
def test_only_own_nodes_can_be_used(world: World) -> None:
    owner, other = world.owner(), world.owner()
    refused(owner.user.post("/datasets", owner.form(nodeId=other.node_id)), 404)
    refused(owner.user.get(f"/nodes/{other.node_id}/datasets"), 404)
    assert [node["id"] for node in ok(owner.user.get("/nodes/mine"))] == [owner.node_id]


@req("FR-020")
def test_file_facts_are_never_accepted_from_the_user(world: World) -> None:
    owner = world.owner()
    body = refused(owner.user.post("/datasets", owner.form(exampleCount=9_999)), 422)
    assert body["details"][0]["field"] == "exampleCount"


@req("FR-021")
def test_the_fingerprint_is_the_documented_canonical_hash(world: World) -> None:
    owner = world.owner()
    form = owner.form(
        title="  የአማርኛ   ዜና  ምድብ ",
        languages=["English", "Amharic"],
        declaredOwnerName="Cafe\u0301  Lab",
    )
    saved = ok(owner.user.post("/datasets", form), 202)
    fields = {
        "title": "የአማርኛ ዜና ምድብ",
        "description": form["description"],
        "languages": ["Amharic", "English"],
        "subjectArea": "news-media",
        "taskType": "Text classification",
        "provenanceNotes": form["provenanceNotes"],
        "declaredOwnerName": "Café Lab",
        "format": "CSV",
        "exampleCount": 250,
        "labelNames": LABELS,
    }
    text = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert saved["fingerprint"] == hashlib.sha256(text.encode()).hexdigest()


@req("FR-022", "FR-030", "FR-032", "FR-033a", "FR-035")
def test_an_identical_dataset_of_the_same_owner_is_named(world: World) -> None:
    owner, form = world.owner(), None
    form = owner.form()
    dataset_id = owner.active_dataset(**form)
    writes = len(world.chain.events)
    world.clock.advance(seconds=1)
    body = refused(owner.user.post("/datasets", form), 409, "duplicate_dataset")
    assert form["title"] in body["message"] and "version 1" in body["message"]
    assert ok(owner.user.get("/datasets"))["total"] == 1
    world.work()
    assert len(world.chain.events) == writes
    entry = world.audit("duplicate-blocked")[0]
    assert entry["actorPseudonym"] == owner.user.pseudonym
    assert (entry["target"], entry["details"]["matchType"]) == (dataset_id, "fingerprint")
    assert "blocked" in owner.user.notifications()[0]


@req("FR-031", "FR-033b")
def test_a_duplicate_of_another_owner_reveals_nothing(world: World) -> None:
    first, second = world.owner(), world.owner()
    form = first.form()
    first.active_dataset(**form)
    copy = second.form(
        title=form["title"].upper() + "!!",
        declaredOwnerName=form["declaredOwnerName"].lower().replace(" ", "  - "),
    )
    body = refused(second.user.post("/datasets", copy), 409, "duplicate_dataset")
    assert body["message"] == "An identical dataset is already registered."
    assert world.audit("duplicate-blocked")[0]["details"]["matchType"] == "duplicate key"


def test_the_duplicate_key_ignores_case_punctuation_and_spacing() -> None:
    assert duplicate_key("News, Amharic!", "The  Lab") == duplicate_key("news amharic", "the lab")
    assert duplicate_key("የአማርኛ፣ ዜና።", "x") == duplicate_key("የአማርኛ ዜና", "x")
    assert duplicate_key("News A", "x") != duplicate_key("News B", "x")


@req("FR-036")
def test_the_same_file_under_another_description_is_blocked(world: World) -> None:
    owner = world.owner()
    facts = {
        "file_format": "CSV",
        "file_size_bytes": 9,
        "label_names": LABELS,
        "file_hash": "a" * 64,
    }
    for name, count in (("one.csv", 100), ("two.csv", 200)):
        owner.node.datasets[name] = DatasetFacts(handle=name, example_count=count, **facts)
    owner.active_dataset(datasetHandle="one.csv")
    refused(owner.user.post("/datasets", owner.form(datasetHandle="two.csv")), 409)


@req("FR-034b")
def test_a_duplicate_found_by_the_contract_removes_the_record(world: World) -> None:
    owner = world.owner()
    saved = ok(owner.user.post("/datasets", owner.form()), 202)
    world.chain.fingerprints[saved["fingerprint"]] = "f" * 64
    world.work()
    refused(owner.user.get(f"/datasets/{saved['id']}"), 404)
    assert "An identical dataset is already registered." in owner.user.notifications()[0]
    assert world.audit("duplicate-blocked")[0]["details"]["foundBy"] == "smart contract"


@req("FR-034b")
def test_a_fingerprint_known_only_to_the_chain_is_refused(world: World) -> None:
    owner, form = world.owner(), None
    form = owner.form()
    saved = ok(owner.user.post("/datasets", form), 202)
    world.chain.fingerprints[saved["fingerprint"]] = "f" * 64
    world.work()
    refused(owner.user.post("/datasets", form), 409, "duplicate_dataset")


@req("FR-025")
def test_an_edit_creates_a_version_and_keeps_the_old_one(world: World) -> None:
    owner = world.owner()
    form = owner.form()
    dataset_id = owner.active_dataset(**form)
    path = f"/datasets/{dataset_id}"
    edit = owner.edit_form(form, title="A completely new title")
    assert ok(owner.user.post(f"{path}/versions", edit), 202)["versionNo"] == 2
    before = ok(owner.user.get(path))
    assert before["currentVersionNo"] == 1 and before["versions"][0]["state"] == "Pending Chain"
    refused(owner.user.post(f"{path}/versions", edit), 409, "version_pending")

    world.work()
    after = ok(owner.user.get(path))
    assert after["currentVersionNo"] == 2
    assert [v["title"] for v in after["versions"]] == ["A completely new title", form["title"]]
    assert world.chain.names() == ["registerDataset", "recordVersion"]


@req("FR-026")
def test_an_edit_without_changes_saves_nothing(world: World) -> None:
    owner = world.owner()
    form = owner.form()
    path = f"/datasets/{owner.active_dataset(**form)}"
    edit = owner.edit_form(form)
    body = refused(owner.user.post(f"{path}/versions", edit), 409, "no_changes")
    assert body["message"] == "No changes were found"
    license_only = edit | {"additionalConditions": "Share the training settings you used."}
    ok(owner.user.post(f"{path}/versions", license_only), 202)


@req("FR-030", "FR-031")
def test_an_edit_is_compared_with_other_datasets_only(world: World) -> None:
    owner = world.owner()
    first, second = owner.form(), owner.form(datasetHandle="extra.csv")
    owner.active_dataset(**first)
    path = f"/datasets/{owner.active_dataset(**second)}/versions"
    ok(owner.user.post(path, owner.edit_form(second, description="x" * 60)), 202)
    world.work()
    copy = owner.edit_form(
        second, title=first["title"], declaredOwnerName=first["declaredOwnerName"]
    )
    refused(owner.user.post(path, copy), 409, "duplicate_dataset")


@req("FR-027a", "FR-027b", "FR-059", "UI-7")
def test_withdrawal_closes_open_requests(world: World) -> None:
    owner, researcher, other = world.owner(), world.researcher(), world.researcher()
    dataset_id = owner.active_dataset()
    ids = [
        ok(p.post("/requests", world.request_body(p, dataset_id)))["id"]
        for p in (researcher, other)
    ]
    ok(owner.user.post(f"/requests/incoming/{ids[0]}/decision", {"decision": "Approve"}))
    world.clock.advance(seconds=1)
    view = ok(owner.user.post(f"/datasets/{dataset_id}/withdraw", {"reason": None}))
    assert view["state"] == "Withdrawn" and view["withdrawalChain"]["state"] == "Pending"
    world.work()
    assert world.chain.names() == ["registerDataset", "Approved", "Closed", "Withdrawn"]
    for person, request_id in zip((researcher, other), ids, strict=True):
        assert ok(person.get(f"/requests/mine/{request_id}"))["state"] == "Closed"
        assert "was closed because the dataset was withdrawn" in person.notifications()[0]
    refused(researcher.get(f"/catalog/{dataset_id}"), 410)
    assert ok(researcher.get("/catalog"))["total"] == 0


@req("FR-028")
def test_the_owner_sees_their_datasets_with_pending_requests(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    dataset_id = owner.active_dataset()
    ok(researcher.post("/requests", world.request_body(researcher, dataset_id)))
    row = ok(owner.user.get("/datasets"))["items"][0]
    assert (row["id"], row["versionNo"], row["state"]) == (dataset_id, 1, "Active")
    assert row["pendingRequests"] == 1 and row["updatedAt"]
    assert ok(world.owner().user.get("/datasets"))["total"] == 0


@req("FR-118", "NFR-SEC-001")
def test_nobody_else_can_change_a_dataset(world: World) -> None:
    owner, other = world.owner(), world.owner()
    form = owner.form()
    path = f"/datasets/{owner.active_dataset(**form)}"
    for person in (other.user, world.admin, world.researcher()):
        refused(person.post(f"{path}/versions", owner.edit_form(form, title="Hijacked")), 403)
        refused(person.post(f"{path}/withdraw", {}), 403)
    refused(other.user.get(path), 403)


@req("FR-015")
@pytest.mark.parametrize(
    ("field", "text"),
    [
        ("description", "Write to someone@example.com for the original files. " * 2),
        ("provenanceNotes", "Collected from https://example.com/archive in 2020"),
        ("additionalConditions", "Call +251 91 123 4567 before you publish"),
        ("title", "News from www.example.com"),
    ],
)
def test_contact_details_are_refused(world: World, field: str, text: str) -> None:
    owner = world.owner()
    body = refused(owner.user.post("/datasets", owner.form(**{field: text})), 422)
    assert body["details"][0]["field"] == field
    assert "contact details" in body["details"][0]["message"]


@req("FR-015")
def test_ordinary_numbers_are_not_contact_details(world: World) -> None:
    owner = world.owner()
    text = "Holds 1,250,000 words from 2019 - 2021, exported on 2021-05-03. ISBN 13."
    ok(owner.user.post("/datasets", owner.form(description=text)), 202)


@req("FR-020")
def test_registration_needs_the_node(world: World) -> None:
    owner = world.owner()
    form = owner.form()
    refused(owner.user.post("/datasets", form | {"datasetHandle": "gone.csv"}), 404)
    owner.node.down = True
    body = refused(owner.user.post("/datasets", form), 502)
    assert body["message"] == "Your node did not respond"


@req("FR-070")
def test_a_failed_registration_can_be_retried_by_an_administrator(world: World) -> None:
    owner = world.owner()
    form = owner.form()
    world.chain.down = True
    saved = ok(owner.user.post("/datasets", form), 202)
    for delay in (0, 2, 4, 8):
        world.clock.advance(seconds=delay)
        loops.send_transactions(world.container)
    path = f"/datasets/{saved['id']}"
    assert ok(owner.user.get(path))["state"] == "Registration Failed"
    assert "could not be recorded" in owner.user.notifications()[0]
    record = world.chain_records()[0]
    world.chain.down = False
    ok(world.admin.post(f"/admin/blockchain-records/{record['id']}/retry"))
    world.work()
    assert ok(owner.user.get(path))["state"] == "Active"


@req("FR-034a", "INV-07")
def test_only_one_of_two_simultaneous_copies_is_saved(world: World) -> None:
    owners = [world.owner(), world.owner()]
    form = owners[0].form()
    forms = [form | {"nodeId": owner.node_id} for owner in owners]
    with ThreadPoolExecutor(2) as pool:
        answers = pool.map(lambda o, f: o.user.post("/datasets", f).status_code, owners, forms)
    assert sorted(answers) == [202, 409]
    world.work()
    assert len(world.chain.events) == 1
