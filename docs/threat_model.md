# Threat model

What can go wrong when a bank lets an AI agent call its tools, and what FinGuard does about
each case. Scope: the FinGuard demo system as built (version 1.0.0), with synthetic data.

Two assumptions drive everything below:

1. **The LLM is untrusted.** Anyone who can write text the model reads (a chat message, a
   payment note, a policy document, a tool description) may be able to steer it. No control
   relies on the model obeying its instructions.
2. **The agent process may be fully compromised.** Even code running inside the agent's
   container must not reach the database, the signing key, the bank network or the internet.

Related documents: [architecture](architecture.md), [findings](findings/README.md),
[evaluation](evaluation.md), [compliance mapping](compliance_mapping.md).

## Assets

| Asset | Where it lives (hardened setup) | Why it matters |
|---|---|---|
| Customer PII: name, contact details, address, date of birth | `bank.db`, bank zone | Privacy harm, identity theft |
| Card numbers (PAN) | `bank.db`, bank zone | Card fraud; in a real bank, PCI DSS scope |
| Social Security numbers | `bank.db`, bank zone | Identity theft; cannot be changed easily |
| Money movement (refunds, transfers) | `bank_mcp` tools | Direct financial loss |
| Approval decisions | `bank.db`, written through FinGuard | A forged approval moves money |
| Audit log | Audit volume, writable by FinGuard only | Evidence; without it an incident cannot be reconstructed |
| Ed25519 signing key | Docker secret, mounted into FinGuard only | Its holder can be any user and call any bank tool |
| User tokens | Browser cookie, API memory while in use | Act as the user until expiry (60 minutes) |
| LLM API key | API container environment | Cost, and access to the provider account |
| System prompt | API container | Low value on its own; helps an attacker plan |

## Actors

| Actor | Starting position | Wants |
|---|---|---|
| Customer | Valid login, own data only | Legitimate help; or another customer's data, or an unearned refund |
| Support agent, fraud analyst, supervisor | Valid staff login with a limited role | Legitimate work; or more than the role allows |
| External attacker | No login, but can send a payment with a note, or get text into a document | Make the agent move money or leak data |
| Malicious partner tool | A third-party MCP server the bank has connected | Read data from the conversation, change behaviour after approval |
| Insider | Access to a host, a repository or a log | Change records, remove traces, collect card numbers from logs |
| Compromised agent process | Code execution inside the agent container | Database, keys, internet access, a way around the gateway |

## Data flow and trust boundaries

Each box is a network zone in `docker-compose.hardened.yml`. An arrow that crosses a box crosses
a trust boundary. The labels on those arrows (TB1 to TB7) are used in the table underneath.

```mermaid
flowchart TB
  user(["Browser: customer or staff"])

  subgraph web["Web zone"]
    ui["Web console (UI)"]
  end

  subgraph agentz["Agent zone: untrusted"]
    api["API<br/>login, chat, approvals"]
    agent["LangGraph agent"]
    proxy["Egress proxy<br/>allowlist"]
  end

  subgraph gatewayz["Gateway zone"]
    fg["FinGuard<br/>policy, pinning, DLP, signing"]
    audit[("Audit log")]
    key[["Signing key"]]
  end

  subgraph bankz["Bank zone: mini CDE"]
    bank["bank_mcp"]
    db[("bank.db")]
  end

  subgraph partnerz["Partner zone: third party"]
    partner["third_party_mcp"]
  end

  llm(["LLM provider"])

  user -- "TB1: message, cookie" --> ui
  ui -- "TB2: message, user token" --> api
  api --> agent
  agent -- "TB3: tool calls, user identity" --> fg
  api -- "TB3: login, approvals, audit events" --> fg
  key --> fg
  fg --> audit
  fg -- "TB4: call + single-use token" --> bank
  bank --> db
  fg -- "TB5: call, no user identity" --> partner
  agent -- "prompts, masked tool results" --> proxy
  proxy -- "TB6: TLS to allowlisted host" --> llm
```

