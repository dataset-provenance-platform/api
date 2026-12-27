import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.worker import loops
from tests.world import World, ok, refused

req = pytest.mark.req


@req("FR-114", "DC-9")
def test_node_registration_and_its_key(world: World) -> None:
    owner = world.owner()
    nodes = world.admin.get("/admin/nodes")
    assert ok(nodes)[0]["state"] == "Reachable" and ok(nodes)[0]["agentVersion"] == "1.0.0"
    assert "node-secret-key-000" not in nodes.text
    with world.container.engine.connect() as connection:
        stored = connection.scalar(text("SELECT api_key_encrypted FROM owner_node"))
    assert "node-secret-key" not in str(stored)
    body = {
        "name": "Another",
        "baseUrl": "http://node-x:1",
        "apiKey": "node-secret-key-000",
        "ownerPseudonym": world.researcher().pseudonym,
    }
    refused(world.admin.post("/admin/nodes", body), 422)
    refused(owner.user.post("/admin/nodes", body), 403)


@req("FR-114", "FR-116")
def test_a_deactivated_node_takes_no_new_work(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    request_id = world.approved(owner, researcher)
    owner.node.down = True
    checked = ok(world.admin.post(f"/admin/nodes/{owner.node_id}/check"))
    assert checked["state"] == "Unreachable" and checked["lastCheckedAt"]
    owner.node.down = False
    form = owner.form()
    ok(world.admin.post(f"/admin/nodes/{owner.node_id}/deactivate"))
    refused(owner.user.post("/datasets", form), 409, "node_deactivated")
    job = researcher.post("/jobs", world.c2d_body(request_id))
    if job.is_success:
        world.work()
        assert ok(researcher.get(f"/jobs/{job.json()['id']}"))["state"] == "Failed"
    assert owner.node.orders == {}


@req("FR-114")
def test_a_node_keeps_its_identity(world: World) -> None:
    first, second = world.owner(), world.owner()
    own_id, first.node.agent_id = first.node.agent_id, second.node.agent_id
    checked = ok(world.admin.post(f"/admin/nodes/{first.node_id}/check"))
    assert checked["state"] == "Unreachable" and "Another node" in checked["lastError"]
    first.node.agent_id = own_id
    assert ok(world.admin.post(f"/admin/nodes/{first.node_id}/check"))["state"] == "Reachable"


@req("FR-117", "NFR-AVL-001")
def test_system_status_shows_every_component(world: World) -> None:
    owner = world.owner()
    owner.active_dataset()
    owner.node.down = world.aggregation.down = True
    loops.check_health(world.container)
    shown = ok(world.admin.get("/admin/status"))
    states = {item["name"]: item["state"] for item in shown["components"]}
    assert states == {
        "Database": "Reachable",
        "Blockchain node": "Reachable",
        "Aggregation server": "Unreachable",
        "Evaluation environment": "Reachable",
        "Background worker": "Reachable",
    }
    assert shown["nodes"][0]["state"] == "Unreachable"
    assert shown["transactions"] == {"Pending": 0, "Confirmed": 1, "Failed": 0}
    world.clock.advance(minutes=30)
    late = {i["name"]: i["state"] for i in ok(world.admin.get("/admin/status"))["components"]}
    assert late["Background worker"] == "Unreachable"


@req("FR-017a", "FR-017b", "FR-018", "NFR-SEC-003")
def test_identity_lookup_needs_a_reason_and_leaves_a_trace(world: World) -> None:
    owner = world.owner()
    path, reason = "/admin/identity-lookup", "A formal complaint needs the owner's identity."
    refused(world.admin.post(path, {"pseudonym": owner.user.pseudonym, "reason": "why"}), 422)
    form = {"pseudonym": owner.user.pseudonym, "reason": reason}
    refused(world.researcher().post(path, form), 403)
    found = ok(world.admin.post(path, form))
    assert (found["fullName"], found["email"]) == (owner.user.full_name, owner.user.email)
    entry = world.audit("identity-lookup")[0]
    assert (entry["target"], entry["reason"]) == (owner.user.pseudonym, reason)
    assert owner.user.full_name not in str(entry)
    world.clock.advance(seconds=1)
    refused(world.admin.post(path, form | {"pseudonym": "OWN-ZZZZZZ"}), 404)
    assert world.audit("identity-lookup")[0]["outcome"] == "Refused"


@req("FR-076a", "FR-076b", "FR-116")
def test_the_audit_log_is_filtered_and_exported(world: World) -> None:
    owner = world.owner()
    entries = ok(world.admin.get(f"/admin/audit?actor={owner.user.pseudonym}"))["items"]
    assert {item["actorPseudonym"] for item in entries} == {owner.user.pseudonym}
    assert ok(world.admin.get("/admin/audit?dateTo=2001-01-01"))["total"] == 0
    exported = world.admin.get("/admin/audit/export?action=node-register")
    assert exported.headers["content-type"].startswith("text/csv")
    assert exported.text.count("node-register") == 1
    refused(owner.user.get("/admin/audit"), 403)


@req("FR-076c")
def test_audit_entries_cannot_be_changed(world: World) -> None:
    for statement in ("DELETE FROM audit_log_entry", "UPDATE audit_log_entry SET outcome = 'x'"):
        with pytest.raises(DBAPIError, match="append-only"), world.container.engine.begin() as db:
            db.execute(text(statement))


@req("FR-109a", "FR-109b")
def test_notifications_are_counted_and_marked_read(world: World) -> None:
    owner = world.owner()
    owner.active_dataset()
    owner.active_dataset()
    page = ok(owner.user.get("/notifications"))
    assert page["unread"] == 2
    times = [item["createdAt"] for item in page["items"]]
    assert times == sorted(times, reverse=True)
    first = page["items"][0]["id"]
    refused(world.researcher().post(f"/notifications/{first}/read"), 404)
    assert ok(owner.user.post(f"/notifications/{first}/read"))["unread"] == 1
    ok(owner.user.post("/notifications/read-all"))
    assert ok(owner.user.get("/notifications/unread"))["unread"] == 0


@req("UI-2")
def test_each_role_has_its_dashboard(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    world.approved(owner, researcher)
    assert ok(owner.user.get("/dashboard"))["datasets"] == {"Active": 1}
    assert ok(researcher.get("/dashboard"))["requests"]["Approved"] == 1
    board = ok(world.admin.get("/dashboard"))
    assert board["users"]["Researcher"] == 1 and board["transactions"]["Confirmed"] == 2
