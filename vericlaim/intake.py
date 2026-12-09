"""Claim intake: load, normalise and validate an incoming claim file.

Two input layouts are accepted:
  * the synthetic-dataset layout (claims.json + policies.json, attachments as paths);
  * the sample-claim layout (one claim.json with an inline policy and typed attachments).
Validation never raises on bad data: it records issues with an ErrorState so the
orchestrator can keep an observable, exploitable state.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .schemas import ErrorState

IMAGE_EXT = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".bmp"}
DOCUMENT_EXT = {".pdf", ".txt", ".md"}
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".ogg"}

COVERAGE_ALIASES = {
    "dommages collision": "collision_damage",
    "collision": "collision_damage",
    "collision_damage": "collision_damage",
    "vol": "theft",
    "theft": "theft",
    "bris de glace": "glass",
    "glass": "glass",
    "responsabilite civile": "third_party_liability",
    "third_party_liability": "third_party_liability",
}


@dataclass
class Attachment:
    path: Path
    ref: str  # path as written in the claim file
    kind: str  # image | document | audio | unknown
    exists: bool = True
    usable: bool = True
    issue: str = ""


@dataclass
class Issue:
    state: ErrorState
    message: str
    fatal: bool = False


@dataclass
class ClaimFile:
    claim_id: str
    policy_id: str | None
    incident_date: date | None
    incident_type: str | None
    description: str
    location: str | None
    declared_amount_eur: float | None
    declared_at: str | None
    attachments: list[Attachment]
    policy: dict[str, Any] | None
    source_path: str
    raw: dict[str, Any] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)

    @property
    def fatal(self) -> bool:
        return any(i.fatal for i in self.issues)


def _kind_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in DOCUMENT_EXT:
        return "document"
    if ext in AUDIO_EXT:
        return "audio"
    return "unknown"


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _normalise_policy(policy: dict[str, Any]) -> dict[str, Any]:
    cov = policy.get("coverage", [])
    if isinstance(cov, str):
        cov = [cov]
    norm = [COVERAGE_ALIASES.get(str(c).strip().lower(), str(c).strip().lower()) for c in cov]
    out = dict(policy)
    out["coverage"] = norm
    return out


def load_policies(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {p["policy_id"]: _normalise_policy(p) for p in data}


def normalise_claim(
    raw: dict[str, Any], base_dir: Path, policies: dict[str, dict[str, Any]], source: str
) -> ClaimFile:
    """Map either input layout to a ClaimFile and record validation issues."""
    issues: list[Issue] = []
    incident = raw.get("incident") or {}
    if not isinstance(incident, dict):
        incident = {}
        issues.append(Issue(ErrorState.INVALID_INPUT, "Field 'incident' is not an object.", True))

    claim_id = str(raw.get("claim_id") or "").strip()
    if not claim_id:
        issues.append(Issue(ErrorState.INVALID_INPUT, "Missing claim_id.", True))
        claim_id = "UNKNOWN"

    incident_date = _parse_date(incident.get("date"))
    if incident.get("date") is None:
        issues.append(Issue(ErrorState.INVALID_INPUT, "Missing incident date.", True))
    elif incident_date is None:
        issues.append(Issue(ErrorState.INVALID_INPUT, f"Invalid incident date: {incident.get('date')!r}.", True))

    description = str(incident.get("description") or "").strip()
    if not description:
        issues.append(Issue(ErrorState.INVALID_INPUT, "Missing incident description (clause C-03).", True))

    amount = raw.get("estimated_amount_eur", incident.get("estimated_amount_eur"))
    try:
        amount = float(amount) if amount is not None else None
        if amount is not None and amount < 0:
            issues.append(Issue(ErrorState.INVALID_INPUT, "Negative declared amount."))
            amount = None
    except (TypeError, ValueError):
        issues.append(Issue(ErrorState.INVALID_INPUT, f"Declared amount is not a number: {amount!r}."))
        amount = None

    # Policy: inline (sample-claim layout) or looked up (synthetic layout).
    policy: dict[str, Any] | None = None
    policy_id = raw.get("policy_id")
    if isinstance(raw.get("policy"), dict):
        policy = _normalise_policy(raw["policy"])
        policy_id = policy.get("policy_id", policy_id)
    elif policy_id:
        policy = policies.get(policy_id)
    if policy is None:
        issues.append(Issue(ErrorState.INVALID_INPUT, f"Policy {policy_id!r} not found; coverage cannot be checked."))

    # Attachments: strings or {"type", "path"} objects.
    attachments: list[Attachment] = []
    raw_atts = raw.get("attachments") or []
    if not isinstance(raw_atts, list):
        issues.append(Issue(ErrorState.INVALID_INPUT, "Field 'attachments' is not a list."))
        raw_atts = []
    for item in raw_atts:
        ref = item.get("path") if isinstance(item, dict) else item
        if not isinstance(ref, str) or not ref:
            issues.append(Issue(ErrorState.INVALID_INPUT, f"Malformed attachment entry: {item!r}."))
            continue
        path = (base_dir / ref).resolve()
        att = Attachment(path=path, ref=ref, kind=_kind_for(path))
        if att.kind == "unknown":
            att.usable = False
            att.issue = f"Unsupported file type '{path.suffix}'."
            issues.append(Issue(ErrorState.INVALID_INPUT, f"{ref}: {att.issue}"))
        elif att.kind == "audio":
            att.usable = False
            att.issue = "Audio is not analysed by this prototype."
            issues.append(Issue(ErrorState.INVALID_INPUT, f"{ref}: {att.issue}"))
        if not path.exists():
            att.exists = False
            att.usable = False
            att.issue = "File not found."
            issues.append(Issue(ErrorState.INVALID_INPUT, f"{ref}: attachment file not found."))
        elif path.stat().st_size == 0:
            att.usable = False
            att.issue = "Empty file."
            issues.append(Issue(ErrorState.LOW_QUALITY, f"{ref}: empty file."))
        attachments.append(att)

    return ClaimFile(
        claim_id=claim_id,
        policy_id=policy_id,
        incident_date=incident_date,
        incident_type=(incident.get("type") or raw.get("incident_type")),
        description=description,
        location=incident.get("location"),
        declared_amount_eur=amount,
        declared_at=raw.get("declared_at"),
        attachments=attachments,
        policy=policy,
        source_path=source,
        raw=raw,
        issues=issues,
    )


def load_dataset(dataset_dir: Path) -> list[ClaimFile]:
    """Load every claim of a dataset directory (synthetic layout)."""
    dataset_dir = Path(dataset_dir)
    policies = load_policies(dataset_dir / "policies.json")
    raw_claims = json.loads((dataset_dir / "claims.json").read_text(encoding="utf-8"))
    return [
        normalise_claim(c, dataset_dir, policies, f"{dataset_dir.name}/claims.json")
        for c in raw_claims
    ]


def load_single_claim(claim_json: Path, policies_json: Path | None = None) -> ClaimFile:
    """Load a one-claim folder (sample-claim layout)."""
    claim_json = Path(claim_json)
    try:
        raw = json.loads(claim_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        cf = normalise_claim({}, claim_json.parent, {}, str(claim_json))
        cf.issues.insert(0, Issue(ErrorState.INVALID_INPUT, f"Unreadable claim file: {exc}", True))
        return cf
    policies = load_policies(policies_json) if policies_json else {}
    return normalise_claim(raw, claim_json.parent, policies, str(claim_json))
