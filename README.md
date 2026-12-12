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

## Tech stack

- Python, FastAPI
- PostgreSQL (application records; never raw training data)
- Integrates with [contracts](https://github.com/dataset-provenance-platform/contracts) and [federated-learning](https://github.com/dataset-provenance-platform/federated-learning)

## Getting started (planned)

Implementation is in progress. Intended steps:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

A `.env.example` will document the database URL, blockchain node URL, and related settings. Secrets and keys are kept out of version control.

---

Part of the [Dataset Provenance & Licensing Platform](https://github.com/dataset-provenance-platform).
Team: Abel Guta, Derartu Nigatu, Eden Zewdu, Henok Asaye, Hermela Andargie, Lensa Yadesa · Advisor: Dr. Elfelious Getachew · School of Information and Technology Engineering, Addis Ababa University.