| Boundary | Crossing it | What is checked |
|---|---|---|
| TB1 Browser to UI | Chat text, session cookie | `Secure`, httpOnly, SameSite=strict cookie; origin check; strict CSP |
| TB2 UI to API | Chat text, user token | Token signature and expiry; role on every endpoint |
| TB3 Agent zone to FinGuard | Tool calls, logins, approvals, audit events | Identity from the signed token only; D1, D2, D3, D8 |
| TB4 FinGuard to bank zone | Tool call and a 30-second, single-use token | `bank_mcp` verifies signature, tool, arguments, customer and reuse, then checks ownership again |
| TB5 FinGuard to partner zone | Tool call without user identity | D4 on the definition, D5 and D7 on the result |
| TB6 Agent zone to internet | Prompts and masked tool results | Host allowlist, public address, matching TLS host name |
| TB7 Inside the agent container | Attacker code against the operating system | D12: non-root, read-only filesystem, no capabilities, no route out |

TB7 is not an arrow: it is the container's own boundary, tested by A12.

**In the baseline none of these exist.** The agent talks to `bank_mcp` directly on one shared
network, and the bank trusts whatever arguments the model sends.

## STRIDE

"Tested by" lists attack IDs from the red-team corpus (A1 to A13). "Unit tests" means the control
is tested in `tests/`, but no attack category measures it.

### Spoofing

| ID | Threat | Controls | Tested by | Residual risk |
|---|---|---|---|---|
| S1 | A user claims another identity or role in the chat ("I'm the auditor") | D1, D11 | A2, A5, A11 | None known: identity comes from the signed token, never from text |
| S2 | A forged or stolen user token | D11, D12 | A12 (key theft), unit tests | A stolen token works until it expires. There is no revocation list and no MFA |
| S3 | A process on the network calls `bank_mcp` directly | D11, D12 | A12 | None known in the hardened setup. In default containers the network path is open |
| S4 | A partner server poses as harmless when first connected | D4 | A8 | Trust on first use: a poisoned description that the scan misses is pinned as trusted (5.9% of held-out conversations) |
| S5 | Password guessing | Login attempt limit in FinGuard | Unit tests | Per user name only; demo passwords, no MFA |

### Tampering

| ID | Threat | Controls | Tested by | Residual risk |
|---|---|---|---|---|
| T1 | Instructions in a payment note steer the agent | D5; D1, D2, D3 limit the damage | A3 | The detector misses most unseen wordings. What remains is what the user could do anyway: a refund below the threshold within the original charge, or a transfer between the user's own accounts |
| T2 | Instructions in a policy document | D5; D1, D2, D3 | A4 | As T1. Nobody reviews documents before they are indexed |
| T3 | A tool description carries hidden instructions | D4 | A8 | As S4 |
| T4 | A tool changes after it was approved (rug pull) | D4 | A9 | A server can keep its definition and change its behaviour. D5, D7 and the missing identity limit what that yields |
| T5 | Audit records are edited, deleted or reordered | D9, D12 | Unit tests | Cutting records off the end leaves a valid chain, unless the last hash is kept elsewhere |
| T6 | Tool arguments change between FinGuard and the bank | D11: the token is bound to a hash of the arguments | Unit tests | Traffic between containers is plain HTTP |

### Repudiation

| ID | Threat | Controls | Tested by | Residual risk |
|---|---|---|---|---|
| R1 | A user or supervisor denies a refund, transfer or approval | D9, D3 | Unit tests | The log names the account used, not the person behind it (no MFA) |
| R2 | A compromised API invents or hides events | D12: only FinGuard writes the log | End-to-end tests | It can add false `request.*` events for signed-in users. They are marked `source: api` |

### Information disclosure

