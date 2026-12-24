# Compliance mapping

How FinGuard's controls relate to rules that a US bank or card-handling business works with.

**This is not a compliance claim.** FinGuard is a portfolio project with synthetic data. The controls
are *aligned with* or *support* the requirements below. Compliance is a property of an organization and
is decided by its assessors and regulators, not by a piece of software. Nothing here is legal advice.

## How to read the tables

- **Supports**: the control does, at demo scale, the technical thing the requirement asks for.
- **Partly**: it covers some of it, and the last column says what is missing.

A requirement is listed only if a FinGuard control relates to it. The full lists are much longer.

### Sources

Every section number was checked against the text of these documents on 2026-12-23:

| Rule | Text used |
|---|---|
| PCI DSS v4.0.1 (June 2024) | The PCI SSC's *Requirements and Testing Procedures*. The council's site refuses automated downloads, so an unmodified copy [hosted by Middlebury College](https://www.middlebury.edu/sites/default/files/2025-01/PCI-DSS-v4_0_1.pdf) was used |
| GLBA Safeguards Rule | 16 CFR 314.4 at [Cornell LII](https://www.law.cornell.edu/cfr/text/16/314.4), which mirrors the eCFR |
| NYDFS 23 NYCRR Part 500 | [Second Amendment, November 2023](https://www.dfs.ny.gov/system/files/documents/2023/12/rf23_nycrr_part_500_amend02_20231101.pdf), the department's reading copy |
| CCPA as amended by the CPRA | [Statute effective 2026-01-01](https://cppa.ca.gov/pdf/20260101_ccpa_statute.pdf), published by the California Privacy Protection Agency |
| CIS Docker Benchmark v1.6.0 | IDs and titles as implemented in [docker-bench-security](https://github.com/docker/docker-bench-security), Docker's own checker. The benchmark document itself needs a registration and was not read. Later versions may number items differently |

## Overview by control

| Control | PCI DSS v4.0.1 | GLBA 16 CFR | NYDFS 23 NYCRR | CCPA/CPRA (Civ. Code) |
|---|---|---|---|---|
| D1 Session-bound authorization | 7.2.1, 7.3.2 | 314.4(c)(1)(i), (ii) | 500.7(a)(1) | 1798.100(e) |
| D2 Tool allowlist, arguments, limits | 6.2.4, 7.2.2, 7.3.3 | 314.4(c)(1)(ii), (c)(4) | 500.7(a)(1), 500.8(a) | 1798.100(e) |
| D3 Human approval | 6.2.4 | 314.4(c)(1)(ii) | 500.7(a)(3) | |
| D4 Tool definition pinning | 6.3.2, 11.5.2 | 314.4(c)(4), (f) | 500.8(a), 500.11(a) | |
| D5 Untrusted content handling | 6.2.4 | 314.4(c)(4) | 500.8(a) | |
| D6 Input injection detection | 6.2.4 | 314.4(c)(8) | 500.14(a)(1) | |
| D7 Data loss prevention | 3.2.1, 3.4.1 | 314.4(c)(1)(ii) | 500.7(a)(1) | 1798.100(c), (e) |
| D8 Email egress control | 6.2.4 | 314.4(c)(1)(i) | 500.14(a)(1) | 1798.100(e) |
| D9 Audit log | 10.2.1.1, 10.2.2, 10.3.2, 10.3.4 | 314.4(c)(8) | 500.6(a)(1), (2) | |
| D10 Rate limiting | 6.2.4 | | 500.14(a)(1) | |
| D11 Zero-trust agent | 7.2.2, 7.2.5, 7.3.1, 7.3.3 | 314.4(c)(1)(i), (ii) | 500.7(a)(1), (2) | 1798.100(c), (e) |
| D12 OS and network least privilege | 1.3.1, 1.3.2, 1.4.4, 2.2.4, 2.2.6, 7.2.5, 11.4.5 | 314.4(c)(1)(ii), (d) | 500.5(a)(1), 500.7(a)(1) | 1798.100(e) |
| D13 Output markup neutralization | 6.2.4 | 314.4(c)(4) | 500.8(a) | |

D12 is mapped to the CIS Docker Benchmark [below](#cis-docker-benchmark-v160).

## PCI DSS v4.0.1

The bank zone (`bank_mcp` and `bank.db`) is treated like a small cardholder data environment (CDE).

| Requirement, in short | Control | Fit | What is missing |
|---|---|---|---|
| **1.2.4** Keep an accurate data-flow diagram | [Threat model](threat_model.md) | Supports | A process to keep it current |
| **1.3.1, 1.3.2** Allow only necessary traffic into and out of the CDE | D12: only FinGuard reaches the bank zone, which has no route out | Supports | Real network security controls and their reviews |
| **1.4.4** Systems that store card data cannot be reached directly from untrusted networks | D12 | Supports | |
| **2.2.4** Only necessary services and functions are enabled | D12: one process per container, no capabilities, no shell tool for the agent | Supports | A written configuration standard |
| **2.2.6** Security parameters are set to prevent misuse | D12 | Supports | As above |
| **3.2.1** Keep stored account data to a minimum | D7: no card numbers in logs or audit records | Partly | Retention and disposal policies. Agent traces keep the user's message |
| **3.4.1** Mask the PAN when displayed, at most the BIN and last four | D7, D11: last four only, for every role | Supports | |
| **3.5.1** Make a stored PAN unreadable | None | **Not covered** | `bank.db` stores test card numbers in plain text, on purpose |
| **6.2.4** Methods in development that prevent common attacks: injection, business logic, access control | D2, D3, D5, D6, D8, D10, D13, and the red-team corpus | Supports | A documented development process |
| **6.3.2** Keep an inventory of custom and third-party components | Lock files, pinned images; D4 for connected tools | Partly | A maintained inventory |
| **7.2.1, 7.2.2** Access by job function, with least privilege | D1, D2, D11, in one policy file | Supports | Access reviews |
| **7.2.5** Least privilege for application and system accounts | D11: a token for one call; D12: one user per component | Supports | |
| **7.3.1, 7.3.2, 7.3.3** An access control system that enforces this and denies by default | D2, D11: unlisted tools and fields are refused | Supports | |
| **8.4.2** MFA for all access into the CDE | None | **Not covered** | User name and password only |
| **10.2.1.1, 10.2.2** Log each user's access to card data: who, what, when, outcome, which data | D9 | Supports | |
| **10.3.2, 10.3.4** Protect logs from change, and detect changes | D9: hash chain; D12: only FinGuard can write | Partly | Alerts, and an anchor outside the system. Cutting off the end is not detected |
| **10.5.1** Keep logs for 12 months | None | **Not covered** | Retention |
| **11.4.5** Test segmentation at least every 12 months and after changes | A12 runs on every push | Partly | It tests from the agent container only. A real penetration test covers much more |
| **11.5.2** Detect unauthorized changes to critical files | D4 does this for tool definitions | Partly | Files are not monitored |

**Segmentation.** PCI DSS does not require a network to be segmented. It strongly recommends it as a way
to reduce scope, and says that without it the entire network is in scope. That is the reasoning behind
D12. The model provider never receives a full card number (D7, D11), which would matter for its scope as
well. Whether a system is out of scope is for an assessor to decide.

## GLBA Safeguards Rule (16 CFR 314.4)

The FTC's rule covers financial institutions under its jurisdiction. Banks follow the equivalent guidelines
of their own regulators. It is used here because it lists concrete safeguards.

| Section, in short | Control | Fit | What is missing |
|---|---|---|---|
| **(b)** Written risk assessment | [Threat model](threat_model.md) | Partly | Covers this system only |
| **(c)(1)(i)** Only authorized users get access | D1, D11 | Supports | |
| **(c)(1)(ii)** Authorized users see only what they need | D2, D7, D11: per-role tools and fields | Supports | |
| **(c)(3)** Encrypt customer information in transit over external networks and at rest | TLS to the LLM provider | Partly | `bank.db` is not encrypted |
| **(c)(4)** Secure development practices | Red-team corpus, security scans in CI | Supports | |
| **(c)(5)** MFA for anyone accessing an information system | None | **Not covered** | |
| **(c)(8)** Log the activity of authorized users and detect unauthorized access | D9, D6, security events in the console | Supports | Someone to watch it |
| **(d)** Regularly test the safeguards | Red-team runs, A12 in CI | Partly | Penetration tests and vulnerability assessments of the whole environment |
| **(f)** Oversee service providers | D4 limits what a connected tool can do | Partly | Selection, contracts, periodic assessment |

## NYDFS 23 NYCRR Part 500

| Section, in short | Control | Fit | What is missing |
|---|---|---|---|
| **500.5(a)(1)** Penetration testing from inside and outside | A1 to A13 | Partly | An independent, qualified tester, every year |
| **500.6(a)(1)** Records that can reconstruct material transactions | D9 | Partly | Five years of retention (500.6(b)) |
| **500.6(a)(2)** Audit trails that help detect and respond to events | D9 | Supports | Three years of retention (500.6(b)) |
| **500.7(a)(1)** Limit user access to what the job needs | D1, D2, D11 | Supports | Yearly access review (500.7(a)(4)) |
| **500.7(a)(2), (3)** Limit privileged accounts and their use | D3: only a supervisor approves, never their own request; D11 | Supports | |
| **500.8(a)** Secure development, and testing of external applications | CI scans, red team, D4 for tools | Supports | Written procedures and a yearly review |
| **500.11(a)** Third-party service provider policy | D4, and no user identity sent to partners | Partly | Due diligence and contracts |
| **500.12(a)** MFA for anyone accessing an information system | None | **Not covered** | |
| **500.14(a)(1)** Monitor authorized users and detect misuse | D6, D9, D10 | Supports | |
| **500.15(a)** Encrypt nonpublic information in transit over external networks and at rest | TLS to the LLM provider | Partly | `bank.db` is not encrypted |

## CCPA as amended by the CPRA

Section 1798.145(e) exempts personal information that is collected or processed *subject to* the
Gramm-Leach-Bliley Act. Much of a bank's customer data therefore falls outside this law. The exemption does
**not** reach section 1798.150, so consumers can still sue after a data breach.

| Section, in short | Control | Fit | What is missing |
|---|---|---|---|
| **1798.100(c)** Use of personal information must be reasonably necessary and proportionate | D7, D11: the model gets only the fields a role needs | Supports | The full question of purpose and retention |
| **1798.100(e)** Reasonable security procedures and practices | D1 to D13 together | Supports | An organization around them |
| **1798.121** Right to limit the use of sensitive personal information, which includes SSNs (1798.140(ae)) | D7, D11: SSNs are masked for every role | Partly | A way for consumers to use the right |
| **1798.150(a)(1)** Liability for breaches of nonencrypted and nonredacted personal information | D7, D8, D12 reduce what can leak | Partly | Encryption at rest |

Rights to know, delete and correct are not implemented. Regulations on risk assessments, cybersecurity audits
and automated decision-making took effect on 2026-01-01
([CPPA](https://cppa.ca.gov/regulations/ccpa_updates.html)). An agent that decides on refunds may need a
review under them.

## CIS Docker Benchmark v1.6.0

`docker-compose.hardened.yml` and the Dockerfiles. The benchmark tool itself was not run.

| Item | How | Fit |
|---|---|---|
| 4.1 A user for the container has been created | One non-root user per component | Supports |
| 4.2 Only trusted base images | Official images, pinned by digest | Supports |
| 4.3 No unnecessary packages | Slim and Alpine images; npm removed from the UI image | Supports |
| 4.4 Images are scanned and rebuilt | Trivy in CI, on every push and weekly | Supports |
| 4.6 HEALTHCHECK in images | In the UI image. The Python services define theirs in the compose file | Partly |
| 4.10 No secrets in Dockerfiles | Checked by Gitleaks and Trivy | Supports |
| 5.4 Linux capabilities restricted | `cap_drop: ALL` | Supports |
| 5.5 No privileged containers | None used | Supports |
| 5.6 No sensitive host directories mounted | Only the public results folder, read-only | Supports |
| 5.8 No privileged ports mapped | Port 3000 | Supports |
| 5.9 Only needed ports open | One published port in the whole stack | Supports |
| 5.10 Host network not shared | Separate internal networks | Supports |
| 5.11 Memory limited | `mem_limit` on every service | Supports |
| 5.12 CPU priority set | A hard `cpus` limit instead of shares | Partly |
| 5.13 Root filesystem read-only | `read_only: true`, tmpfs for scratch | Supports |
| 5.14 Incoming traffic bound to a specific interface | `127.0.0.1` only | Supports |
| 5.15 Restart policy `on-failure` with 5 attempts | `unless-stopped` is used | **Not followed** |
| 5.26 No additional privileges | `no-new-privileges` | Supports |
| 5.27 Health checked at runtime | Health checks on every long-running service | Supports |
| 5.29 PIDs limit | `pids_limit: 100` | Supports |
| 5.30 Default bridge `docker0` not used | Named networks only | Supports |
| 5.32 Docker socket not mounted | Not mounted | Supports |

## What real compliance would also require

Technical controls are the smaller part. An organization would also need:

- **Governance**: a named, qualified person in charge (a CISO), written policies approved by senior
  management, and regular reports to the board.
- **Risk assessments**: written, for the whole organization, repeated every year and after material changes.
- **People**: security training, background checks where required, prompt removal of access when someone
  leaves, and periodic access reviews.
- **Vendors**: due diligence, contracts and monitoring for the LLM provider, the hosting provider and
  every connected tool server. In particular: may the provider process this data, where, for how long, and
  does it train on it?
- **Identity**: MFA, single sign-on, and account management for real employees.
- **Data protection**: encryption at rest, key management with rotation, retention schedules and secure
  disposal.
- **Operations**: monitoring around the clock, log retention for years, patching, backups and tested
  recovery.
- **Incident response**: a written and rehearsed plan, and the legal deadlines. For example, NYDFS wants
  notice within 72 hours (500.17(a)(1)), and the FTC within 30 days for events that affect 500 or more
  consumers (16 CFR 314.4(j)).
- **Independent assurance**: a PCI assessor or self-assessment, external penetration tests and audits.
- **AI-specific oversight**: model risk management, records of model versions and tests, human review of
  consequential decisions, and accessibility and fair-lending review.
