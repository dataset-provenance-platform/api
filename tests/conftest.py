import os
from base64 import b64encode
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import Engine, create_engine, make_url, text

import app.models  # noqa: F401
from app.core.clock import ManualClock
from app.core.config import Settings
from app.core.context import Container
from app.core.database import Base, make_engine
from app.core.security import JobTokenSigner, ModelBox, SecretBox
from app.install import install_reference_data
from app.main import create_app
from app.modules.accounts.schemas import AdministratorCreation
from tests.fakes import FakeAggregation, FakeChain, FakeEvaluator, FakeNodes
from tests.world import PASSWORD, World

DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+pg8000://postgres:test@127.0.0.1:55432/test"
)
ADMIN_EMAIL = "admin@private.example"


@pytest.fixture(scope="session")
def database_url(worker_id: str) -> str:
    """An empty database of its own for each parallel test process."""
    url = make_url(DATABASE_URL)
    name = f"{url.database}_{worker_id}"
    server = create_engine(url, isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {name}"))
    server.dispose()
    return url.set(database=name).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    """A database built by the real migration."""
    engine = make_engine(database_url)
    os.environ["DATABASE_URL"] = database_url
    command.upgrade(Config("alembic.ini"), "head")
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def signing_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


@pytest.fixture
def container(engine: Engine, signing_key: Ed25519PrivateKey, tmp_path: Path) -> Container:
    with engine.begin() as connection:
        # Skips the append-only trigger, which only a database superuser can do.
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        names = ", ".join(table.name for table in Base.metadata.sorted_tables)
        connection.execute(text(f"TRUNCATE {names}"))
    encryption_key = Fernet.generate_key().decode()
    model_key = b64encode(os.urandom(32)).decode()
    settings = Settings(
        _env_file=None,
        database_url=engine.url.render_as_string(hide_password=False),
        chain_rpc_url="http://unused",
        platform_private_key="0x" + "11" * 32,
        node_key_encryption_key=encryption_key,
        model_encryption_key=model_key,
        job_token_private_key_file=tmp_path / "unused.pem",
        aggregation_url="http://unused",
        aggregation_key="unused",
        aggregation_flower_address="aggregation:8080",
        evaluator_url="http://unused",
        evaluator_key="unused",
        artifact_dir=tmp_path / "artifacts",
    )
    pem = signing_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    clock = ManualClock()
    return Container(
        settings=settings,
        engine=engine,
        clock=clock,
        chain=FakeChain(clock),
        nodes=FakeNodes(),
        aggregation=FakeAggregation(),
        evaluator=FakeEvaluator(),
        job_tokens=JobTokenSigner(pem, settings.job_token_minutes),
        secret_box=SecretBox(encryption_key),
        model_box=ModelBox(model_key),
    )


@pytest.fixture
def world(container: Container) -> World:
    with container.context() as context:
        install_reference_data(context)
        admin = context.services.accounts.create_administrator(
            AdministratorCreation(
                full_name="Root Administrator", email=ADMIN_EMAIL, password=PASSWORD
            )
        )
        pseudonym = admin.pseudonym
    return World(create_app(container), container, (ADMIN_EMAIL, pseudonym))
