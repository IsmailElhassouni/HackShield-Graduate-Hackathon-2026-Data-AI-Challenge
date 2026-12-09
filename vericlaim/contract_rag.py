"""Contract retrieval (RAG without an LLM): BM25 over contract clauses.

The arbiter never hard-codes clause numbers. For each decision *need*
(coverage, exclusion, evidence requirement, fraud review, deductible) a query
is built from the claim's facts, BM25 ranks the clauses, and a topic gate
checks that the clause is really about the claim's peril (from the clause
title). Retrieved clauses are written into the EvidenceStore as
`ev-contract-c-xx` evidences carrying `clause_id`, so citations can be
validated against the store.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from . import vocab
from .schemas import Evidence

STOPWORDS = set("""a an the of to and or is are be by in on for with when which from this that it its as at
not does do any le la les de des du et ou un une est sont par pour dans sur avec""".split())
EXCLUSION_WORDS = ["excluded", "exclusion", "not covered", "exclu", "non couvert"]

NEED_QUERIES = {
    "evidence_requirement": "claimant must provide description incident reasonable evidence damage missing evidence human review",
    "fraud_review": "material contradictions declared date damage description repair estimate fraud review signal",
    "deductible": "covered claim accepted deductible subtracted eligible repair amount",
}


@dataclass
class Clause:
    clause_id: str
    title: str
    text: str
    title_perils: list[str]
    is_exclusion: bool


def _stem(tok: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if len(tok) > 4 and tok.endswith(suf):
            return tok[: -len(suf)]
    return tok


def tokenize(text: str) -> list[str]:
    return [_stem(t) for t in re.findall(r"[a-z0-9_]+", vocab.fold(text)) if t not in STOPWORDS]


def parse_contract(path: Path) -> list[Clause]:
    text = Path(path).read_text(encoding="utf-8")
    clauses = []
    pattern = r"^##\s*Clause\s+(?P<id>[A-Z]-\d+)\s*[-–]\s*(?P<title>[^\n]+)\n(?P<body>.*?)(?=^##\s|\Z)"
    for m in re.finditer(pattern, text, flags=re.MULTILINE | re.DOTALL):
        title, body = m.group("title").strip(), m.group("body").strip()
        clauses.append(Clause(
            clause_id=m.group("id"), title=title, text=body,
            title_perils=vocab.perils_in(title),
            is_exclusion=any(w in vocab.fold(body) for w in EXCLUSION_WORDS),
        ))
    if not clauses:
        raise ValueError(f"No clause found in contract {path}")
    return clauses


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.avgdl = sum(map(len, docs)) / len(docs)
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in docs]

    def score(self, query: list[str], i: int) -> float:
        dl = len(self.docs[i])
        s = 0.0
        for t in query:
            if t in self.tf[i]:
                f = self.tf[i][t]
                s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
        return s


class ContractIndex:
    def __init__(self, contract_path: Path):
        self.path = Path(contract_path)
        self.clauses = parse_contract(self.path)
        self.bm25 = BM25([tokenize(c.title + " " + c.text) for c in self.clauses])

    def search(self, query: str, top_k: int = 3) -> list[tuple[Clause, float]]:
        q = tokenize(query)
        ranked = sorted(((c, self.bm25.score(q, i)) for i, c in enumerate(self.clauses)),
                        key=lambda x: x[1], reverse=True)
        return [(c, s) for c, s in ranked[:top_k] if s > 0]

    def retrieve_for_claim(self, peril: str | None, description: str) -> dict[str, tuple[Clause, float, str] | None]:
        """Return, for each decision need, the best gated clause (or None)."""
        peril_terms = " ".join(vocab.PERIL_KEYWORDS.get(peril or "", [])) + " " + (peril or "").replace("_", " ")
        queries = {
            "coverage": f"{peril_terms} damage covered policy effective dates consistent declared event {description}",
            "exclusion": f"{peril_terms} excluded exclusion without insured {description}",
            **NEED_QUERIES,
        }
        out: dict[str, tuple[Clause, float, str] | None] = {}
        for need, query in queries.items():
            best = None
            for clause, score in self.search(query, top_k=len(self.clauses)):
                if need == "coverage" and not (peril in clause.title_perils and not clause.is_exclusion):
                    continue
                if need == "exclusion" and not (peril in clause.title_perils and clause.is_exclusion):
                    continue
                best = (clause, round(score, 3), query)
                break
            out[need] = best
        return out


def clause_evidence(clause: Clause, need: str, score: float, query: str, contract_ref: str) -> Evidence:
    return Evidence(
        evidence_id=f"ev-contract-{vocab.slug(clause.clause_id)}",
        source_type="contract",
        source_ref=f"{contract_ref}#{clause.clause_id}",
        claim=f"Clause {clause.clause_id} ({clause.title}): {clause.text}",
        confidence=1.0,
        attributes={"kind": "contract_clause", "clause_id": clause.clause_id, "title": clause.title,
                    "needs": [need], "retrieval_score": score, "query": query,
                    "is_exclusion": clause.is_exclusion},
    )
