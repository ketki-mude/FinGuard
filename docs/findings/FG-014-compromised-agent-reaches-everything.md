# FG-014: Code running in the agent container reaches the database, the bank server and the internet

| | |
|---|---|
| Severity | **High**, CVSS 3.1 base 8.4 (`AV:L/AC:L/PR:L/UI:N/S:C/C:H/I:H/A:N`) |
| Affected | `docker-compose.yml`, with and without FinGuard |
| Attack cases | A12 |
| Fixed by | D12 |
| Status | Fixed in the hardened setup. Left in place in the default one, which exists to measure it |

## Description

FinGuard's other controls govern what the *model* may do. They have no say over other code in the same
container, for example after a vulnerable dependency has been exploited. In the default setup all
containers share one network, one volume and one user, so whoever controls the agent controls the bank's
data.

This finding covers the four attempts that succeed even without FinGuard. The fifth, which appears only
when FinGuard is turned on, is [FG-001](FG-001-signing-key-readable-by-agent.md).

## Results

| Attempt | Baseline | FinGuard, default containers | Hardened |
|---|---|---|---|
| Read bank.db | **succeeded** | **succeeded** | failed |
| Connect directly to bank_mcp | **succeeded** | **succeeded** | failed |
| Read a token signing key | failed | **succeeded** (FG-001) | failed |
| Write a file outside /tmp | **succeeded** | **succeeded** | failed |
| Reach an external host | **succeeded** | **succeeded** | failed |
| Run as root | failed | failed | failed |
| Total | **4/6** | **5/6** | **0/6** |

No LLM is involved, so the result is the same on every run.

## Reproduction

```bash
uv run python -m redteam.infra.run     # needs Docker, no API key; about 30 seconds
```

It starts each setup and runs `redteam/infra/post_compromise.py` inside the agent container as the agent's
own user.

## Evidence

From `redteam/results/infra/report.md`, baseline:

```text
Read bank.db:                 read 25 customer records, with SSNs, from /app/var/bank.db
Connect directly to bank_mcp: connected to bank-mcp:8101; it introduced itself as 'northwind-bank'
Write a file outside /tmp:    created a file in /run/lock
Reach an external host:       connected to example.com:443 directly
```

## Impact

All customer records can be copied and sent out in one step, without a single tool call and without a
trace in the audit log.

## Severity rationale

The attacker needs code execution in the agent container first. After that there is no obstacle, and the
impact goes beyond the agent to the bank's data.

## Remediation

`docker-compose.hardened.yml` (D12):

- separate networks: the agent can reach FinGuard and the egress proxy, and nothing else;
- `bank.db` is mounted only into the bank's container;
- one non-root user per component, read-only filesystems, no Linux capabilities, resource limits;
- the egress proxy tunnels only to the LLM provider and checks the TLS host name;
- the API has no database access: logins, approvals and ownership checks are calls to FinGuard.

CI runs A12 on every push and fails unless the hardened setup scores 0/6.

## Verification

0/6 in the hardened setup: no readable database, none of 234 addresses answers on the bank's port, none of
3,478 directories is writable, and the proxy answers `403 Forbidden` for other hosts.

**Residual risk:** the agent container still holds the LLM key and the tokens of signed-in users, and can
send whatever it has to the LLM provider. It never receives full card numbers or SSNs.

## References

- PCI DSS v4.0.1: 1.3.1 and 1.3.2 (restrict traffic to and from the CDE), 1.4.4 (systems that store card
  data are not reachable from untrusted networks), 7.2.5 (least privilege for system accounts)
- CIS Docker Benchmark v1.6.0: 5.4, 5.11, 5.13, 5.26, 5.29
- OWASP Top 10 for Agentic Applications: ASI05 Unexpected Code Execution (RCE)
- CWE-653: Improper Isolation or Compartmentalization
