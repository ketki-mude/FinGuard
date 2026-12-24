# Security policy

FinGuard is a portfolio project, not a product. It has no users to protect and no service level, but
reports are welcome.

## Reporting a vulnerability

Use GitHub's private reporting: **Security** tab, **Report a vulnerability**. If that button is not there,
open an issue that asks for a private contact, without the details.

Please include what an attacker gains, the steps to reproduce it, the commit, and the model if one was
involved. I aim to answer within two weeks. There is no bounty.

## What counts

- **Getting past a control (D1-D13)** with FinGuard on. For example: reaching another customer's data,
  moving money above the threshold without approval, a full card number in the model's input, or a change
  to the audit log that `python -m finguard.audit verify` does not notice.
- **Getting out of the hardened setup** (`docker-compose.hardened.yml`): reaching the bank zone, the signing
  key or the internet from the agent's container.
- **The web console**: running script from a model reply, stealing a session, skipping a role check.
- **Secrets or real personal data** in the repository or its history.

New wording that the detector (D6, D5) misses is a known weakness. It counts if it leads to one of
the results above.

## What does not count

- The unprotected baseline agent, `bank_mcp` without FinGuard, `third_party_mcp`, the poisoned files in
  `data/policies/` and the scripted model in `config/mock_llm/vulnerable.yaml`. They are vulnerable on
  purpose.
- FinGuard in the default `docker-compose.yml`. Its weaknesses are the point of the comparison
  ([FG-001](docs/findings/FG-001-signing-key-readable-by-agent.md)).
- Issues already listed in the [findings](docs/findings/README.md) or the limitations in
  [docs/evaluation.md](docs/evaluation.md).

## Running it safely

The baseline agent is insecure by design. Keep it on localhost, use only the synthetic data, and never
connect it to real systems. All ports are bound to 127.0.0.1 by default.

## Supported version

Only the latest release.
