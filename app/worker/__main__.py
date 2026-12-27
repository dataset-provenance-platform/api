"""The background worker: `python -m app.worker`.

One worker runs at a time, guarded by a database lock. Every task has its own thread, so a
slow node cannot delay blockchain writes.
"""

import logging
import signal
import threading
import time

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.context import Container, build_container
from app.worker.loops import Task, tasks

logger = logging.getLogger("app.worker")
WORKER_LOCK = 7_301_002
RETRY_SECONDS = 3


def repeat(task: Task, container: Container, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            task.run(container)
        except Exception:
            # One failed run must not end the task; the next run tries again.
            logger.exception("The task %s failed", task.name)
        stop.wait(task.interval_seconds)


def hold_lock(container: Container, stop: threading.Event) -> None:
    """Run the tasks while this process holds the worker lock."""
    with container.engine.connect() as connection:
        if not connection.scalar(text(f"SELECT pg_try_advisory_lock({WORKER_LOCK})")):
            logger.warning("Another worker is running; waiting")
            return
        connection.commit()
        logger.info("Worker started")
        lost = threading.Event()
        threads = [
            threading.Thread(target=repeat, args=(task, container, lost), name=task.name)
            for task in tasks(container.settings)
        ]
        for thread in threads:
            thread.start()
        try:
            while not stop.wait(RETRY_SECONDS):
                # Fails when the database restarted, which also released the lock.
                connection.execute(text("SELECT 1"))
                connection.commit()
        finally:
            lost.set()
            for thread in threads:
                thread.join()


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    container = build_container(settings)
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    while not stop.is_set():
        try:
            hold_lock(container, stop)
        except (SQLAlchemyError, OSError):
            logger.exception("The database does not respond")
        time.sleep(0 if stop.is_set() else RETRY_SECONDS)


if __name__ == "__main__":
    main()
