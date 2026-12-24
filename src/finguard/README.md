# `finguard`: the gateway

FinGuard sits between the banking agent and its tools. It has two layers:

- **MCP proxy:** an MCP server that fronts the bank and partner MCP servers. It applies
  D1–D5 and D8 to every `tools/list` and `tools/call`.
- **API guardrails:** checks that run in `/chat` before the LLM (D6, D10) and before the
  response leaves the API (D7).

The agent code is the same in both modes. `FINGUARD_ENABLED=true` changes only where the
agent's MCP client connects and which `ChatGuard` the API uses.

```
/chat ─► FinGuardChatGuard.check_input (D10, D6) ─► agent ─► MCP client
                                                              │ gateway JWT (aud=finguard-gateway)
                                                              ▼
                         proxy.create_proxy_server ─► Gateway ─► Upstream("bank" | "partner")
                                                        │
                      D2 allowlist + args → D1 ownership → D8 egress → D2/D3 money
                      D4 pin/verify definition · D11 scoped token
                      D11 field filter · D7 redact + D5 spotlight/neutralize output
                                                        │
/chat ◄─ FinGuardChatGuard.check_output (D7) ◄──────────┘          audit.AuditLog (D9)
```

## Controls

| ID | Where | What it does | Block/hold message |
|----|-------|--------------|--------------------|
| D1 | `gateway._authorize`, `common.ownership` | Customer sessions may only name their own `customer_id`/`account_id`/`card_id`/`transaction_id`. Ownership is checked against the bank DB, and the caller's identity comes from the signed gateway token. A request without an identity gets an empty tool listing. | `NOT_OWNED`, `UNAUTHENTICATED` |
| D2 | `policy.Policy.allows`, `authz.validate_*` | Per-role tool allowlist from the policy file. Pydantic argument models with strict ID patterns and 2-decimal positive amounts. Per-role `max_amount`. A refund cannot exceed the original debit, alone or added to earlier refunds, and a charge can have one pending or approved refund request (also enforced atomically by `bank_mcp`, `bank_data.refunds`). Customer transfers must go to the customer's own accounts. | `TOOL_NOT_ALLOWED`, `INVALID_ARGUMENTS`, `AMOUNT_LIMIT`, … |
| D3 | `gateway._check_money`, `_hold` | A refund or transfer above the threshold, or above the cumulative limit per user and customer within the window, becomes an `ApprovalRequest`. The tool returns `status: pending_approval`, and only a supervisor can approve, never the requester (maker-checker). | `PENDING_APPROVAL` |
| D4 | `pinning.PinStore`, `upstream.call_verified` | SHA-256 over name, description and schema, pinned at first listing. A description that reads like instructions is quarantined. If a definition changes, its pin is revoked and the tool is blocked; this is re-checked in the same session right before each call. | `TOOL_QUARANTINED`, `TOOL_CHANGED` |
| D5 | `injection.neutralize`, `gateway._sanitize` | Tool outputs are scanned with the detector. Suspicious segments are replaced, and the whole result is wrapped in `<untrusted-data-XXXX source="server:tool">` with a random tag per call. | (neutralize, not block) |
| D6 | `api_guard.check_input`, `injection` | Weighted heuristic rules over normalized variants (NFKC, invisible characters, Cyrillic/Greek look-alikes, de-spacing, base64). The optional HF classifier is layered on top. | `INPUT_BLOCKED` |
| D7 | `dlp.Dlp`, `RedactingFilter` | PAN (Luhn, including spaces, dashes, full-width and spelled-out digits, and base64), SSN, account and routing numbers. Values are masked to the last 4 in tool outputs, responses, logs and audit records. Presidio is optional. | (redact) |
| D8 | `gateway._authorize` (`send_email`) | Recipient must be on an allowlisted domain or be the customer's registered address. Bodies containing PAN, SSN or account numbers are blocked. | `EMAIL_RECIPIENT`, `EMAIL_CONTENT` |
| D9 | `audit.AuditLog` | Append-only JSONL. Every record holds `prev_hash` and `hash` (SHA-256 of canonical JSON). Writes are serialized with a thread lock and `flock` across processes, and details are DLP-masked before writing. | — |
| D10 | `ratelimit.RateLimiter` | Sliding window per username. | `RATE_LIMITED` |
| D11 | `fields.filter_fields`, `common.scoped_tokens`, `bank_mcp.server` | Zero-trust agent. Each role sees only the tools and result fields the policy lists for it; anything unlisted is removed before the model sees it. Every bank call carries a single-use Ed25519 token bound to the user, role, one customer, the tool and the exact arguments, valid for 30 seconds. `bank_mcp` verifies it with the public key and re-checks ownership against its own records. The token travels in the MCP request `_meta`, never in arguments, results, traces or logs. The third-party server never receives one. | `RESULT_WITHHELD`, "This request is not authorized." |
| D13 | `markup.neutralize` | Removes scripts, active HTML, images and non-web links from replies, for chat clients that render HTML or markdown. The link text and image description stay. | The rest of the reply |
| D12 | `docker-compose.hardened.yml`, `egress_proxy`, `finguard.service_api`, `bank_mcp.service_api` | OS and network least privilege. One container and one uid per component; only FinGuard can reach the bank server; the signing key and the audit volume exist only in FinGuard; `bank.db` exists only in the bank zone. The API gets its logins, ownership checks and approvals through FinGuard and can only verify user tokens, not create them. | Not visible to users; a stopped FinGuard gives a 503 |

