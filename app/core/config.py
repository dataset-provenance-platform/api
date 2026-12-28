"""Every environment-specific value, read from the environment or an ignored .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    # Shifts the platform clock, so expiry rules can be demonstrated without waiting.
    clock_offset_seconds: int = 0

    # Sessions and sign-in
    session_minutes: int = 60
    max_failed_sign_ins: int = 5
    lock_minutes: int = 15
    cookie_secure: bool = False

    # Blockchain
    chain_rpc_url: str
    chain_id: int = 31337
    contract_address: str = ""
    contract_address_file: Path | None = None
    # The second contract keeps the owners' decisions about researchers' own models.
    model_contract_address: str = ""
    model_contract_address_file: Path | None = None
    platform_private_key: SecretStr
    chain_poll_seconds: float = 1.0
    chain_retry_delays: tuple[int, ...] = (2, 4, 8)

    # Data-owner nodes
    node_key_encryption_key: SecretStr
    job_token_private_key_file: Path
    job_token_minutes: int = 5
    node_timeout_seconds: float = 8.0
    allow_insecure_http: bool = True

    # Researchers' own models: encrypts them in the database, and their results (32 bytes, Base64)
    model_encryption_key: SecretStr

    # Training services
    aggregation_url: str
    aggregation_key: SecretStr
    aggregation_flower_address: str
    evaluator_url: str
    evaluator_key: SecretStr
    fl_round_timeout_seconds: int = 300

    # Jobs
    artifact_dir: Path = Path("var/artifacts")
    default_max_runtime_minutes: int = 60
    dispatch_retry_seconds: int = 60
    dispatch_give_up_seconds: int = 600
    running_grace_seconds: int = 120
    job_poll_seconds: float = 2.0

    # Requests
    pending_request_days: int = 14

    health_interval_seconds: float = 15.0
    housekeeping_interval_seconds: float = 15.0
    log_level: str = "INFO"

    def contract_addresses(self) -> tuple[str, str]:
        """The registry and the model contract. Empty when a contract is not deployed yet."""
        return (
            _address(self.contract_address, self.contract_address_file),
            _address(self.model_contract_address, self.model_contract_address_file),
        )


def _address(address: str, file: Path | None) -> str:
    """From the environment, or from the file written by the deploy script."""
    if not address and file and file.exists():
        return file.read_text().strip()
    return address


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
