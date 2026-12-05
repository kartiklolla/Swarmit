import pytest

from swarm.orchestrator.models import IllegalTransition, ObjectiveSpec, SwarmState as S, check_transition


def test_spec_is_canonical_regardless_of_order():
    a = ObjectiveSpec(objective_type="investigation", entity_ids=["V-12", "V-07", "V-07"],
                      time_window={"start": "2025-11-12", "end": "2026-02-10", "days": 90},
                      requested_outputs=["obligations", "exposure"])
    b = ObjectiveSpec(objective_type="investigation", entity_ids=["V-07", "V-12"],
                      time_window={"days": 90, "end": "2026-02-10", "start": "2025-11-12"},
                      requested_outputs=["exposure", "obligations"])
    assert a == b and a.key("cat1") == b.key("cat1")
    assert a.key("cat1") != a.key("cat2")   # catalogue change invalidates cached plans


def test_happy_path_transitions_are_legal():
    path = [S.FORMING, S.ACTIVE, S.AWAITING_HUMAN, S.ACTIVE, S.CONSOLIDATING, S.IN_REVIEW, S.DISSOLVED]
    for old, new in zip(path, path[1:]):
        check_transition(old, new)


@pytest.mark.parametrize("old,new", [(S.FORMING, S.IN_REVIEW), (S.DISSOLVED, S.ACTIVE), (S.IN_REVIEW, S.ACTIVE)])
def test_illegal_transitions_raise(old, new):
    with pytest.raises(IllegalTransition):
        check_transition(old, new)
