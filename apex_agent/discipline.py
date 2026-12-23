"""Deterministic hunt discipline: coverage honesty, impact bounds, kill gates.

Pure functions, no I/O, no model calls. Every helper fails closed: missing
or vague input produces an explicit error or a capped verdict, never a pass.
Severity language follows common contest practice (impact plus likelihood,
program table governs) and web practice (prerequisite and interaction stated
honestly); this module never upgrades a claim, it only bounds one.
"""

import hashlib
import re

SEVERITIES = ("informational", "low", "medium", "high", "critical")
_RANK = {name: i for i, name in enumerate(SEVERITIES)}

COVERAGE_STATUSES = ("reviewed", "tested", "blocked", "unreviewed")


def _text(value, minimum=12):
    return isinstance(value, str) and len(value.strip()) >= minimum


# --- Coverage denominator ledger -------------------------------------------

def coverage_ledger(entries):
    """Summarise coverage against its denominator so partial work cannot
    read as a clean bill of health. Entries are dicts with a status field."""
    counts = {status: 0 for status in COVERAGE_STATUSES}
    unknown = 0
    for entry in entries or []:
        status = entry.get("status") if isinstance(entry, dict) else None
        if status in counts:
            counts[status] += 1
        else:
            unknown += 1
    denominator = sum(counts.values()) + unknown
    done = counts["reviewed"] + counts["tested"]
    ratio = (done / denominator) if denominator else 0.0
    return {
        "denominator": denominator,
        "counts": counts,
        "unknown_status": unknown,
        "done": done,
        "ratio": round(ratio, 4),
        "complete": bool(denominator) and done == denominator and not unknown,
        "honest_summary": (
            f"{done}/{denominator} surfaces reviewed or tested"
            f" ({ratio:.0%}); {counts['blocked']} blocked,"
            f" {counts['unreviewed'] + unknown} not established"
        ),
    }


# --- Impact premise: who loses what ----------------------------------------

def validate_impact_premise(premise):
    """A premise names the loser, the loss, a numeric bound, and the
    prerequisite. Returns a list of errors; empty means usable."""
    if not isinstance(premise, dict):
        return ["impact premise must be an object"]
    errors = []
    if not _text(premise.get("who"), 3):
        errors.append("impact premise must name who loses")
    if not _text(premise.get("loses_what")):
        errors.append("impact premise must state what is lost")
    bound = premise.get("bound_usd")
    if not isinstance(bound, (int, float)) or isinstance(bound, bool) or bound < 0:
        errors.append("impact premise needs a non-negative numeric bound_usd")
    if not _text(premise.get("prerequisite")):
        errors.append("impact premise must state the prerequisite honestly")
    return errors


def severity_cap(bound_usd, *, privileged=False, grief_only=False,
                 theoretical=False, user_interaction=False):
    """Highest severity the stated facts can support. Caps only; a program
    table may set a lower ceiling and always wins over this bound."""
    if theoretical or bound_usd is None:
        return "informational"
    if bound_usd <= 0:
        cap = "low" if grief_only else "informational"
    elif bound_usd < 100:
        cap = "low"
    elif bound_usd < 10000:
        cap = "medium"
    elif bound_usd < 100000:
        cap = "high"
    else:
        cap = "critical"
    if grief_only:
        cap = SEVERITIES[min(_RANK[cap], _RANK["medium"])]
    if privileged:
        cap = SEVERITIES[min(_RANK[cap], _RANK["medium"])]
    if user_interaction and cap == "critical":
        cap = "high"
    return cap


def bound_severity(claimed, bound_usd, **flags):
    """Return (allowed_severity, capped_bool) for a claimed severity."""
    if claimed not in _RANK:
        raise ValueError(f"unknown severity {claimed!r}")
    cap = severity_cap(bound_usd, **flags)
    allowed = SEVERITIES[min(_RANK[claimed], _RANK[cap])]
    return allowed, allowed != claimed


# --- Contradiction cards: at most two live, witness must assert ------------

MAX_LIVE_CARDS = 2
_ASSERT_RE = re.compile(r"\b(assert|assertEq|assertTrue|assertFalse|require|revert|expect)\b")


def validate_cards(cards):
    """Each live card states an impossible state, an economics extract, and
    a witness containing an executable assertion. More than two live cards
    is spray, not focus, and is rejected."""
    errors = []
    live = [c for c in (cards or []) if isinstance(c, dict) and c.get("live", True)]
    if len(live) > MAX_LIVE_CARDS:
        errors.append(f"at most {MAX_LIVE_CARDS} live cards allowed, got {len(live)}")
    for i, card in enumerate(cards or []):
        if not isinstance(card, dict):
            errors.append(f"card {i} must be an object")
            continue
        if not card.get("live", True):
            continue
        if not _text(card.get("impossible_state")):
            errors.append(f"card {i} must state the impossible state")
        if not _text(card.get("extract")):
            errors.append(f"card {i} must state who extracts what value")
        witness = card.get("witness") or ""
        if not _ASSERT_RE.search(witness):
            errors.append(f"card {i} witness must compile to an assertion")
        if not _text(card.get("kill_attempt")):
            errors.append(f"card {i} needs a recorded kill attempt")
    return errors


