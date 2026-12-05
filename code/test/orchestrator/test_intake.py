import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(__file__))   # p2_fakes sits next to the tests (no conftest.py)
from p2_fakes import DEMO1, DEMO2, DEMO3, DEMO4, ENTITY_INDEX, PARAPHRASES  # noqa: E402

from swarm.orchestrator.intake import extract_entities, parse_objective, parse_window
from swarm.orchestrator.llm import MockLLM, NoLLM

EXPECTED = {
    DEMO1: ("investigation", ["V-07"], 90, ["controls", "exposure", "obligations"]),
    DEMO2: ("investigation", ["V-12"], 90, ["notification_terms", "subcontracting"]),
    DEMO3: ("investigation", ["V-07"], 90, ["record_count"]),
    DEMO4: ("discovery", [], 365, ["data_recipients"]),
}


def test_similar_names_resolve_to_different_entities():
    assert extract_entities("Cobalt Logistics was in the news", ENTITY_INDEX) == ["V-19"]
    assert extract_entities("Cobalt's incident and Cobalt Logistics", ENTITY_INDEX) == ["V-07", "V-19"]
    assert extract_entities("cobalt data services and PRINTNEST", ENTITY_INDEX) == ["V-07", "V-12"]


@pytest.mark.parametrize("text,days", [("in the last 12 months", 365), ("over the past year", 365),
                                       ("previous twelve months", 365), ("last 30 days", 30), ("no window", 90)])
def test_window_is_relative_to_fixed_asof(text, days):
    w = parse_window(text, asof="2026-02-10")
    # P4's convention: the N days before as_of, i.e. [as_of - N, as_of - 1]
    assert w["end"] == "2026-02-09" and w["days"] == days
    assert (date.fromisoformat("2026-02-10") - date.fromisoformat(w["start"])).days == days


@pytest.mark.parametrize("demo", list(EXPECTED))
def test_done_paraphrases_give_identical_spec(demo):
    otype, ents, days, outputs = EXPECTED[demo]
    specs = {}
    for text in PARAPHRASES[demo]:
        r = parse_objective(text, ENTITY_INDEX)
        specs[text] = r.spec
        assert (r.spec.objective_type, r.spec.entity_ids, r.spec.requested_outputs) == (otype, ents, outputs), text
        assert r.spec.time_window["days"] == days, text
    assert len(set(s.model_dump_json() for s in specs.values())) == 1   # byte-identical specs
    assert len(PARAPHRASES[demo]) >= 10


def test_entities_extracted_before_tokenizing():
    r = parse_objective(DEMO1, ENTITY_INDEX, tokenize=lambda t: t.replace("Cobalt", "<VENDOR_x>"))
    assert r.spec.entity_ids == ["V-07"] and "Cobalt" not in r.tokenized_objective


def test_llm_fills_in_what_rules_miss_and_never_invents_outputs():
    llm = MockLLM({"requested_outputs": ["controls", "not_a_real_output"]})
    r = parse_objective("Tell me about Cobalt", ENTITY_INDEX, llm=llm)
    assert (r.outputs_source, r.spec.requested_outputs) == ("llm", ["controls"])
    # partial rule match: "notify us on time" isn't in the rules, the LLM adds obligations
    llm2 = MockLLM({"requested_outputs": ["obligations", "controls"]})
    r = parse_objective("Did Cobalt notify us on time, and are our safeguards adequate?", ENTITY_INDEX, llm=llm2)
    assert (r.outputs_source, r.spec.requested_outputs) == ("rules+llm", ["controls", "obligations"])


def test_junk_llm_output_falls_back_to_rules():
    r = parse_objective(DEMO2, ENTITY_INDEX, llm=MockLLM(lambda m, s: ["not", "a", "dict"]))
    assert r.spec.requested_outputs == ["notification_terms", "subcontracting"] and r.outputs_source == "rules"


def test_no_llm_falls_back_to_default_output():
    r = parse_objective("Tell me about Cobalt", ENTITY_INDEX, llm=NoLLM())
    assert (r.outputs_source, r.spec.requested_outputs) == ("default", ["exposure"])


@pytest.mark.parametrize("text,days", [("in the last five years", 1825), ("past ten days", 10),
                                       ("past few months", 90), ("over the last several weeks", 90),
                                       ("last 0 days", 90), ("past year", 365)])
def test_number_words_and_nonsense_counts(text, days):
    w = parse_window(text, asof="2026-02-12")
    assert w["days"] == days and w["start"] <= w["end"]


def test_aliases_with_punctuation_match_and_keep_span_priority():
    index = {"acme inc.": "V-1", "customer onboarding (kyc)": "PR-ONB", "onboarding": "PR-X"}
    assert extract_entities("What did Acme Inc. do?", index) == ["V-1"]
    assert extract_entities("Check customer onboarding (KYC) controls", index) == ["PR-ONB"]
