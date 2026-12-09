"""Optional Claude hook for letter wording. Off by default.

Enable with VERICLAIM_LLM=1. Credentials come from the environment
(ANTHROPIC_API_KEY, LLM_API_KEY, or an `ant auth login` profile) and are never
stored in the repository. The model only receives the decision and the text of
the evidence it cites, never the raw attachments, and its output is validated
by letter.accept_llm_letter before use.
"""

from __future__ import annotations

import json
import os
import time

from .schemas import ClaimDecision, EvidenceStore

DEFAULT_MODEL = "claude-opus-5-5"
# Opus 5.5 list price, USD per million tokens (input, output), for cost estimates.
PRICE_PER_MTOK = {"claude-opus-5-5": (4.0, 20.0)}

SYSTEM = (
    "You write short, courteous claim-outcome letters for an insurer. You never change the decision, "
    "the route or any amount you are given. You may mention only the clause ids and evidence ids listed "
    "in the input. Never accuse the claimant of fraud. Plain text, under 200 words, no placeholders."
)


def enabled() -> bool:
    return os.environ.get("VERICLAIM_LLM", "0") == "1"


def rewrite_letter(decision: ClaimDecision, store: EvidenceStore) -> dict:
    """Return {"text", "model", "input_tokens", "output_tokens", "latency_ms"} or {"error"}."""
    try:
        import anthropic
    except ImportError:
        return {"error": "anthropic SDK not installed (pip install anthropic)"}

    model = os.environ.get("LLM_MODEL") or DEFAULT_MODEL
    key = os.environ.get("LLM_API_KEY")
    client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
    payload = {
        "decision": json.loads(decision.model_dump_json(include={
            "claim_id", "decision", "route", "eligible_amount_eur", "citations", "explanation"})),
        "evidence": {c: store.get(c).claim for c in decision.citations if store.get(c)},
    }
    t0 = time.perf_counter()
    try:
        response = client.beta.messages.create(
            model=model,
            max_tokens=2000,
            system=SYSTEM,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": "Write the letter for this decision:\n"
                       + json.dumps(payload, ensure_ascii=False, indent=2)}],
        )
    except anthropic.APIConnectionError as exc:
        return {"error": f"connection error: {exc}"}
    except anthropic.RateLimitError:
        return {"error": "rate limited"}
    except anthropic.APIStatusError as exc:
        return {"error": f"API error {exc.status_code}"}
    latency = (time.perf_counter() - t0) * 1000
    if response.stop_reason == "refusal":
        return {"error": "model declined"}
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    return {"text": text, "model": response.model, "latency_ms": round(latency, 1),
            "input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    pin, pout = PRICE_PER_MTOK.get(model, PRICE_PER_MTOK[DEFAULT_MODEL])
    return input_tokens / 1e6 * pin + output_tokens / 1e6 * pout
