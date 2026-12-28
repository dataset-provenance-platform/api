"""What each party can see and call, checked over the whole API."""

import logging
from typing import Any

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from sqlalchemy.exc import InterfaceError

from app.core.http import roles_of
from app.core.states import Role
from tests.world import World, ok, refused

req = pytest.mark.req
PUBLIC = {"/api/health", "/api/auth/register", "/api/auth/sign-in", "/api/auth/token"}


def routes(world: World) -> dict[tuple[str, str], tuple[Role, ...] | None]:
    """Every operation with the roles it admits; None for a public one."""
    found = {}
    for context in iter_route_contexts(world.app.routes):
        route = context.original_route
        if isinstance(route, APIRoute):
            for method in route.methods:
                found[method, context.path] = roles_of(route.dependant)
    return found


@req("FR-007", "FR-118", "NFR-SEC-001")
def test_every_operation_declares_who_may_call_it(world: World) -> None:
    table = routes(world)
    assert len(table) > 60
    assert {path for (_, path), roles in table.items() if roles is None} == PUBLIC


@req("FR-007", "FR-010", "NFR-SEC-001")
def test_every_operation_refuses_other_roles_and_visitors(world: World) -> None:
    people = {
        Role.OWNER: world.person("Dataset Owner"),
        Role.RESEARCHER: world.researcher(),
        Role.ADMIN: world.admin,
    }
    visitor = world.visitor()
    some_id = "00000000-0000-4000-8000-000000000000"
    checked = 0
    for (method, path), roles in routes(world).items():
        if roles is None:
            continue
        for name in (
            "dataset_id",
            "account_id",
            "job_id",
            "request_id",
            "node_id",
            "record_id",
            "model_id",
        ):
            path = path.replace(f"{{{name}}}", some_id)
        path = path.replace("{template_version_id}", some_id).replace("{evaluation_id}", some_id)
        path = path.replace("{notification_id}", some_id).replace("{code}", "x")
        assert visitor.request(method, path).status_code == 401, path
        for role, person in people.items():
            if role not in roles:
                response = person.client.request(
                    method, path, headers={"X-CSRF-Token": person.csrf}
                )
                refused(response, 403, "role_not_permitted")
                checked += 1
    assert checked > 80


def everything_seen_by(person: Any, paths: list[str]) -> str:
    return "\n".join(person.get(path).text for path in paths)


