import pytest
from sqlalchemy import text

from app.worker import loops
from tests.world import REASON, USE, World, ok, refused

req = pytest.mark.req


@req("FR-052", "FR-053", "FR-055", "FR-060", "UI-3")
def test_a_request_reaches_the_owner_under_a_pseudonym(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    dataset_id = owner.active_dataset()
    body = world.request_body(researcher, dataset_id)
    saved = ok(researcher.post("/requests", body), 201)
    assert saved["state"] == "Pending" and saved["ownerPseudonym"] == owner.user.pseudonym
    assert saved["license"]["licenseReference"] == body["licenseReference"]
    assert saved["licenseAcceptedAt"]

    incoming = ok(owner.user.get("/requests/incoming?state=Pending"))["items"]
    assert [item["id"] for item in incoming] == [saved["id"]]
    seen = incoming[0]
    assert seen["researcherPseudonym"] == researcher.pseudonym
    assert (seen["category"], seen["trainingMode"]) == ("Staff research", "Compute-to-Data")
    assert seen["intendedUse"] == USE.strip() and seen["requestedDays"] == 30
    assert "version 1" in seen["acceptedLicense"] and seen["submittedAt"]
    assert researcher.pseudonym in owner.user.notifications()[0]


@req("FR-052", "FR-053")
def test_the_shown_license_must_be_accepted(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    form = owner.form()
    dataset_id = owner.active_dataset(**form)
    body = world.request_body(researcher, dataset_id)
    refused(researcher.post("/requests", body | {"acceptLicense": False}), 422)
    edit = owner.edit_form(form, additionalConditions="A new condition for everyone.")
    ok(owner.user.post(f"/datasets/{dataset_id}/versions", edit), 202)
    world.work()
    refused(researcher.post("/requests", body), 422, "license_changed")
    ok(researcher.post("/requests", world.request_body(researcher, dataset_id)), 201)


@req("FR-052", "UI-4")
@pytest.mark.parametrize(
    ("field", "value"),
    [("intendedUse", "Too short"), ("requestedDays", 6), ("requestedDays", 91), ("category", "x")],
)
def test_request_fields_are_checked(world: World, field: str, value: object) -> None:
    owner, researcher = world.owner(), world.researcher()
    body = world.request_body(researcher, owner.active_dataset()) | {field: value}
    assert refused(researcher.post("/requests", body), 422)["details"][0]["field"] == field


@req("FR-054")
def test_only_one_open_request_per_dataset(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    body = world.request_body(researcher, owner.active_dataset())
    first = ok(researcher.post("/requests", body), 201)["id"]
    refused(researcher.post("/requests", body), 409, "request_open")
    ok(owner.user.post(f"/requests/incoming/{first}/decision", {"decision": "Approve"}))
    refused(researcher.post("/requests", body), 409, "request_open")
    world.clock.advance(days=30)
    ok(researcher.sign_in())
    ok(researcher.post("/requests", body), 201)


@req("FR-056")
def test_a_researcher_withdraws_a_pending_request(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    body = world.request_body(researcher, owner.active_dataset())
    path = f"/requests/mine/{ok(researcher.post('/requests', body))['id']}"
    refused(world.researcher().post(f"{path}/withdraw"), 403)
    world.clock.advance(seconds=1)
    assert ok(researcher.post(f"{path}/withdraw"))["state"] == "Withdrawn"
    assert "withdrew" in owner.user.notifications()[0]
    refused(researcher.post(f"{path}/withdraw"), 409, "request_not_pending")
    ok(researcher.post("/requests", body), 201)


@req("FR-061", "FR-063", "FR-064", "FR-057")
def test_an_approval_is_recorded_and_can_be_shortened(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    body = world.request_body(researcher, owner.active_dataset())
    request_id = ok(researcher.post("/requests", body))["id"]
    path = f"/requests/incoming/{request_id}/decision"
    refused(owner.user.post(path, {"decision": "Approve", "approvedDays": 60}), 422)
    decided = ok(owner.user.post(path, {"decision": "Approve", "approvedDays": 10}))
    assert decided["approvedDays"] == 10
    refused(owner.user.post(path, {"decision": "Approve"}), 409, "request_not_pending")

    mine = f"/requests/mine/{request_id}"
    before = ok(researcher.get(mine))
    assert before["chain"]["state"] == "Pending" and before["canStartJob"] is False
    refused(researcher.post("/jobs", world.c2d_body(request_id)), 409, "request_not_usable")
    world.work()
    after = ok(researcher.get(mine))
    assert after["canStartJob"] is True and after["chain"]["transactionHash"]
    assert after["expiresAt"] and after["decidedAt"] and after["submittedAt"]
    arguments = world.chain.events[-1][1]
    assert arguments["decision"] == "Approved"
    message = researcher.notifications()[0]
    assert owner.user.pseudonym in message and "approved" in message


@req("FR-062", "FR-064")
def test_a_rejection_needs_a_reason(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    body = world.request_body(researcher, owner.active_dataset())
    request_id = ok(researcher.post("/requests", body))["id"]
    path = f"/requests/incoming/{request_id}/decision"
    refused(owner.user.post(path, {"decision": "Reject"}), 422)
    ok(owner.user.post(path, {"decision": "Reject", "reason": REASON}))
    world.work()
    assert ok(researcher.get(f"/requests/mine/{request_id}"))["decisionReason"] == REASON
    assert REASON in researcher.notifications()[0]
    assert world.chain.names()[-1] == "Rejected"


@req("FR-065", "INV-04")
def test_only_the_owner_decides(world: World) -> None:
    owner, other, researcher = world.owner(), world.owner(), world.researcher()
    body = world.request_body(researcher, owner.active_dataset())
    request_id = ok(researcher.post("/requests", body))["id"]
    for person in (other.user, world.admin, researcher):
        path = f"/requests/incoming/{request_id}"
        refused(person.post(f"{path}/decision", {"decision": "Approve"}), 403)
        refused(person.get(path), 403)
    assert ok(other.user.get("/requests/incoming"))["total"] == 0


@req("FR-058")
def test_an_undecided_request_expires_after_fourteen_days(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    body = world.request_body(researcher, owner.active_dataset())
    request_id = ok(researcher.post("/requests", body))["id"]
    world.clock.advance(days=13)
    loops.keep_house(world.container)
    ok(researcher.sign_in())
    assert ok(researcher.get(f"/requests/mine/{request_id}"))["state"] == "Pending"
    world.clock.advance(days=1)
    loops.keep_house(world.container)
    ok(researcher.sign_in())
    assert ok(researcher.get(f"/requests/mine/{request_id}"))["state"] == "Expired"
    assert "not decided within 14 days" in researcher.notifications()[0]


@req("FR-066", "FR-064")
def test_an_approval_expires_but_a_running_job_finishes(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher, days=7)
    world.clock.advance(days=6, hours=23, minutes=40)
    ok(researcher.sign_in())
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)), 201)["id"]
    world.work()
    world.clock.advance(minutes=25)
    loops.keep_house(world.container)
    assert ok(researcher.get(f"/requests/mine/{request_id}"))["state"] == "Expired"
    assert "access period has ended" in researcher.notifications()[0]
    refused(researcher.post("/jobs", world.c2d_body(request_id)), 409, "request_not_usable")
    world.finish_c2d(owner, job_id)
    assert ok(researcher.get(f"/jobs/{job_id}"))["state"] == "Completed"


@req("FR-067")
def test_an_owner_revokes_an_idle_approval(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    path = f"/requests/incoming/{request_id}/revoke"
    refused(owner.user.post(path, {"reason": "short"}), 422)
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"]
    world.work()
    refused(owner.user.post(path, {"reason": REASON}), 409, "job_running")
    world.finish_c2d(owner, job_id)
    world.clock.advance(seconds=1)
    ok(owner.user.post(path, {"reason": REASON}))
    world.work()
    assert world.chain.names()[-1] == "Revoked"
    assert "revoked" in researcher.notifications()[0]
    refused(researcher.post("/jobs", world.c2d_body(request_id)), 409, "request_not_usable")


@req("FR-112d")
def test_suspending_a_researcher_ends_their_work(world: World) -> None:
    owner, other, researcher = world.owner(), world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    pending = ok(
        researcher.post("/requests", world.request_body(researcher, other.active_dataset()))
    )["id"]
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"]
    world.work()
    account = ok(world.admin.get(f"/admin/users?search={researcher.pseudonym}"))["items"][0]
    ok(world.admin.post(f"/admin/users/{account['id']}/suspend", {"reason": REASON}))
    world.work()
    assert ok(owner.user.get(f"/requests/incoming/{request_id}"))["state"] == "Closed"
    assert ok(other.user.get(f"/requests/incoming/{pending}"))["state"] == "Withdrawn"
    assert owner.node.cancelled == [job_id]
    assert {"Cancelled", "Closed"} <= set(world.chain.names())


@req("FR-108", "NFR-REL-003")
def test_a_failed_notification_does_not_block_the_action(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    body = world.request_body(researcher, owner.active_dataset())
    before = len(owner.user.notifications())
    rule = "ALTER TABLE notification ADD CONSTRAINT refuse_all CHECK (false) NOT VALID"
    with world.container.engine.begin() as connection:
        connection.execute(text(rule))
    try:
        saved = ok(researcher.post("/requests", body), 201)
    finally:
        with world.container.engine.begin() as connection:
            connection.execute(text("ALTER TABLE notification DROP CONSTRAINT refuse_all"))
    assert ok(owner.user.get(f"/requests/incoming/{saved['id']}"))["state"] == "Pending"
    assert len(owner.user.notifications()) == before
