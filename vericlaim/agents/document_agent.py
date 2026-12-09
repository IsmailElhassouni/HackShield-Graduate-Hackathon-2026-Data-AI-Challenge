"""Document agent: extracts repair-estimate fields from PDF or text documents.

Real PDFs are read with pypdf (text layer). A PDF without a text layer is
reported as low_quality instead of being guessed (OCR is out of scope)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from ..intake import Attachment
from ..schemas import ErrorState, Evidence
from .. import vocab
from .base import AgentOutput

ESTIMATE_MARKERS = ["devis", "estimate", "quote", "repair", "reparation", "facture", "invoice"]

AMOUNT_PATTERNS = [
    r"(?:montant\s+total(?:\s+ttc)?|total\s+(?:amount|ttc|incl\.?\s*vat)|grand\s+total|total)\s*[:=]?\s*"
    r"(?P<num>\d{1,3}(?:[ .  ]?\d{3})*(?:[.,]\d{1,2})?)\s*(?:eur|€)",
]
DATE_PATTERNS = [
    r"(?:date\s+du\s+devis|date\s+of\s+estimate|estimate\s+date|date)\s*[:=]?\s*(?P<d>\d{4}-\d{2}-\d{2})",
    r"(?:date\s+du\s+devis|date\s+of\s+estimate|estimate\s+date|date)\s*[:=]?\s*(?P<dd>\d{2})/(?P<mm>\d{2})/(?P<yy>\d{4})",
]
REF_PATTERN = r"(?:reference|ref\.?|numero)\s*[:=]?\s*(?P<r>[A-Z0-9][A-Z0-9-]{2,})"
ZONE_PATTERN = r"(?:zone|parts?|pieces?|damaged\s+area)\s*[:=]\s*(?P<z>[^\n]+)"


def read_text(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader  # local import keeps the dependency optional for .txt claims
        reader = PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    return path.read_text(encoding="utf-8", errors="replace")


def _to_number(raw: str) -> float:
    s = raw.replace(" ", "").replace(" ", "").replace(" ", "")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    return float(s)


def parse_estimate(text: str) -> dict:
    folded = vocab.fold(text)
    out: dict = {"is_estimate": any(m in folded for m in ESTIMATE_MARKERS)}
    for pat in AMOUNT_PATTERNS:
        m = re.search(pat, folded)
        if m:
            out["amount_eur"] = _to_number(m.group("num"))
            out["amount_line"] = m.group(0).strip()
            break
    for pat in DATE_PATTERNS:
        m = re.search(pat, folded)
        if m:
            try:
                d = date.fromisoformat(m.group("d")) if "d" in m.groupdict() and m.group("d") else \
                    date(int(m.group("yy")), int(m.group("mm")), int(m.group("dd")))
                out["estimate_date"] = d.isoformat()
            except ValueError:
                out["date_invalid"] = m.group(0)
            break
    m = re.search(REF_PATTERN, text, flags=re.IGNORECASE)
    if m:
        out["reference"] = m.group("r")
    m = re.search(ZONE_PATTERN, text, flags=re.IGNORECASE)
    if m:
        out["zone_text"] = m.group("z").strip()
        out["zones"] = vocab.zones_in(m.group("z"))
    elif out["is_estimate"]:
        out["zones"] = vocab.zones_in(text)
    return out


def analyse_documents(attachments: list[Attachment]) -> AgentOutput:
    result = AgentOutput()
    for att in attachments:
        if att.kind != "document" or not att.usable:
            continue
        stem = vocab.slug(att.path.stem)
        try:
            text = read_text(att.path)
        except Exception as exc:  # corrupt PDF, permission error...
            result.issues.append((ErrorState.LOW_QUALITY, f"{att.ref}: unreadable document ({type(exc).__name__})."))
            result.evidences.append(_unusable(stem, att, f"could not be read ({type(exc).__name__})"))
            continue
        if len(text.strip()) < 20:
            result.issues.append((ErrorState.LOW_QUALITY, f"{att.ref}: no usable text layer (scanned or empty)."))
            result.evidences.append(_unusable(stem, att, "has no usable text layer"))
            continue

        fields = parse_estimate(text)
        if not fields["is_estimate"]:
            result.evidences.append(Evidence(
                evidence_id=f"ev-pdf-{stem}-type", source_type="pdf", source_ref=att.ref,
                claim=f"Document {att.ref} is not recognised as a repair estimate.",
                confidence=0.7, attributes={"kind": "document_other"}))
            continue

        if "amount_eur" in fields:
            result.evidences.append(Evidence(
                evidence_id=f"ev-pdf-{stem}-amount", source_type="pdf",
                source_ref=f"{att.ref}#{fields['amount_line']}",
                claim=f"The repair estimate states a total of {fields['amount_eur']:g} EUR.",
                confidence=0.97, attributes={"kind": "estimate_amount", "amount_eur": fields["amount_eur"]}))
        else:
            result.issues.append((ErrorState.EXTRACTION_FAILED, f"{att.ref}: total amount not found."))

        if "estimate_date" in fields:
            result.evidences.append(Evidence(
                evidence_id=f"ev-pdf-{stem}-date", source_type="pdf", source_ref=f"{att.ref}#date",
                claim=f"The repair estimate is dated {fields['estimate_date']}.",
                confidence=0.97, attributes={"kind": "estimate_date", "estimate_date": fields["estimate_date"]}))
        elif "date_invalid" in fields:
            result.issues.append((ErrorState.EXTRACTION_FAILED, f"{att.ref}: invalid date '{fields['date_invalid']}'."))

        if fields.get("zones"):
            result.evidences.append(Evidence(
                evidence_id=f"ev-pdf-{stem}-zone", source_type="pdf", source_ref=f"{att.ref}#zone",
                claim=f"The repair estimate covers: {fields.get('zone_text', ', '.join(fields['zones']))}.",
                confidence=0.9, attributes={"kind": "estimate_zone", "zones": fields["zones"],
                                            "zone_text": fields.get("zone_text")}))

        if "reference" in fields:
            result.evidences.append(Evidence(
                evidence_id=f"ev-pdf-{stem}-reference", source_type="pdf", source_ref=f"{att.ref}#reference",
                claim=f"The repair estimate reference is {fields['reference']}.",
                confidence=0.95, attributes={"kind": "estimate_reference", "reference": fields["reference"]}))
    return result


def _unusable(stem: str, att: Attachment, why: str) -> Evidence:
    return Evidence(
        evidence_id=f"ev-pdf-{stem}-unusable", source_type="pdf", source_ref=att.ref,
        claim=f"Document {att.ref} {why}; its content could not be used.",
        confidence=1.0, attributes={"kind": "attachment_unusable", "modality": "document"})
