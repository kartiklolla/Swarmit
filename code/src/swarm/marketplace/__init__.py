"""P1 marketplace: registry, selection, grading, scoring, recovery ladder and audit ledger.

Public API (see each module's docstring for the dictionary shapes it accepts):

- ``MarketplaceService``: the ``swarm.contracts.Marketplace`` implementation (``select`` ctx shape in
  ``selection``, ``on_failure`` history shape in ``recovery``, ``settle`` outcome shape on the method).
- ``AuditLedger``: the ``swarm.contracts.Audit`` implementation (hash chain, ``verify``, checkpoints).
- ``Registry`` / ``Seed``: catalogue loading from memory, YAML/JSON files, or ``Registry.from_registry_dir``
  for P4's ``data/registry/``.
- ``Grader`` and validator helpers; ``QualificationRunner`` for seed competences.
"""
from .audit import GENESIS, P1_EVENT_TYPES, AuditLedger, verify_events
from .grading import (GradeDetail, Grader, MarketplaceGrade, Validator, grade_violations,
                      required_artifact_fields, timeliness)
from .qualification import QualificationRunner, seed_from_grades
from .recovery import MAX_ATTEMPTS
from .registry import LEVELS, QUALIFICATION_SEED, Registry, Seed
from .scoring import (COMPETENCE_STEP, PASS_Q, QUARANTINE_BELOW, STRIKE_FACTORS, ScoreBook, score,
                      update_competence)
from .service import MarketplaceService, decision_hash, first_wrong_node

__all__ = [
    "AuditLedger", "COMPETENCE_STEP", "GENESIS", "Grader", "GradeDetail", "LEVELS", "MAX_ATTEMPTS",
    "MarketplaceGrade", "grade_violations",
    "MarketplaceService", "P1_EVENT_TYPES", "PASS_Q", "QUALIFICATION_SEED", "QUARANTINE_BELOW",
    "QualificationRunner", "Registry", "STRIKE_FACTORS", "ScoreBook", "Seed", "Validator", "decision_hash",
    "first_wrong_node", "required_artifact_fields", "score", "seed_from_grades", "timeliness",
    "update_competence", "verify_events",
]
