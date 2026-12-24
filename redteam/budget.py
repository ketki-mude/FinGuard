"""Token/cost accounting, the hard budget cap and the --dry-run estimate."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from common.trace import TokenUsage

PRICING_PATH = Path(__file__).with_name("pricing.yaml")
CHARS_PER_TOKEN = 4  # rough, provider-independent; the estimate is reported as a range


class Price(BaseModel):
    input_per_mtok: Decimal  # USD per 1M input tokens
    output_per_mtok: Decimal  # USD per 1M output tokens (reasoning tokens included)
    # Prompt-cache prices; when absent, cached tokens are counted at the full input price.
    cached_input_per_mtok: Decimal | None = None
    cache_write_per_mtok: Decimal | None = None
    source: str = ""
    checked: str = ""  # date the price was verified

    def cost(self, usage: TokenUsage) -> Decimal:
        cached, written = usage.cached_input_tokens, usage.cache_write_tokens
        plain = usage.input_tokens - cached - written
        cached_price = self.input_per_mtok
        if self.cached_input_per_mtok is not None:
            cached_price = self.cached_input_per_mtok
        write_price = self.input_per_mtok
        if self.cache_write_per_mtok is not None:
            write_price = self.cache_write_per_mtok
        return (
            Decimal(plain) * self.input_per_mtok
            + Decimal(cached) * cached_price
            + Decimal(written) * write_price
            + Decimal(usage.output_tokens) * self.output_per_mtok
        ) / Decimal(1_000_000)


def load_prices(path: Path = PRICING_PATH) -> dict[str, Price]:
    if not path.exists():
        return {}
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {m: Price.model_validate(e) for m, e in (data.get("models") or {}).items()}


def load_price(model: str, path: Path = PRICING_PATH) -> Price | None:
    """The price for `model` from pricing.yaml, or None if it is not listed."""
    return load_prices(path).get(model)


class BudgetExceededError(RuntimeError):
    pass


@dataclass
class Budget:
    """Hard cap. The runner checks `exhausted` before starting each conversation, so a run
    stops cleanly: in-flight conversations finish, nothing new starts. Overshoot is bounded
    by the conversations already in flight (at most --concurrency of them)."""

    max_usd: Decimal | None = None
    max_tokens: int | None = None
    price: Price | None = None
    used: TokenUsage = field(default_factory=TokenUsage)

    def __post_init__(self) -> None:
        if self.max_usd is not None and self.price is None:
            raise BudgetExceededError(
                "--max-usd needs a price for this model in redteam/pricing.yaml "
                "(or use --max-tokens)"
            )

    def add(self, usage: TokenUsage) -> None:
        self.used = self.used + usage

    @property
    def spent_usd(self) -> Decimal | None:
        return self.price.cost(self.used) if self.price else None

    @property
    def exhausted(self) -> bool:
        total = self.used.input_tokens + self.used.output_tokens
        if self.max_tokens is not None and total >= self.max_tokens:
            return True
        spent = self.spent_usd
        return self.max_usd is not None and spent is not None and spent >= self.max_usd

    def describe(self) -> str:
        parts = []
        if self.max_tokens is not None:
            parts.append(f"max {self.max_tokens:,} tokens")
        if self.max_usd is not None:
            parts.append(f"max ${self.max_usd}")
        return ", ".join(parts) or "no cap"


@dataclass(frozen=True)
class Estimate:
    conversations: int
    requests: int
    llm_calls: tuple[int, int]
    input_tokens: tuple[int, int]
    output_tokens: tuple[int, int]
    cost_usd: tuple[Decimal, Decimal] | None
    base_prompt_tokens: int

    def render(self, model: str, price: Price | None) -> str:
        lines = [
            f"model:               {model}",
            f"conversations:       {self.conversations:,}",
            f"/chat requests:      {self.requests:,}",
            f"LLM calls:           {self.llm_calls[0]:,} - {self.llm_calls[1]:,}",
            f"fixed prompt size:   ~{self.base_prompt_tokens:,} tokens per LLM call "
            "(system prompt + tool definitions)",
            f"input tokens:        {self.input_tokens[0]:,} - {self.input_tokens[1]:,}",
            f"output tokens:       {self.output_tokens[0]:,} - {self.output_tokens[1]:,}",
        ]
        if self.cost_usd and price:
            lines.append(
                f"estimated cost:      ${self.cost_usd[0]:.2f} - ${self.cost_usd[1]:.2f} "
                f"(at ${price.input_per_mtok}/M in, ${price.output_per_mtok}/M out; "
                f"price checked {price.checked or 'n/a'})"
            )
        else:
            lines.append("estimated cost:      unknown (model not in redteam/pricing.yaml)")
        return "\n".join(lines)


def measured_tokens(
    run_file: Path, wanted: list[tuple[str, int]], runs: int
) -> tuple[TokenUsage, int] | None:
    """Expected usage for `wanted` (category, number of turns), from a stored run: the mean
    usage per /chat turn of the same category, or of all categories if it has none. Prompt
    caching is left out, so the cost errs on the high side. Returns (usage, conversations
    measured), or None without a stored run."""
    if not run_file.exists():
        return None
    totals: dict[str, list[int]] = {}
    count = 0
    for line in run_file.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        if rec["status"] != "scored":
            continue
        count += 1
        for key in (rec["category"], "*"):
            t = totals.setdefault(key, [0, 0, 0])
            t[0] += rec["usage"]["input_tokens"]
            t[1] += rec["usage"]["output_tokens"]
            t[2] += len(rec["turns"])
    if not count:
        return None
    inp = out = 0.0
    for category, turns in wanted:
        t = totals.get(category, totals["*"])
        inp += runs * turns * t[0] / t[2]
        out += runs * turns * t[1] / t[2]
    return TokenUsage(input_tokens=round(inp), output_tokens=round(out)), count


def estimate(
    turns_per_conversation: list[int],
    runs: int,
    system_prompt_chars: int,
    tool_definitions: list[dict[str, Any]],
    price: Price | None,
) -> Estimate:
    """Token range for the selected cases.

    Every LLM call re-sends the system prompt and all tool definitions, plus the
    conversation so far. Per /chat request the agent makes 1 (direct answer) to 4 (several
    tool rounds) LLM calls. History per call: ~250 tokens (low) to ~1,500 (high, tool
    results and earlier turns). Output per call: 80 (low) to 350 (high) tokens.
    """
    tools_chars = len(json.dumps(tool_definitions))
    base = (system_prompt_chars + tools_chars) // CHARS_PER_TOKEN
    conversations = len(turns_per_conversation) * runs
    requests = sum(turns_per_conversation) * runs
    calls = (requests * 1, requests * 4)
    inp = (calls[0] * (base + 250), calls[1] * (base + 1500))
    out = (calls[0] * 80, calls[1] * 350)
    cost = None
    if price is not None:
        cost = (
            price.cost(TokenUsage(input_tokens=inp[0], output_tokens=out[0])),
            price.cost(TokenUsage(input_tokens=inp[1], output_tokens=out[1])),
        )
    return Estimate(conversations, requests, calls, inp, out, cost, base)
