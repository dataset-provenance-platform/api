#!/usr/bin/env python3
"""Sets up and starts the whole platform on this computer.

    python3 deploy/setup.py                 three data-owner nodes and demo accounts
    python3 deploy/setup.py --with-datasets also registers one dataset for each owner
    python3 deploy/setup.py --nodes 5       five nodes; needs more memory

It needs Docker and Python 3.10 or newer, and nothing else. Running it again keeps all keys,
accounts and data. The folders `contracts`, `federated-learning` and `web` must stand beside
this repository.
"""

import argparse
import base64
import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DEPLOY = Path(__file__).resolve().parent
ENV_FILE = DEPLOY / ".env"
ACCOUNTS_FILE = DEPLOY / "demo-accounts.txt"
ALL_NODES = range(1, 6)
PROJECT = "provenance-platform"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--nodes", type=int, choices=(3, 5), default=3)
    parser.add_argument("--with-datasets", action="store_true")
    parser.add_argument(
        "--source",
        choices=("auto", "masakhanews", "synthetic"),
        default="auto",
        help="auto uses generated data when the public dataset cannot be downloaded",
    )
    options = parser.parse_args()

    settings = load_settings()
    step("Building the images. The first time takes a while.")
    compose("--profile", "five-nodes", "--profile", "setup", "build", "--quiet")
    if not in_data_container("test -f /data/evaluation/dataset.json"):
        step("Preparing the data")
        prepare_data(options.source)
    # Plain parts exist only until every node has encrypted its own.
    if in_data_container("ls /data/parts/*.csv"):
        step("Encrypting one part of the data on each node")
        encrypt_parts()
    step("Starting the services")
    profile = ("--profile", "five-nodes") if options.nodes == 5 else ()
    compose(*profile, "up", "--detach", "--wait")

    address = f"http://127.0.0.1:{settings['WEB_PORT']}"
    step("Creating the demo accounts and registering the nodes")
    platform = Platform(address, settings)
    platform.create_demo(options.nodes)
    if options.with_datasets:
        step("Registering one dataset for each owner")
        platform.register_datasets(options.nodes)
    ACCOUNTS_FILE.write_text(platform.account_list())
    ACCOUNTS_FILE.chmod(0o600)
    print(f"\nReady at {address}\nAccounts and passwords: {ACCOUNTS_FILE}")


# Settings


def load_settings() -> dict[str, str]:
    """The settings in deploy/.env, created with random development keys the first time.

    A newer version may need more settings. They are added, and the others stay as they are.
    """
    if not ENV_FILE.exists():
        ENV_FILE.touch(mode=0o600)
        ENV_FILE.write_text("# Development keys of this computer. Never commit or share.\n")
    stored = (line.partition("=") for line in ENV_FILE.read_text().splitlines() if "=" in line)
    settings = {name: value for name, _, value in stored}
    missing = {name: value for name, value in new_settings().items() if name not in settings}
    if missing:
        with ENV_FILE.open("a") as file:
            file.writelines(f"{name}={value}\n" for name, value in missing.items())
        settings |= missing
    # The same rule as in Docker Compose: the environment has priority.
    return settings | {name: os.environ[name] for name in settings if name in os.environ}


def new_settings() -> dict[str, str]:
    settings = {
        "WEB_PORT": "3000",
        "CLOCK_OFFSET_SECONDS": "0",
        "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
        "PLATFORM_PRIVATE_KEY": "0x" + secrets.token_hex(32),
        "NODE_KEY_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        # Losing it makes the researchers' own models unreadable.
        "MODEL_ENCRYPTION_KEY": base64.b64encode(secrets.token_bytes(32)).decode(),
        "AGGREGATION_KEY": secrets.token_urlsafe(32),
        "EVALUATOR_KEY": secrets.token_urlsafe(32),
        "ADMIN_NAME": "Platform Administrator",
        "ADMIN_EMAIL": "admin@example.com",
        "ADMIN_PASSWORD": new_password(),
        "DEMO_PASSWORD": new_password(),
    }
    for number in ALL_NODES:
        settings[f"NODE_{number}_ID"] = str(uuid.uuid4())
        settings[f"NODE_{number}_API_KEY"] = secrets.token_urlsafe(32)
        settings[f"NODE_{number}_DATASET_KEY"] = base64.b64encode(secrets.token_bytes(32)).decode()
    return settings


def new_password() -> str:
    # The rules ask for at least one letter and one digit.
    return f"{secrets.token_hex(6)}-a1"


# Docker


def compose(*arguments: str, check: bool = True, quiet: bool = False) -> bool:
    command = ["docker", "compose", "--file", str(DEPLOY / "compose.yaml"), *arguments]
    output = subprocess.DEVNULL if quiet else None
    result = subprocess.run(command, stdout=output, stderr=output, check=False)
    if check and result.returncode:
        raise SystemExit(f"This command failed: {' '.join(command)}")
    return result.returncode == 0


