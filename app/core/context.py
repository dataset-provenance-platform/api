"""What every service needs: the database session, the caller, the clock and the gateways."""

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.database import make_engine, make_session_factory
from app.core.security import JobTokenSigner, ModelBox, SecretBox
from app.core.states import Role
from app.integrations.chain import ChainGateway, UnconfiguredChain, Web3Chain
from app.integrations.nodes import HttpNodeGateway, NodeGateway
from app.integrations.training import (
    AggregationGateway,
    EvaluatorGateway,
    HttpAggregationGateway,
    HttpEvaluatorGateway,
)

if TYPE_CHECKING:
    from app.services import Services

logger = logging.getLogger("app")


@dataclass
class Container:
    """Long-lived objects, created once per process. Tests replace the gateways."""

    settings: Settings
    engine: Engine
    clock: Clock
    chain: ChainGateway
    nodes: NodeGateway
    aggregation: AggregationGateway
    evaluator: EvaluatorGateway
    job_tokens: JobTokenSigner
    secret_box: SecretBox
    model_box: ModelBox
    sessions: sessionmaker[Session] = field(init=False)

    def __post_init__(self) -> None:
        self.sessions = make_session_factory(self.engine)

    @contextmanager
    def context(
        self,
        *,
        actor: "Actor | None" = None,
        source_ip: str | None = None,
        correlation_id: str | None = None,
    ) -> Iterator["Context"]:
        """One unit of work: committed when it succeeds, rolled back when it fails."""
        with self.sessions() as session, session.begin():
            yield Context(
                container=self,
                session=session,
                actor=actor,
                source_ip=source_ip,
                correlation_id=correlation_id or str(uuid.uuid4()),
            )


@dataclass(frozen=True)
class Actor:
    """The signed-in caller."""

    account_id: uuid.UUID
    role: Role
    pseudonym: str
    session_id: uuid.UUID


@dataclass
class Context:
    container: Container
    session: Session
    correlation_id: str
    actor: Actor | None = None
    source_ip: str | None = None

    @property
    def settings(self) -> Settings:
        return self.container.settings

    @property
    def now(self) -> datetime:
        return self.container.clock.now()

    @property
    def caller(self) -> Actor:
        """The signed-in caller. Services use it for ownership checks."""
        if self.actor is None:
            raise RuntimeError("This operation needs a signed-in caller")
        return self.actor

    @contextmanager
    def separate(self) -> Iterator["Context"]:
        """A second unit of work that is kept even when this one fails, e.g. for refusals."""
        with self.container.context(
            actor=self.actor, source_ip=self.source_ip, correlation_id=self.correlation_id
        ) as context:
            yield context

    @cached_property
    def services(self) -> "Services":
        from app.services import Services  # services depend on this module

        return Services(self)


def build_container(settings: Settings) -> Container:
    address, model_address = settings.contract_addresses()
    chain: ChainGateway = (
        Web3Chain(
            settings.chain_rpc_url,
            settings.chain_id,
            address,
            settings.platform_private_key.get_secret_value(),
            model_address,
        )
        if address
        else UnconfiguredChain()
    )
    timeout = settings.node_timeout_seconds
    Path(settings.artifact_dir).mkdir(parents=True, exist_ok=True)
    return Container(
        settings=settings,
        engine=make_engine(settings.database_url),
        clock=SystemClock(settings.clock_offset_seconds),
        chain=chain,
        nodes=HttpNodeGateway(timeout),
        aggregation=HttpAggregationGateway(
            settings.aggregation_url, settings.aggregation_key.get_secret_value(), timeout
        ),
        evaluator=HttpEvaluatorGateway(
            settings.evaluator_url, settings.evaluator_key.get_secret_value(), timeout
        ),
        job_tokens=JobTokenSigner(
            settings.job_token_private_key_file.read_text(), settings.job_token_minutes
        ),
        secret_box=SecretBox(settings.node_key_encryption_key.get_secret_value()),
        model_box=ModelBox(settings.model_encryption_key.get_secret_value()),
    )
