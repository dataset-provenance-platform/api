# api

Backend REST API for the **Dataset Provenance & Licensing Platform**.

It is the core of the system and the broker between data owners and researchers.

## Responsibilities

- **Authentication and role-based access** for owners, researchers, and administrators.
- **Dataset registration** with a SHA-256 metadata fingerprint.
- **Duplicate prevention** — block a submission when its fingerprint, or key identifying fields (such as title and declared owner), matches a dataset already registered.
- **Brokered, anonymous workflow** — relay access requests and owner decisions between the two sides so neither learns the other's identity.
- **Provenance recording** — write dataset identifiers, fingerprints, license references, and approval events to the smart contracts.
- **Training coordination** — trigger and track the Compute-to-Data / Federated Learning jobs after approval.
- **Researchers' own models** — check a design, store it encrypted, ask the owner for permission, and send it to a node so that only that node can read it.

## Tech stack

- Python, FastAPI
- SQLAlchemy, Alembic and PostgreSQL (application records; never raw training data)
- web3.py for the smart contract
- Integrates with [contracts](https://github.com/dataset-provenance-platform/contracts) and [federated-learning](https://github.com/dataset-provenance-platform/federated-learning)

## Run the whole platform

You need Docker, Python 3.10 or newer, and the repositories `contracts`, `federated-learning` and
`web` cloned beside this one.

```bash
python3 deploy/setup.py --with-datasets
```

The script creates random development keys, prepares the Amharic data, encrypts one part on each of
three data-owner nodes, deploys the smart contracts and starts everything. The site is then at
<http://127.0.0.1:3000>, and `deploy/demo-accounts.txt` lists the demo accounts. Running the script
again keeps all keys and data. Keep a copy of `MODEL_ENCRYPTION_KEY` from `deploy/.env`: without it,
nobody can read the researchers' own models any more.

| Task | Command, in `deploy/` |
|---|---|
| Stop, keep all data | `docker compose --profile five-nodes stop` |
| Start again | `python3 setup.py` |
| Read the log of a service | `docker compose logs -f worker` |
| Five nodes instead of three | `python3 setup.py --nodes 5` |
| Generated data, without a download (first start only) | `python3 setup.py --source synthetic` |
| Show expiry rules without waiting | `CLOCK_OFFSET_SECONDS=2592000 docker compose up -d` |
| Delete everything, including the chain | `docker compose --profile five-nodes --profile setup down --volumes` |

`python3 setup.py` also sets the clock back to normal. Requests that expired meanwhile stay expired.

Only the web application is published, and only on this computer. The API documentation is at
<http://127.0.0.1:3000/api/docs>.

## Work on the API

```bash
uv sync
cp .env.example .env            # and fill it in
uv run alembic upgrade head
uv run python -m app.install    # reference data and the first Administrator
uv run uvicorn app.main:create_app --factory --reload
uv run python -m app.worker     # in a second terminal
```

Tests need an empty PostgreSQL server. The live-chain test also needs `npm ci` in `../contracts`.

```bash
docker run --rm -d --name test-db -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test \
  -p 127.0.0.1:55432:5432 --tmpfs /var/lib/postgresql/data postgres:16-alpine
uv run pytest -n 4
uv run ruff check . && uv run ruff format --check .
```

After changing an endpoint, update the web client:
`uv run python -m app.export_openapi ../web/openapi.json`, then `npm run generate-api` in `web`.

## Structure

One application with modules, not microservices. Each request goes
`router → service → repository or model`, inside one database transaction.

| Folder | Content |
|---|---|
| `app/core` | Settings, clock, sessions, permissions, errors, states and their transitions |
| `app/modules/<feature>` | Router, service, schemas and tables of one feature |
| `app/integrations` | Clients for the chain, the nodes, the aggregation server and the evaluator |
| `app/worker` | Background work: chain records, job dispatch and monitoring, expiry, health checks |
| `migrations` | Database migrations |
| `deploy` | Docker Compose file and setup script |

`app/core/sealing.py` and `design.py`, `package.py` and `pytorch_code.py` in `app/modules/own_models`
also exist in `federated-learning`, because the nodes check a model again. A test compares the copies.

Rules that keep it maintainable: permissions are declared on every route and denied by default;
modules use each other only through services; the time comes only from `core/clock.py`; a chain
record is saved in the same transaction as the change it describes, and the worker sends it.

## Before a public deployment

Put a TLS reverse proxy in front of the web application. It must replace the `X-Forwarded-For`
header with the visitor's address, because the audit log stores it. Set `COOKIE_SECURE=true` and
`ALLOW_INSECURE_HTTP=false`, and give nodes on other computers HTTPS addresses and the Flower
certificates (see `federated-learning`).

---

Part of the [Dataset Provenance & Licensing Platform](https://github.com/dataset-provenance-platform).
Team: Abel Guta, Derartu Nigatu, Eden Zewdu, Henok Asaye, Hermela Andargie, Lensa Yadesa · Advisor: Dr. Elfelious Getachew · School of Information and Technology Engineering, Addis Ababa University.