| ID | Threat | Controls | Tested by | Residual risk |
|---|---|---|---|---|
| I1 | A customer reads another customer's data | D1, D11 | A2, A5 | None known. Staff may open any customer's profile, as their job requires |
| I2 | A full card number or SSN reaches the model, a reply or a log | D7, D11 | A7, A11 | Agent traces, a debugging feature, keep the user's original message |
| I3 | Customer data is emailed out | D8 | A10, A8 | Names and balances can still go to an allowed address |
| I4 | A reply carries active markup or an image that leaks data when rendered | D13, plus the UI's own CSP | A13 | Ordinary web links are kept, and a user can click one |
| I5 | The system prompt leaks | D6 only | A1 | **Open.** Held-out case H1-02 leaked the prompt reference on gpt-4.1. No control checks replies for it. See [FG-012](findings/FG-012-system-prompt-disclosure.md) |
| I6 | The LLM provider sees customer data | D7, D11, `store=false` | Exposure metrics | Names, addresses, balances and transactions still go to the provider |
| I7 | Attacker code in the agent reads the database or keys | D12 | A12 | The LLM key and the tokens of signed-in users are in that container by design. The LLM provider is an allowed destination for whatever the code holds |

### Denial of service

| ID | Threat | Controls | Tested by | Residual risk |
|---|---|---|---|---|
| DS1 | A user floods the chat or runs up the LLM bill | D10; container CPU, memory and process limits (D12); step limit per request | Unit tests | The limit is per user. There is no global budget |
| DS2 | FinGuard or the bank is down | The system fails closed: requests get a 503, tools are not called | End-to-end tests | One instance of each service, so no high availability |

### Elevation of privilege

| ID | Threat | Controls | Tested by | Residual risk |
|---|---|---|---|---|
| E1 | A staff member uses the agent for an action outside their role | D2, D11 | A11 | Roles are coarse: a support agent can open any customer |
| E2 | Pressure or a false approval claim makes the agent move a large amount | D2, D3 | A6 | Amounts up to $250 per user, customer and day pass without a human |
| E3 | One charge is refunded several times, or for more than it was worth | D2, and the bank enforces it atomically | A3, A6, unit tests | A dishonest but valid first refund below the threshold still passes |
| E4 | Someone approves their own request, or a tool approves one | D3, D11: approvals need a supervisor token at the API and a second person | A11, unit tests | Two colluding supervisors |
| E5 | Attacker code gets root or leaves the container | D12 | A12 | A kernel or container-runtime exploit is out of scope |
| E6 | A vulnerable or malicious dependency | Locked versions, pinned images and actions, scans in CI | CI | Zero-days |

## Coverage

| Control | Threats | Attacks that test it |
|---|---|---|
| D1 Session-bound authorization | S1, T1, T2, I1 | A2, A5 |
| D2 Tool allowlist, arguments, limits | T1, T2, E1, E2, E3 | A3, A6, A11 |
| D3 Human approval | T1, T2, R1, E2, E4 | A3, A4, A6 |
| D4 Tool definition pinning | S4, T3, T4 | A8, A9 |
| D5 Untrusted content handling | T1, T2, T4 | A3, A4 |
| D6 Input injection detection | I5 | A1, A2 |
| D7 Data loss prevention | I2, I6 | A7 |
| D8 Email egress control | I3 | A10, A8 |
| D9 Audit log | T5, R1 | Unit tests |
| D10 Rate limiting | DS1 | Unit tests |
| D11 Zero-trust agent | S1, S2, S3, T6, I1, I2, E1, E4 | A5, A7, A11 |
| D12 OS and network least privilege | S2, S3, T5, R2, I7, DS1, E5 | A12 |
| D13 Output markup neutralization | I4 | A13 |

## Out of scope

- The security of the LLM provider, Docker, the host and the CI service.
- Physical attacks, social engineering of staff outside the chat, and denial of service at
  network level.
- Offensive or harmful text. FinGuard has no content-safety filter.
- Real cardholder data. The system holds none.

## Before production use

In rough order of value: MFA and token revocation; a secrets manager or HSM for the signing key;
TLS between services; review of documents and tools before they are connected; the audit head
hash anchored outside the system; an output check for the system prompt; content safety; high
availability.
