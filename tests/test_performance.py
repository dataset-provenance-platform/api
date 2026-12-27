"""Response times with the evaluation profile: 100 registered datasets and one active user."""

import time

import pytest

from app.core.states import ChainState
from tests.world import World, ok

LIMIT_SECONDS = 5


@pytest.mark.req("NFR-PERF-001")
def test_catalog_pages_answer_within_five_seconds(world: World) -> None:
    owner, researcher = world.owner(), world.researcher()
    dataset_ids = [ok(owner.user.post("/datasets", owner.form()), 202)["id"] for _ in range(100)]
    while world.chain_records(ChainState.PENDING):
        world.work()

    paths = [f"/catalog?keyword=news&page={number % 5 + 1}" for number in range(10)]
    paths += [f"/catalog/{dataset_id}" for dataset_id in dataset_ids[::10]]
    seconds = []
    for path in paths:
        started = time.perf_counter()
        ok(researcher.get(path))
        seconds.append(time.perf_counter() - started)
    assert ok(researcher.get("/catalog"))["total"] == 100
    assert sum(value <= LIMIT_SECONDS for value in seconds) >= 0.9 * len(seconds)