# --- Kill gates -------------------------------------------------------------

KILL_GATES = (
    "in_scope", "reachable", "prerequisite_honest", "no_existing_protection",
    "control_case", "concrete_value", "not_duplicate", "program_fit",
)


def evaluate_kill_gates(verdicts):
    """verdicts maps gate name to PASS, FAIL, or UNRESOLVED. Any FAIL kills
    the claim; any missing or unresolved gate holds it; only all PASS ships."""
    verdicts = verdicts or {}
    failed = [g for g in KILL_GATES if verdicts.get(g) == "FAIL"]
    unresolved = [g for g in KILL_GATES if verdicts.get(g) not in ("PASS", "FAIL")]
    if failed:
        verdict = "kill"
    elif unresolved:
        verdict = "hold"
    else:
        verdict = "pass"
    return {"verdict": verdict, "failed": failed, "unresolved": unresolved,
            "passed": [g for g in KILL_GATES if verdicts.get(g) == "PASS"]}


# --- Duplicate exclusion ----------------------------------------------------

def _normalise(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def finding_fingerprint(finding):
    """Stable identity from location plus root cause, insensitive to title
    wording churn. Same bug retitled keeps the same fingerprint."""
    basis = "|".join([
        _normalise(finding.get("file", "")),
        _normalise(finding.get("root_cause") or finding.get("title", "")),
        _normalise(finding.get("impact_class", "")),
    ])
    return hashlib.sha256(basis.encode()).hexdigest()[:16]


def exclude_duplicates(findings, known_fingerprints=()):
    """Split findings into (fresh, duplicates) against known fingerprints
    and against each other, first occurrence wins."""
    seen = set(known_fingerprints or ())
    fresh, duplicates = [], []
    for finding in findings or []:
        fp = finding_fingerprint(finding)
        if fp in seen:
            duplicates.append(finding)
        else:
            seen.add(fp)
            fresh.append(finding)
    return fresh, duplicates


# --- Barbell target selection ----------------------------------------------

def score_target(target):
    """Expected-value score from payout, competition, fit, fee, deadline.
    Missing numbers score as zero value, never as optimism."""
    payout = target.get("payout_usd") or 0
    submissions = target.get("submissions") or 0
    fit = target.get("fit") or 0  # 0..1 honest skill match
    fee = target.get("fee_usd") or 0
    days = target.get("days_left")
    if payout <= 0 or fit <= 0:
        return 0.0
    crowding = 1.0 / (1.0 + submissions / 100.0)
    urgency = 1.0 if days is None else max(0.2, min(1.0, days / 14.0))
    return round(payout * fit * crowding * urgency - fee, 2)


def select_barbell(targets, base_count=2, swing_count=1):
    """Base flow: steady, winnable targets. Swing: high payout, lower odds.
    A target is swing when payout is at least 5x the median base payout."""
    scored = sorted(
        (dict(t, score=score_target(t)) for t in (targets or [])),
        key=lambda t: t["score"], reverse=True,
    )
    viable = [t for t in scored if t["score"] > 0]
    if not viable:
        return {"base": [], "swing": [], "skip": scored}
    payouts = sorted(t.get("payout_usd") or 0 for t in viable)
    median = payouts[len(payouts) // 2] or 1
    swing_pool = [t for t in viable if (t.get("payout_usd") or 0) >= 5 * median]
    swing = swing_pool[:swing_count]
    rest = [t for t in viable if t not in swing]
    base = rest[:base_count]
    chosen = {id(t) for t in base + swing}
    skip = [t for t in scored if id(t) not in chosen]
    return {"base": base, "swing": swing, "skip": skip}


# --- Evidence gate: ready to push ------------------------------------------

def evaluate_evidence_gate(record):
    """All of scope proof, prerequisite, runnable PoC, kill attempt,
    duplicate check, program severity mapping, and a valid impact premise
    must be present before a report is pushed. Returns ready plus gaps."""
    record = record or {}
    gaps = []
    if not _text(record.get("scope_proof")):
        gaps.append("scope_proof")
    if not _text(record.get("prerequisite")):
        gaps.append("prerequisite")
    if not _text(record.get("poc_command"), 3) or record.get("poc_exit_code") != 0:
        gaps.append("runnable_poc")
    if not _text(record.get("kill_attempt")):
        gaps.append("kill_attempt")
    if record.get("dupe_checked") is not True:
        gaps.append("dupe_check")
    if not _text(record.get("program_severity_map")):
        gaps.append("program_severity_map")
    premise_errors = validate_impact_premise(record.get("impact_premise"))
    if premise_errors:
        gaps.append("impact_premise")
    gates = evaluate_kill_gates(record.get("kill_gates"))
    if gates["verdict"] != "pass":
        gaps.append("kill_gates")
    return {"ready": not gaps, "gaps": gaps, "kill_gates": gates,
            "impact_premise_errors": premise_errors}
