import pytest

from tests.world import REASON, Owner, World, ok, refused

req = pytest.mark.req


@pytest.fixture
def shop(world: World) -> tuple[World, Owner]:
    owner = world.owner()
    owner.active_dataset(title="የስፖርት ዜና Sports news")
    world.clock.advance(minutes=1)
    owner.active_dataset(
        title="Health advice",
        languages=["English", "Somali"],
        subjectCode="health",
        datasetHandle="extra.csv",
        licenseTemplateId=ok(owner.user.get("/licenses"))[1]["id"],
    )
    return world, owner


def titles(world: World, query: str) -> list[str]:
    return [item["title"] for item in ok(world.admin.get(f"/catalog?{query}"))["items"]]


@req("FR-037", "FR-038", "FR-039", "FR-043")
def test_search_filter_and_sort(shop: tuple[World, Owner]) -> None:
    world, _ = shop
    sports, health = "የስፖርት ዜና Sports news", "Health advice"
    assert titles(world, "") == [health, sports]
    assert titles(world, "keyword=SPORTS") == [sports]
    assert titles(world, "keyword=ስፖርት") == [sports]
    assert titles(world, "keyword=%25") == []
    assert titles(world, "language=Somali") == [health]
    assert titles(world, "language=Amharic&subject=health") == []
    assert titles(world, "license=AR-INT&minExamples=251") == [health]
    assert titles(world, "sort=title") == [health, sports]
    assert titles(world, "sort=examples") == [health, sports]
    refused(world.admin.get(f"/catalog?keyword={'x' * 101}"), 422)


@req("FR-037", "UI-10")
def test_the_catalog_has_twenty_items_per_page(world: World) -> None:
    owner = world.owner()
    for _ in range(21):
        ok(owner.user.post("/datasets", owner.form()), 202)
    world.work()
    first, second = (ok(world.admin.get(f"/catalog?page={n}")) for n in (1, 2))
    assert (len(first["items"]), len(second["items"]), first["total"]) == (20, 1, 21)


@req("FR-013", "FR-040", "FR-041", "INV-10")
def test_results_and_pages_show_the_required_fields_only(shop: tuple[World, Owner]) -> None:
    world, owner = shop
    item = ok(world.admin.get("/catalog"))["items"][0]
    assert set(item) == {
        "id", "title", "excerpt", "languages", "subjectArea", "exampleCount", "licenseName",
        "ownerPseudonym", "versionNo", "registeredAt",
    }  # fmt: skip
    assert item["ownerPseudonym"] == owner.user.pseudonym and len(item["excerpt"]) <= 200
    page = ok(world.researcher().get(f"/catalog/{item['id']}"))
    assert page["labelNames"] and page["chain"]["transactionHash"]
    assert not {"declaredOwnerName", "nodeId", "nodeName", "datasetHandle"} & set(page)


@req("FR-042")
def test_the_request_button_depends_on_role_and_open_requests(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    path = f"/catalog/{owner.active_dataset()}"
    assert ok(researcher.get(path))["canRequest"] is True
    assert ok(owner.user.get(path))["canRequest"] is False
    ok(researcher.post("/requests", world.request_body(researcher, path.split("/")[-1])))
    page = ok(researcher.get(path))
    assert page["canRequest"] is False and "Pending" in page["openRequest"]["reason"]


LICENSE = {
    "code": "AR-TEST",
    "name": "Test license",
    "summary": "A license that exists only in tests.",
    "fullText": "The full text of a license that exists only in tests.",
    "attributionRequired": False,
    "publicationPermitted": True,
    "modelSharingPermitted": True,
}


@req("FR-045")
def test_installation_creates_the_three_templates(world: World) -> None:
    found = {
        item["code"]: (
            item["attributionRequired"], item["publicationPermitted"], item["modelSharingPermitted"]
        )
        for item in ok(world.admin.get("/admin/licenses"))
    }  # fmt: skip
    assert found == {
        "AR-ATTR": (True, True, False),
        "AR-OPEN": (True, True, True),
        "AR-INT": (True, False, False),
    }


@req("FR-044", "FR-046a", "FR-046b", "FR-047", "NFR-MNT-004")
def test_templates_are_versioned_and_retired(world: World) -> None:
    owner = world.owner()
    created = ok(world.admin.post("/admin/licenses", LICENSE), 201)
    refused(world.admin.post("/admin/licenses", LICENSE), 409, "template_code_taken")
    form = owner.form(licenseTemplateId=created["id"])
    dataset_id = owner.active_dataset(**form)
    terms = {k: v for k, v in LICENSE.items() if k != "code"} | {"name": "Renamed license"}
    newer = ok(world.admin.post("/admin/licenses/AR-TEST/versions", terms), 201)
    assert newer["version"] == 2
    ok(world.admin.post(f"/admin/licenses/{created['id']}/retire"))
    page = ok(world.researcher().get(f"/catalog/{dataset_id}"))
    assert (page["license"]["name"], page["license"]["version"]) == ("Test license", 1)
    body = refused(owner.user.post("/datasets", owner.form(licenseTemplateId=created["id"])), 422)
    assert body["message"] == "This license version is no longer offered"
    assert created["id"] not in [item["id"] for item in ok(owner.user.get("/licenses"))]


@req("FR-048a", "FR-048b", "FR-050", "FR-051")
def test_the_license_shows_a_generated_attribution(world: World) -> None:
    owner = world.owner()
    dataset_id = owner.active_dataset(title="Attributed data", additionalConditions="Be kind.")
    shown = ok(world.researcher().get(f"/catalog/{dataset_id}"))["license"]
    statement = shown["attributionStatement"]
    for part in ("Attributed data", "version 1", dataset_id, owner.user.pseudonym):
        assert part in statement
    assert owner.user.full_name not in statement
    assert shown["additionalConditions"] == "Be kind." and shown["fullText"]
    assert len(shown["conditions"]) == 3
    assert "original dataset is not released" in shown["originalDataNotice"]


@req("FR-049")
def test_the_license_reference_is_recorded_on_chain(world: World) -> None:
    owner = world.owner()
    dataset_id = owner.active_dataset()
    reference = ok(world.admin.get(f"/catalog/{dataset_id}"))["license"]["licenseReference"]
    assert world.chain.events[-1][1]["licenseRef"] == reference


@req("FR-115")
def test_inactive_subject_areas_stay_on_old_versions_only(world: World) -> None:
    owner = world.owner()
    ok(world.admin.post("/admin/subject-areas", {"code": "tourism", "name": "Tourism"}), 201)
    form = owner.form(subjectCode="tourism")
    dataset_id = owner.active_dataset(**form)
    ok(world.admin.put("/admin/subject-areas/tourism", {"name": "Tourism", "active": False}))
    refused(owner.user.post("/datasets", owner.form(subjectCode="tourism")), 422)
    edit = owner.edit_form(form, title="Tourism data, new title")
    ok(owner.user.post(f"/datasets/{dataset_id}/versions", edit), 202)


@req("FR-112c")
def test_datasets_of_a_suspended_owner_are_hidden(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    dataset_id = owner.active_dataset()
    form = world.request_body(researcher, dataset_id)
    account = ok(world.admin.get(f"/admin/users?search={owner.user.pseudonym}"))["items"][0]
    ok(world.admin.post(f"/admin/users/{account['id']}/suspend", {"reason": REASON}))
    assert ok(researcher.get("/catalog"))["total"] == 0
    refused(researcher.post("/requests", form), 410)
    ok(world.admin.post(f"/admin/users/{account['id']}/reactivate", {"reason": REASON}))
    ok(researcher.post("/requests", form), 201)