@req(
    *("FR-011b", "FR-012", "FR-013", "FR-014", "FR-016", "UI-6"),
    *("DC-8", "INV-02", "INV-03", "NFR-SEC-002", "NFR-SEC-004"),
)
def test_neither_party_ever_sees_who_the_other_is(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    owner, researcher = world.owner(), world.researcher()
    form = owner.form(declaredOwnerName="Declared Secret Laboratory")
    dataset_id = owner.active_dataset(**form)
    body = world.request_body(researcher, dataset_id)
    request_id = ok(researcher.post("/requests", body))["id"]
    ok(owner.user.post(f"/requests/incoming/{request_id}/decision", {"decision": "Approve"}))
    world.work()
    job_id = ok(researcher.post("/jobs", world.c2d_body(request_id)))["id"]
    world.work()
    world.finish_c2d(owner, job_id)

    def identity(person: Any) -> list[str]:
        account = ok(world.admin.get(f"/admin/users?search={person.pseudonym}"))["items"][0]
        return [person.full_name, person.email, account["id"], "Secret Institute"]

    seen_by_researcher = everything_seen_by(
        researcher,
        [
            "/catalog",
            f"/catalog/{dataset_id}",
            "/requests/mine",
            f"/requests/mine/{request_id}",
            "/jobs",
            f"/jobs/{job_id}",
            f"/jobs/{job_id}/results",
            f"/jobs/{job_id}/results/metrics",
            f"/provenance/{dataset_id}",
            "/notifications",
            "/dashboard",
        ],
    )
    assert owner.user.pseudonym in seen_by_researcher
    hidden = [
        *identity(owner.user),
        "Declared Secret Laboratory",
        "news.csv",
        "http://node-",
        owner.node_id,
    ]
    for value in hidden:
        assert value not in seen_by_researcher, value

    seen_by_owner = everything_seen_by(
        owner.user,
        [
            "/datasets",
            f"/datasets/{dataset_id}",
            "/requests/incoming",
            f"/requests/incoming/{request_id}",
            "/jobs/on-datasets",
            f"/provenance/{dataset_id}",
            "/notifications",
            "/dashboard",
        ],
    )
    assert researcher.pseudonym in seen_by_owner
    for value in identity(researcher):
        assert value not in seen_by_owner, value

    logs = "\n".join(record.getMessage() for record in caplog.records if "app" in record.name)
    assert "/api/catalog" in logs
    for value in (owner.user.email, owner.user.full_name, researcher.email, researcher.full_name):
        assert value not in logs


@req("FR-015")
def test_shared_text_from_both_sides_is_filtered(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    body = world.request_body(researcher, owner.active_dataset())
    text = "Please write to me at me@example.org about this work. " * 3
    details = refused(researcher.post("/requests", body | {"intendedUse": text}), 422)["details"]
    assert details[0]["field"] == "intendedUse"
    request_id = ok(researcher.post("/requests", body))["id"]
    decision = {"decision": "Reject", "reason": "Call me on 0911 234 567 to talk about it."}
    refused(owner.user.post(f"/requests/incoming/{request_id}/decision", decision), 422)


@req("NFR-MNT-002")
def test_the_api_is_documented(world: World) -> None:
    document = ok(world.visitor().get("/api/openapi.json"))
    operations = [op for item in document["paths"].values() for op in item.values()]
    for operation in operations:
        assert operation["summary"]
        assert (
            "Permitted for: " in operation["description"]
            or "no sign-in" in operation["description"]
        )
        assert {"401", "403", "409", "422"} <= operation["responses"].keys()


@req("FR-029", "INV-02", "INV-08", "OM-05")
def test_no_operation_takes_a_dataset_file(world: World) -> None:
    """Dataset files cannot reach the platform: every body is JSON or the sign-in form.

    Only one field has room for a file: the starting weights of an own model. A file with
    anything except the arrays of the design is refused (see test_own_models.py).
    """
    document = ok(world.visitor().get("/api/openapi.json"))
    bodies = [
        kind
        for item in document["paths"].values()
        for operation in item.values()
        for kind in operation.get("requestBody", {}).get("content", {})
    ]
    assert set(bodies) == {"application/json", "application/x-www-form-urlencoded"}
    long_fields = [
        (name, field)
        for name, schema in document["components"]["schemas"].items()
        for field, rules in schema.get("properties", {}).items()
        for rule in (rules, *rules.get("anyOf", []))
        if rule.get("maxLength", 0) > 10_000
    ]
    assert long_fields == [("ModelCreation", "startingWeights")]
    too_large = {"Content-Length": "40000000"}
    refused(world.visitor().post("/api/auth/sign-in", headers=too_large), 413, "too_large")
    assert world.visitor().get("/api/docs").status_code == 200


@req("NFR-MNT-003")
def test_an_unexpected_error_hides_its_cause(world: World, monkeypatch: Any) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError("secret detail")

    monkeypatch.setattr("app.modules.catalog.service.CatalogService.search", broken)
    body = refused(world.admin.get("/catalog"), 500, "internal_error")
    assert "secret detail" not in str(body) and body["correlationId"]


@req("NFR-MNT-003")
def test_a_database_outage_is_named(world: World, monkeypatch: Any) -> None:
    def unreachable(*_: Any) -> None:
        raise InterfaceError("SELECT 1", {}, Exception("connection refused to 10.0.0.5"))

    monkeypatch.setattr("app.modules.catalog.service.CatalogService.search", unreachable)
    body = refused(world.admin.get("/catalog"), 503, "database_unavailable")
    assert "10.0.0.5" not in str(body)