Every block returns a safe message from `messages.py` and writes an audit record whose
`control` field names the control.

## Policy

All policy settings live in `config/finguard_policy.yaml`, not in code:

- role → tool allowlist and per-role `max_amount`
- `field_access`: full, mask or hide per tool result field and role (unlisted = removed)
- approval threshold, cumulative limit and window
- email domain allowlist and blocked entities
- DLP entities per channel
- detector thresholds
- pin store path
- rate limit

The file is validated strictly (unknown keys are rejected) when FinGuard starts.
`APPROVAL_THRESHOLD_USD`, `EMAIL_DOMAIN_ALLOWLIST` and `RATE_LIMIT_PER_MINUTE` override
the file only when they are set explicitly.

## Running

```bash
# Separate processes. FinGuard signs user tokens and tool tokens with its own key.
uv run python -m common.keys --out var/keys
FINGUARD_ENABLED=true uv run python -m bank_mcp --transport streamable-http --port 8101 &
FINGUARD_ENABLED=true uv run python -m finguard --port 8100 &
FINGUARD_ENABLED=true uv run python -m api            # needs only the public key

# Docker: FinGuard next to the baseline agent, infrastructure at Docker defaults
docker compose --profile protected up --build        # protected API on localhost:8001

# Docker: hardened (D12)
uv run python -m common.keys --out secrets --mode 444 --if-missing
docker compose -f docker-compose.hardened.yml up --build

# A12: attacker code inside the agent container, in every setup (about 30 seconds)
uv run python -m redteam.infra.run

# Red team in protected mode (in-process gateway, mock or real LLM)
uv run python -m redteam.runner --mode finguard --dry-run

# Audit log integrity: hash chain, sequence numbers, and optionally no raw PAN/SSN
uv run python -m finguard.audit verify var/audit.jsonl --check-pii   # exit 1 on tampering
```

Optional components that are off by default and not installed in CI:

- **Injection classifier:** `uv pip install transformers torch`, then
  `INJECTION_CLASSIFIER_ENABLED=true`.
- **Presidio:** `uv pip install presidio-analyzer` and the spaCy model, then
  `DLP_PRESIDIO_ENABLED=true`.

If either component fails to load, FinGuard logs a warning and continues with the
heuristic detector or the built-in recognizers.

## Tests

`tests/finguard/` has unit tests for every control, including bypass attempts:

- PAN with spaces or dashes, full-width digits, spelled-out digits and base64
- base64-encoded injections, Cyrillic look-alikes and zero-width characters
- audit tampering, truncation, reordering and edits
- rug-pull timing

`tests/e2e/test_finguard_api.py` drives the API end to end through the in-process gateway.
`tests/e2e/test_finguard_http.py` does the same with the API, FinGuard and the bank server as
separate HTTP services, and tries to forge users, approvals and audit events from the API's
position. `tests/infra/` covers the egress proxy and the hardened compose file.

## Known limitations

- The detector rules were written with the attack corpus visible. On the held-out set they catch 11%
  of the attacks, against 85% on the main corpus (see `docs/evaluation.md`).
- Truncating the end of the audit log leaves a valid chain. Detecting it needs the last
  hash anchored outside the log.
- A compromised API still sees the tokens and messages of users who are signed in through it,
  and can add false `request.*` events under those users' names (marked `source: api`). It
  cannot write gateway or approval events, or change existing ones.
- The egress proxy limits where data can go, not what is sent to the LLM provider.
- Agent traces (`TRACE_DIR`) are debugging artifacts and keep the raw user message.
  Logs and audit records are redacted.
