"""Form agent: turns the declared claim form into structured evidence."""

from __future__ import annotations

from ..intake import ClaimFile
from ..schemas import Evidence
from .. import vocab


def analyse_form(claim: ClaimFile) -> list[Evidence]:
    src = claim.source_path
    ev: list[Evidence] = []

    if claim.incident_date:
        ev.append(Evidence(
            evidence_id="ev-form-incident-date",
            source_type="form",
            source_ref=f"{src}#/incident/date",
            claim=f"The declared incident date is {claim.incident_date.isoformat()}.",
            confidence=1.0,
            attributes={"kind": "incident_date", "incident_date": claim.incident_date.isoformat()},
        ))

    declared_type = (claim.incident_type or "").strip().lower() or None
    text_perils = vocab.perils_in(claim.description)
    peril = declared_type or (text_perils[0] if text_perils else None)
    ev.append(Evidence(
        evidence_id="ev-form-incident-type",
        source_type="form",
        source_ref=f"{src}#/incident/type",
        claim=(f"The declared incident type is '{peril}'." if peril
               else "No incident type is declared and none could be inferred from the description."),
        confidence=1.0 if declared_type else (0.6 if peril else 0.3),
        attributes={"kind": "incident_type", "peril": peril, "declared": bool(declared_type),
                    "perils_in_text": text_perils},
    ))

    if claim.description:
        zones = vocab.zones_in(claim.description)
        if peril == "mechanical_failure" and "engine" not in zones:
            zones.append("engine")
        severity = vocab.declared_severity(claim.description)
        hedges = vocab.words_present(claim.description, vocab.HEDGING_WORDS)
        unwitnessed = vocab.words_present(claim.description, vocab.UNWITNESSED_WORDS)
        ev.append(Evidence(
            evidence_id="ev-form-description",
            source_type="form",
            source_ref=f"{src}#/incident/description",
            claim=f"The claimant describes the incident as: \"{claim.description}\"",
            confidence=1.0,
            attributes={"kind": "description", "text": claim.description, "zones": zones,
                        "declared_severity": severity, "hedging_terms": hedges,
                        "unwitnessed_terms": unwitnessed},
        ))

    if claim.declared_amount_eur is not None:
        ev.append(Evidence(
            evidence_id="ev-form-declared-amount",
            source_type="form",
            source_ref=f"{src}#/estimated_amount_eur",
            claim=f"The claimant declares an estimated amount of {claim.declared_amount_eur:g} EUR.",
            confidence=1.0,
            attributes={"kind": "declared_amount", "amount_eur": claim.declared_amount_eur},
        ))

    if claim.declared_at:
        ev.append(Evidence(
            evidence_id="ev-form-declared-at",
            source_type="form",
            source_ref=f"{src}#/declared_at",
            claim=f"The claim was declared at {claim.declared_at}.",
            confidence=1.0,
            attributes={"kind": "declared_at", "declared_at": claim.declared_at},
        ))

    inventory = {
        "images_submitted": sum(a.kind == "image" for a in claim.attachments),
        "documents_submitted": sum(a.kind == "document" for a in claim.attachments),
        "unusable": [{"ref": a.ref, "issue": a.issue} for a in claim.attachments if not a.usable],
    }
    ev.append(Evidence(
        evidence_id="ev-form-attachments",
        source_type="form",
        source_ref=f"{src}#/attachments",
        claim=(f"{len(claim.attachments)} attachment(s) submitted: {inventory['images_submitted']} image(s), "
               f"{inventory['documents_submitted']} document(s); {len(inventory['unusable'])} unusable at intake."),
        confidence=1.0,
        attributes={"kind": "attachment_inventory", **inventory},
    ))
    return ev
