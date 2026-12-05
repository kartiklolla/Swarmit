import json

import httpx
import pytest

from swarm.orchestrator.llm import LLMClient, LLMUnavailable, MockLLM, cache_key

MSGS = [{"role": "user", "content": "plan this"}]
SCHEMA = {"type": "object"}


def _transport(seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = {"choices": [{"message": {"content": json.dumps({"capabilities": ["kg.dependencies"]})}}]}
        return httpx.Response(200, json=body)
    return httpx.MockTransport(handler)


def test_cache_key_is_stable_and_sensitive():
    assert cache_key("m", MSGS, SCHEMA) == cache_key("m", [dict(MSGS[0])], dict(SCHEMA))
    assert cache_key("m", MSGS, SCHEMA) != cache_key("m2", MSGS, SCHEMA)


def test_no_key_and_no_cache_raises(tmp_path):
    with pytest.raises(LLMUnavailable):
        LLMClient(cache_dir=tmp_path).complete(MSGS, SCHEMA)


def test_readwrite_records_cassette_without_secrets_then_replays_offline(tmp_path):
    seen = []
    live = LLMClient("https://llm.example/v1", "sk-SECRET", "m", "readwrite", tmp_path, transport=_transport(seen))
    assert live.complete(MSGS, SCHEMA) == {"capabilities": ["kg.dependencies"]}
    req = json.loads(seen[0].content)
    assert req["temperature"] == 0 and seen[0].headers["authorization"] == "Bearer sk-SECRET"
    cassette = next(tmp_path.iterdir()).read_text()
    assert "sk-SECRET" not in cassette and "authorization" not in cassette.lower()

    offline = LLMClient(cache_dir=tmp_path, model="m")          # no key, readonly
    assert offline.complete(MSGS, SCHEMA) == {"capabilities": ["kg.dependencies"]}


def test_readonly_does_not_write(tmp_path):
    LLMClient("https://x/v1", "k", "m", "readonly", tmp_path, transport=_transport([])).complete(MSGS, SCHEMA)
    assert not any(tmp_path.iterdir())


def test_provider_error_becomes_llm_unavailable(tmp_path):
    t = httpx.MockTransport(lambda r: httpx.Response(500))
    with pytest.raises(LLMUnavailable):
        LLMClient("https://x/v1", "k", "m", "off", tmp_path, transport=t).complete(MSGS, SCHEMA)


def test_mock_llm_records_calls():
    llm = MockLLM({"capabilities": []})
    llm.complete(MSGS, SCHEMA)
    assert len(llm.calls) == 1


def test_null_content_from_provider_becomes_llm_unavailable(tmp_path):
    t = httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": None}}]}))
    with pytest.raises(LLMUnavailable):
        LLMClient("https://x/v1", "k", "m", "off", tmp_path, transport=t).complete(MSGS, SCHEMA)


def test_corrupt_cassette_is_a_miss_not_a_crash(tmp_path):
    (tmp_path / f"{cache_key('m', MSGS, SCHEMA)}.json").write_text('{"respo')     # half-written file
    with pytest.raises(LLMUnavailable):                                          # no key: a clean miss
        LLMClient(cache_dir=tmp_path, model="m").complete(MSGS, SCHEMA)
    seen = []
    live = LLMClient("https://x/v1", "k", "m", "readwrite", tmp_path, transport=_transport(seen))
    assert live.complete(MSGS, SCHEMA) == {"capabilities": ["kg.dependencies"]} and len(seen) == 1
    assert not list(tmp_path.glob("*.tmp"))                                      # atomic write left no temp file
