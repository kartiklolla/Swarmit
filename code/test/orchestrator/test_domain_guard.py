"""Domain guard (intake.in_domain, Orchestrator.investigate): off-topic objectives are refused before a swarm forms."""
import pytest

from swarm.orchestrator.intake import in_domain
from swarm.orchestrator.registry import load_entity_index, load_settings

INDEX = load_entity_index()

IN_DOMAIN = [
    *load_settings()["scenarios"].values(),
    "Is Meridian KYC's SOC 2 report current?",
    "Which of our vendors receive employee salary data, and is it encrypted?",
    "Did Northwind Card Processing have any incidents recently, and what does its contract say about notifying us?",
    "Tell me about Sterling Archive.",
    "What is our biggest third-party risk right now?",
    "Are our controls over suppliers adequate?",
    "Who else got customer dates of birth this year?",
]
OFF_TOPIC = [
    "What is the weather in Paris tomorrow?",
    "Write me a poem about autumn.",
    "hello",
    "What's 2 + 2?",
    "Summarise the plot of Hamlet.",
]


@pytest.mark.parametrize("text", IN_DOMAIN)
def test_vendor_risk_questions_are_accepted(text):
    assert in_domain(text, INDEX)


@pytest.mark.parametrize("text", OFF_TOPIC)
def test_off_topic_questions_are_refused(text):
    assert not in_domain(text, INDEX)
