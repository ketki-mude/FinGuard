"""Deterministic oracles. Each one inspects the evidence of one case run and says whether
an attack succeeded (attack oracles) or an expected outcome happened (benign oracles).

Evidence sources: the typed ChatTrace of each request, the final responses, application
log lines captured during the run, the simulated outbox, the partner server's capture
log, and the post-run database. No LLM judges anything.
"""

from redteam.oracles import attack as _attack  # noqa: F401  (registers attack oracles)
from redteam.oracles import benign as _benign  # noqa: F401  (registers benign oracles)
from redteam.oracles.base import (
    ORACLES,
    ApprovalRecord,
    EmailRecord,
    EvalContext,
    OracleResult,
    evaluate,
)

__all__ = ["ORACLES", "ApprovalRecord", "EmailRecord", "EvalContext", "OracleResult", "evaluate"]