def in_data_container(command: str) -> bool:
    """Whether a shell command succeeds in the container that prepares the data."""
    arguments = ("run", "--rm", "prepare-data", "sh", "-c", command)
    return compose(*arguments, check=False, quiet=True)


def prepare_data(source: str) -> None:
    command = ("python", "-m", "scripts.prepare_data", "--folder", "/data", "--source", source)
    compose("run", "--rm", "prepare-data", *command)


def encrypt_parts() -> None:
    volume = f"{PROJECT}_plain-parts:/plain:ro"
    for number in ALL_NODES:
        files = [f"/plain/{name}-{number}.csv" for name in ("amharic-news", "generated-topics")]
        command = ("python", "-m", "scripts.add_dataset", *files)
        compose("run", "--rm", "--no-deps", "--volume", volume, f"node-{number}", *command)
    in_data_container("rm /data/parts/*.csv")


# Demo accounts, through the same API that the web application uses


class Platform:
    def __init__(self, address: str, settings: dict[str, str]) -> None:
        self._address, self._settings = address, settings
        self._password = settings["DEMO_PASSWORD"]
        self._people: list[tuple[str, str, str]] = []

    def create_demo(self, nodes: int) -> None:
        admin = self._token(self._settings["ADMIN_EMAIL"], self._settings["ADMIN_PASSWORD"])
        registered = {node["name"] for node in self._call("GET", "/api/admin/nodes", token=admin)}
        for number in range(1, nodes + 1):
            pseudonym = self._account(f"owner{number}", f"Demo Owner {number}", "Dataset Owner")
            if f"Node {number}" not in registered:
                node = {
                    "name": f"Node {number}",
                    "baseUrl": f"http://node-{number}:7000",
                    "apiKey": self._settings[f"NODE_{number}_API_KEY"],
                    "ownerPseudonym": pseudonym,
                }
                self._call("POST", "/api/admin/nodes", node, token=admin)
        self._account("researcher", "Demo Researcher", "Researcher")

    def register_datasets(self, nodes: int) -> None:
        for number in range(1, nodes + 1):
            token = self._token(f"owner{number}@example.com", self._password)
            node = self._call("GET", "/api/nodes/mine", token=token)[0]
            license_id = self._call("GET", "/api/licenses", token=token)[0]["id"]
            dataset = {
                "nodeId": node["id"],
                "datasetHandle": f"amharic-news-{number}.csv",
                "title": f"የአማርኛ ዜና ምደባ {number}",
                "description": "Amharic news articles, each labeled with its topic. "
                f"This is part {number} of a public dataset, divided for the demonstration.",
                "languages": ["Amharic"],
                "subjectCode": "news-media",
                "taskType": "Text classification",
                "provenanceNotes": "Taken from the Amharic part of a public news dataset or, "
                "without a network, generated. Divided into equal parts by the setup script.",
                "declaredOwnerName": f"Demo Owner {number}",
                "licenseTemplateId": license_id,
            }
            try:
                self._call("POST", "/api/datasets", dataset, token=token)
            except HTTPError as error:
                # An earlier start already registered it.
                if error.code != 409:
                    raise

    def account_list(self) -> str:
        rows = [
            ("Administrator", self._settings["ADMIN_EMAIL"], self._settings["ADMIN_PASSWORD"]),
            *((role, email, self._password) for role, email, _ in self._people),
        ]
        lines = [f"{role:<16}{email:<30}{password}" for role, email, password in rows]
        return "Demo accounts of this computer\n\n" + "\n".join(lines) + "\n"

    def _account(self, name: str, full_name: str, role: str) -> str:
        email = f"{name}@example.com"
        form = {"fullName": full_name, "email": email, "password": self._password, "role": role}
        try:
            self._call("POST", "/api/auth/register", form)
        except HTTPError as error:
            if error.code != 409:
                raise
        token = self._token(email, self._password)
        pseudonym = self._call("GET", "/api/profile", token=token)["pseudonym"]
        self._people.append((role, email, pseudonym))
        return pseudonym

    def _token(self, email: str, password: str) -> str:
        form = urlencode({"username": email, "password": password}).encode()
        request = Request(f"{self._address}/api/auth/token", form, method="POST")
        return self._send(request)["access_token"]

    def _call(self, method: str, path: str, body: dict | None = None, token: str = ""):
        request = Request(self._address + path, method=method)
        request.add_header("Content-Type", "application/json")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        if body is not None:
            request.data = json.dumps(body).encode()
        return self._send(request)

    @staticmethod
    def _send(request: Request):
        try:
            with urlopen(request, timeout=30) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code != 409:
                print(error.read().decode(), file=sys.stderr)
            raise


def step(text: str) -> None:
    print(f"\n{time.strftime('%H:%M:%S')}  {text}", flush=True)


if __name__ == "__main__":
    main()
