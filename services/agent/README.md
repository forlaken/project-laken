# laken-agent

Creative Director agent for Project Laken. It turns chat into validated `WorldPatch` operations on a versioned World Graph.

```
load_context → route ─┬─ answer → END
                      ├─ clarify (interrupt) → load_context
                      └─ draft_patch → validate ─┬─ retry draft (max 3)
                                                 ├─ confirm (interrupt, destructive ops only)
                                                 └─ commit (new world version) → respond
```

- **Working memory:** LangGraph checkpoints in Postgres (`AsyncPostgresSaver`), one thread per project conversation.
- **World Graph:** immutable snapshot per version in `world_versions`, plus projection tables (`world_zones`, `world_entities`, …). Rollback creates a new version.
- **Semantic memory:** pgvector for locked rules and a hybrid (vector + full-text) prop library search.

## Generate game

`POST /projects/{id}/generate` (the "Generate game" button) starts a background job that compiles the current
world version into `world_manifest.json` (`manifest.py`): exact positions for every entity, a prop-library model
or a placeholder for each, zone terrain and spawn points. The job and its manifest are stored in
`generation_jobs`; read them with `GET /projects/{id}/jobs/latest` and `GET /projects/{id}/jobs/{job_id}/manifest`.

## Run locally

```bash
docker compose up -d                  # from repo root: Postgres+pgvector, Valkey
cd services/agent
uv sync
export GEMINI_API_KEY=...             # or GOOGLE_API_KEY
uv run laken-agent seed-props         # embed the starter prop library
uv run laken-agent chat               # REPL: /world, /history, /rollback N, /quit
uv run laken-agent serve              # FastAPI on :8000
```

Settings come from env vars prefixed `LAKEN_` (see `config.py`), e.g. `LAKEN_CHAT_MODEL`, `LAKEN_DATABASE_URL`.

## Tests

```bash
uv run pytest        # Postgres tests are skipped unless docker compose is up
uv run ruff check src tests
```
