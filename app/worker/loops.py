"""The recurring tasks of the worker. Each unit of work has its own transaction."""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from app.core.config import Settings
from app.core.context import Container

logger = logging.getLogger(__name__)


def send_transactions(container: Container) -> None:
    """Write saved blockchain records to the contract, each dataset's records in order."""
    handled: set[uuid.UUID] = set()
    while True:
        with container.context() as context:
            due = [item for item in context.services.outbox.due() if item not in handled]
        if not due:
            return
        for record_id in due:
            handled.add(record_id)
            with container.context() as context:
                ready = context.services.outbox.prepare(record_id)
            if ready:
                with container.context() as context:
                    context.services.outbox.submit(record_id)


def run_jobs(container: Container) -> None:
    """Follow running jobs, stop ended ones and start queued ones."""
    with container.context() as context:
        running = context.services.job_runner.running()
    for job_id in running:
        with container.context() as context:
            context.services.job_runner.follow(job_id)
    with container.context() as context:
        to_stop = context.services.job_runner.to_stop()
    for job_id in to_stop:
        with container.context() as context:
            context.services.job_runner.stop(job_id)
    with container.context() as context:
        ready = context.services.job_runner.dispatchable()
    for job_id in ready:
        with container.context() as context:
            context.services.job_runner.dispatch(job_id)


def run_evaluations(container: Container) -> None:
    with container.context() as context:
        waiting = context.services.evaluation.waiting()
    for evaluation_id in waiting:
        with container.context() as context:
            context.services.evaluation.advance(evaluation_id)


def keep_house(container: Container) -> None:
    """Expire requests and end account locks."""
    with container.context() as context:
        context.services.requests.expire_due()
        context.services.accounts.unlock_expired()


def check_health(container: Container) -> None:
    with container.context() as context:
        context.services.admin.check_components()


@dataclass(frozen=True)
class Task:
    name: str
    run: Callable[[Container], None]
    interval_seconds: float


def tasks(settings: Settings) -> list[Task]:
    return [
        Task("transactions", send_transactions, settings.chain_poll_seconds),
        Task("jobs", run_jobs, settings.job_poll_seconds),
        Task("evaluations", run_evaluations, settings.job_poll_seconds),
        Task("housekeeping", keep_house, settings.housekeeping_interval_seconds),
        Task("health", check_health, settings.health_interval_seconds),
    ]
