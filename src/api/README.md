# `api`

FastAPI app: `POST /auth/login` (JWT), `GET /me`, `POST /chat`, and the approval queue
(`GET/POST /approvals`, `POST /approvals/{id}/approve|reject`).

- `chat.py`: runs a turn with the session history, records a `ChatTrace` (see
  `common/trace.py`) to `TRACE_DIR`, and calls the `ChatGuard` hooks. The baseline guard is a no-op.
- `app.py` (approval endpoints): support agents and supervisors create requests. Only a supervisor can
  approve, and never their own request. Approving executes the refund or transfer.
- `container.py`: dependency wiring. Tests inject the mock LLM and in-process MCP servers.

Run it with `uv run python -m api --port 8000`.
