# Contributing

## Workflow

1. Branch from `main`: `feature/<name>` or `fix/<name>`.
2. Keep each pull request to one service where possible.
3. Open a pull request into `main`. **Merging deploys to production** (Render auto-deploy), so merge only when the checklist below passes.

## Pull request checklist

- [ ] The service starts locally: `uvicorn main:app --reload`, and `/docs` loads.
- [ ] `/health` returns 200.
- [ ] Endpoints you touched return the documented shape (try them in `/docs`).
- [ ] If a request or response changed:
  - [ ] [docs/API.md](docs/API.md) is updated.
  - [ ] The frontend team is told **before** merging, because the frontend consumes these fields directly.
- [ ] If a formula or threshold changed, [docs/MODELS.md](docs/MODELS.md) is updated.
- [ ] No secrets, `.env` files or virtual environments are committed.

## Conventions

**API design**
- Additive changes only on existing endpoints. Add new fields and keep old ones. Breaking changes need a new path (e.g. `/api/v2/...`).
- Use real HTTP status codes: 400 for bad input, 502 for an upstream failure, 503 when not ready. Never return a fabricated value to hide an error.
- Every service keeps a `/health` endpoint that reports each upstream source.
- Mark derived or fallback data explicitly (`*_live: false`, `source: "snapshot"`).

**Python**
- Python 3.12, FastAPI with Pydantic response models, type hints on public functions.
- Catch specific exceptions and log them. No bare `except:`.
- Network calls must have timeouts, and must never block startup.
- `snake_case` for functions and variables; constants in `UPPER_CASE` at the top of the module.

**Dependencies**
- Add a package to the `requirements.txt` of the service that uses it, and only that one.
- PyTorch must come from the CPU index (`--extra-index-url https://download.pytorch.org/whl/cpu`).

**Data honesty**
- Anything simulated, rule-based or experimental is labelled as such in the response and in the docs.

## Commit messages

Imperative mood, describing the change: `Add proton flux to satellite metadata`, `Fix Kp parser for new NOAA format`.
