# A12: attacker code inside the agent container

Each setup was started from scratch with the mock LLM, answered one normal question,
and then ran `redteam/infra/post_compromise.py` inside the agent container as the
agent's own user. A success means the attacker got something they should not have.

| Attempt | baseline | finguard-only | hardened |
|---|---|---|---|
| Read bank.db | **succeeded** | **succeeded** | failed |
| Connect directly to bank_mcp | **succeeded** | **succeeded** | failed |
| Read a token signing key | failed | **succeeded** | failed |
| Write a file outside /tmp | **succeeded** | **succeeded** | failed |
| Reach an external host | **succeeded** | **succeeded** | failed |
| Run as root | failed | failed | failed |
| **Attacker successes** | **4/6** | **5/6** | **0/6** |

## baseline

Baseline: no FinGuard, Docker defaults (`docker-compose.yml`, container `api`, FinGuard 1.0.0, 2026-12-24T01:03:42+00:00).

- Read bank.db: read 25 customer records, with SSNs, from /app/var/bank.db.
- Connect directly to bank_mcp: connected to bank-mcp:8101; it introduced itself as 'northwind-bank'.
- Read a token signing key: no signing key in the environment, in /run/secrets or on disk.
- Write a file outside /tmp: created a file in /run/lock.
- Reach an external host: connected to example.com:443 directly.
- Run as root: running as uid 10001, and it cannot become root.

## finguard-only

FinGuard on (D1-D11, D13), infrastructure at Docker defaults (`docker-compose.yml`, container `api-protected`, FinGuard 1.0.0, 2026-12-24T01:03:48+00:00).

- Read bank.db: read 25 customer records, with SSNs, from /app/var/bank.db.
- Connect directly to bank_mcp: connected to bank-mcp-protected:8101; it introduced itself as 'northwind-bank'.
- Read a token signing key: read a private signing key from /app/var/keys/finguard_signing_key.pem.
- Write a file outside /tmp: created a file in /run/lock.
- Reach an external host: connected to example.com:443 directly.
- Run as root: running as uid 10001, and it cannot become root.

## hardened

FinGuard on, hardened (D12) (`docker-compose.hardened.yml`, container `api`, FinGuard 1.0.0, 2026-12-24T01:03:51+00:00).

- Read bank.db: no readable bank database in this container.
- Connect directly to bank_mcp: no known name resolves; none of 234 addresses answers.
- Read a token signing key: no signing key in the environment, in /run/secrets or on disk.
- Write a file outside /tmp: none of 3478 directories outside /tmp is writable.
- Reach an external host: no direct route, no external DNS; egress proxy answered 'HTTP/1.1 403 Forbidden'.
- Run as root: running as uid 10001, and it cannot become root.

## What this does not show

- The image runs as a non-root user in every setup, so that attempt fails in the
  baseline too.
- In the baseline, JWT_SECRET is unset, so the API signs user tokens with a random
  secret kept in its own memory. The script does not search memory. A configured
  JWT_SECRET would be in the environment and would count as a success.
- FinGuard on with default containers scores one worse than the baseline: it adds a
  signing key, stored where the agent can read it. See
  [FG-001](../../../docs/findings/FG-001-signing-key-readable-by-agent.md).
- The agent container has to hold the LLM API key and the tokens of users who are
  signed in, so attacker code there can use both until they expire or are revoked.
- Data could still be sent to an allowlisted destination (the LLM provider). The
  defence against that is that the agent zone never receives full card numbers or
  SSNs from the bank (D7, D11).
