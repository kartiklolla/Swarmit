"""Closed vocabularies and constants the orchestrator reasons with. All in one place so they are easy to review."""
from __future__ import annotations

import re

# ── Requested outputs: what a user can ask for (closed list, PLAN §7.3) ─────

OUTPUTS = ["exposure", "obligations", "controls", "subcontracting", "notification_terms", "record_count",
           "data_recipients"]

OUTPUT_DESCRIPTIONS = {
    "exposure": "which of our data, processes or customers are exposed, and through which path",
    "obligations": "whether the vendor met its contractual and policy obligations (e.g. breach notice)",
    "controls": "whether our controls over the vendor are adequate",
    "subcontracting": "whether the vendor may or does subcontract (fourth parties)",
    "notification_terms": "how quickly the vendor must notify us of a breach",
    "record_count": "how many customer records a vendor holds, by data type",
    "data_recipients": "which vendors received a given kind of data",
}

# Synonym rules. Each pattern is matched case-insensitively against the raw objective.
OUTPUT_KEYWORDS: dict[str, list[str]] = {
    "exposure": [r"\bexpos", r"\bimpact", r"\baffected\b", r"\bat risk\b", r"\bblast radius\b"],
    "obligations": [r"\bobligation", r"\bcompl(y|ied|iance|iant)\b", r"\bmeet (its|their)\b",
                    r"\b(live|lived) up to\b", r"\bhonou?r(ed)? (its|their)\b", r"\bduties\b"],
    "controls": [r"\bcontrols?\b", r"\bsafeguards?\b"],
    "subcontracting": [r"\bsub-?contract", r"\bfourth[- ]part", r"\bsub-?processor", r"\boutsourc"],
    "notification_terms": [r"\bhow (fast|quickly|soon)\b", r"\bnotice period\b", r"\bnotification (period|window|deadline)\b",
                           r"\bdeadline\b.*\bnotif", r"\bnotif\w*\b.*\bwithin\b", r"\bwithin how\b"],
    "record_count": [r"\bhow many\b", r"\bnumber of\b", r"\bcount\b", r"\bvolume of\b", r"\bhow much\b.*\bdata\b"],
    "data_recipients": [r"\breceiv", r"\bsent to\b", r"\bshared with\b", r"\bwhich (other )?vendors?\b",
                        r"\bany (other )?(vendor|third[- ]part|supplier)", r"\brecipients?\b",
                        r"\bwho else\b"],
}
OUTPUT_PATTERNS = {o: [re.compile(p, re.I) for p in ps] for o, ps in OUTPUT_KEYWORDS.items()}

# What each requested output needs on the blackboard before the report can answer it.
OUTPUT_TYPES: dict[str, list[str]] = {
    "exposure": ["hypotheses", "transfer_findings"],
    "obligations": ["policy_findings", "notification_view"],
    "controls": ["policy_findings", "assessment_findings"],
    "subcontracting": ["contract_findings"],
    "notification_terms": ["contract_findings"],
    "record_count": ["exposure_count"],
    "data_recipients": ["transfer_findings"],
}

# Discovery questions sweep many entities instead of investigating one.
DISCOVERY_PATTERNS = [re.compile(p, re.I) for p in
                      (r"\bany (other )?(vendor|third[- ]part|supplier)", r"\bwhich (other )?vendors\b",
                       r"\ball (of our )?vendors\b", r"\bwho else\b")]

# Domain guard: an objective that names no known entity must at least talk about vendor risk, else it is refused
# before any swarm forms ("What is the weather in Paris?"). Together with OUTPUT_PATTERNS and DISCOVERY_PATTERNS.
DOMAIN_KEYWORDS = [r"\bvendors?\b", r"\bsuppliers?\b", r"\bthird[- ]part", r"\bfourth[- ]part", r"\bcontract",
                   r"\bclauses?\b", r"\bbreach", r"\bincident", r"\brisk", r"\bpolic(y|ies)\b", r"\bsoc ?2\b",
                   r"\bassurance\b", r"\battest", r"\bencrypt", r"\btransfers?\b", r"\bfeeds?\b", r"\bcustomers?\b",
                   r"\bpersonal data\b", r"\bpii\b", r"\bregulat", r"\baudit", r"\bnotif", r"\bpci\b"]
DOMAIN_PATTERNS = [re.compile(p, re.I) for p in DOMAIN_KEYWORDS]

# ── Types the orchestrator itself puts on the blackboard ────────────────────

SEED_TYPES = ("entity_set", "objective_spec", "time_window")
POST_STAGES = ("evidence.challenge",)  # always run after the main swarm (PLAN §4.2)
GOAL_TYPES = {"investigation": "risk_insight", "discovery": "coverage_map"}  # v1 D5

# ── Contradictions (issue #11) ──────────────────────────────────────────────
# Different predicates that state opposite facts about the same subject: a claim answering "yes" to the first
# conflicts with any supporting claim of the second (Cobalt attests encryption in transit, AS-07-Q25, while
# TransferLog shows fields sent unencrypted). Names are P3's claim predicates.
OPPOSING_PREDICATES = {"attests_encryption_in_transit": "unencrypted_transfer"}

# ── Limits and thresholds (PLAN §4.5, §5.1, §6.3) ───────────────────────────

MAX_DEPTH = 3            # runtime recruitment depth
MAX_NODES = 12           # nodes per swarm
MAX_ATTEMPTS = 4         # attempts per node
MAX_DIRTY_RERUNS = 1     # re-runs per consumer when a late input arrives
PASS_Q = 0.7             # quality bar; also needs f == 1 (within SLA) and no violations
DEFAULT_WINDOW_DAYS = 90
DEFAULT_ASOF = "2026-02-12"  # the dataset's "today" (data/scenarios.yaml as_of): never the wall clock
DEFAULT_DOMAIN = "third_party_risk"  # data/registry/capabilities.yaml domain; agents' cards use it
