import pytest

from tests.world import PASSWORD, REASON, World, ok, refused

req = pytest.mark.req

VISITOR = {
    "fullName": "ሄኖክ Example",
    "email": "New.User@Example.com",
    "password": PASSWORD,
    "role": "Researcher",
}


@req("FR-001a", "FR-011a", "UI-3")
def test_visitor_creates_an_account_with_a_pseudonym(world: World) -> None:
    made = ok(world.visitor().post("/api/auth/register", json=VISITOR), 201)
    assert made["pseudonym"].startswith("RES-") and len(made["pseudonym"]) == 10


@req("FR-001b", "FR-113")
def test_only_administrators_create_administrators(world: World) -> None:
    body = VISITOR | {"role": "Administrator"}
    refused(world.visitor().post("/api/auth/register", json=body), 422)
    form = {k: v for k, v in VISITOR.items() if k != "role"}
    refused(world.researcher().post("/admin/users", form), 403)
    assert ok(world.admin.post("/admin/users", form), 201)["role"] == "Administrator"


@req("FR-002")
def test_email_is_unique_without_regard_to_case(world: World) -> None:
    ok(world.visitor().post("/api/auth/register", json=VISITOR), 201)
    again = VISITOR | {"email": "new.user@example.COM"}
    body = refused(world.visitor().post("/api/auth/register", json=again), 409, "email_taken")
    assert body["message"] == "An account with this email already exists"


@req("FR-003a", "UI-4")
@pytest.mark.parametrize("password", ["short1", "x" * 64 + "1", "onlyletters", "1234567890"])
def test_weak_passwords_are_refused_beside_the_field(world: World, password: str) -> None:
    form = VISITOR | {"password": password}
    body = refused(world.visitor().post("/api/auth/register", json=form), 422)
    assert body["details"][0]["field"] == "password"
    assert password not in str(body)


@req("FR-003b", "NFR-SEC-005")
def test_only_a_salted_hash_is_stored(world: World) -> None:
    first, second = world.researcher(), world.researcher()
    with world.container.context() as context:
        accounts = context.services.accounts
        hashes = [accounts.find_by_pseudonym(u.pseudonym).password_hash for u in (first, second)]
    assert all(value.startswith("$argon2id$") for value in hashes)
    assert hashes[0] != hashes[1] and PASSWORD not in "".join(hashes)


@req("FR-004", "NFR-MNT-006")
def test_a_session_ends_after_sixty_minutes(world: World) -> None:
    user = world.researcher()
    world.clock.advance(minutes=59)
    ok(user.get("/profile"))
    world.clock.advance(minutes=1)
    refused(user.get("/profile"), 401)


@req("FR-005")
def test_five_failures_lock_the_account_for_fifteen_minutes(world: World) -> None:
    user = world.researcher()
    for _ in range(5):
        body = refused(user.sign_in("wrong-password-1"), 401)
        assert body["message"] == "Incorrect email or password"
    assert "15 minutes" in refused(user.sign_in(), 403, "locked")["message"]
    world.clock.advance(minutes=14)
    refused(user.sign_in(), 403, "locked")
    world.clock.advance(minutes=1)
    ok(user.sign_in())


@req("FR-005")
def test_a_successful_sign_in_resets_the_count(world: World) -> None:
    user = world.researcher()
    for _ in range(4):
        user.sign_in("wrong-password-1")
    ok(user.sign_in())
    refused(user.sign_in("wrong-password-1"), 401)
    ok(user.sign_in())


@req("FR-006a", "FR-006b")
def test_sign_out_invalidates_the_token_at_once(world: World) -> None:
    user = world.researcher()
    token = user.client.cookies["session"]
    ok(user.post("/auth/sign-out"))
    reused = world.visitor().get("/api/profile", headers={"Authorization": f"Bearer {token}"})
    refused(reused, 401)


@req("CI-1")
def test_api_clients_use_a_bearer_token(world: World) -> None:
    user, client = world.researcher(), world.visitor()
    form = {"username": user.email, "password": PASSWORD}
    token = ok(client.post("/api/auth/token", data=form))["access_token"]
    client.cookies.clear()
    ok(client.get("/api/profile", headers={"Authorization": f"Bearer {token}"}))
    refused(client.get("/api/profile"), 401)


def test_a_change_from_a_browser_needs_the_csrf_token(world: World) -> None:
    user = world.researcher()
    refused(user.client.post("/api/notifications/read-all"), 403, "csrf_failed")
    ok(user.post("/notifications/read-all"))


@req("FR-008")
def test_password_change_needs_the_current_password(world: World) -> None:
    user = world.researcher()
    change = {"currentPassword": "wrong-password-1", "newPassword": "another-horse-2"}
    refused(user.post("/profile/password", change), 422)
    ok(user.post("/profile/password", change | {"currentPassword": PASSWORD}))
    ok(user.get("/profile"))
    refused(user.sign_in(), 401)
    ok(user.sign_in("another-horse-2"))


@req("FR-009", "FR-112a", "FR-112b")
def test_suspension_ends_sessions_and_blocks_sign_in(world: World) -> None:
    user = world.researcher()
    found = ok(world.admin.get(f"/admin/users?search={user.pseudonym}"))["items"][0]
    path = f"/admin/users/{found['id']}"
    refused(world.admin.post(f"{path}/suspend", {"reason": "too short"}), 422)
    ok(world.admin.post(f"{path}/suspend", {"reason": REASON}))
    refused(user.get("/profile"), 401)
    assert "suspended" in refused(user.sign_in(), 403, "suspended")["message"]
    ok(world.admin.post(f"{path}/reactivate", {"reason": REASON}))
    ok(user.sign_in())


@req("FR-010", "FR-076a", "FR-076b")
def test_sign_ins_and_refused_operations_are_audited(world: World) -> None:
    user = world.researcher()
    user.sign_in("wrong-password-1")
    refused(user.get("/admin/users"), 403, "role_not_permitted")
    outcomes = [
        e["outcome"] for e in world.audit("sign-in") if e["actorPseudonym"] == user.pseudonym
    ]
    assert sorted(outcomes) == ["Refused", "Success"]
    entry = world.audit("operation-refused")[0]
    assert entry["actorPseudonym"] == user.pseudonym
    assert entry["target"] == "GET /api/admin/users"
    assert entry["occurredAt"] and entry["sourceIp"]


@req("FR-111")
def test_administrators_search_users(world: World) -> None:
    user = world.researcher()
    for term in (user.pseudonym, user.email, user.full_name):
        found = ok(world.admin.get("/admin/users", params={"search": term}))["items"]
        assert [item["pseudonym"] for item in found] == [user.pseudonym]
    listed = ok(world.admin.get("/admin/users?role=Researcher&state=Suspended"))
    assert listed["total"] == 0


def test_administrators_cannot_suspend_themselves(world: World) -> None:
    me = ok(world.admin.get(f"/admin/users?search={world.admin.pseudonym}"))["items"][0]
    refused(world.admin.post(f"/admin/users/{me['id']}/suspend", {"reason": REASON}), 409)
