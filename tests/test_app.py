import json
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import eval as evaluation
from app import config, llm, main, store
from app.chunking import chunk_text

client = TestClient(main.app, raise_server_exceptions=False)


def test_page_and_favicon_load():
    page = client.get("/")
    assert page.status_code == 200
    assert "innerHTML" not in page.text
    assert client.get("/favicon.svg").status_code == 200


def test_health_calls_pinecone(index):
    assert client.get("/health").json() == {"status": "ok", "vectors": 0, "model": "openai/gpt-oss-120b"}


def test_health_fails_when_pinecone_is_down(index, monkeypatch):
    monkeypatch.setattr(index, "describe_index_stats", lambda: 1 / 0)
    response = client.get("/health")
    assert response.status_code == 502
    assert "Pinecone" in response.json()["detail"]


@pytest.mark.parametrize("name", ["COHERE_API_KEY", "PINECONE_API_KEY", "GROQ_API_KEY"])
def test_missing_key_is_named(monkeypatch, name):
    store.get_index.cache_clear()
    monkeypatch.delenv(name)
    if name != "PINECONE_API_KEY":
        monkeypatch.setattr(main, "count_vectors", lambda: 0)
    response = client.get("/health")
    assert (response.status_code, response.json()["detail"]) == (503, f"The server is missing {name}.")


def test_provider_is_chosen_by_env_setting(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "gemini")
    assert config.llm_settings()["key"] == "GEMINI_API_KEY"
    monkeypatch.setattr(config, "LLM_PROVIDER", "other")
    with pytest.raises(config.AppError):
        llm.generate("s", "u")


def test_gold_evidence_is_in_the_sample():
    text, gold = evaluation.load()
    chunks = chunk_text(text)
    assert len(gold) == 5 and sum(g["evidence"] is None for g in gold) == 1
    for g in gold:
        if g["evidence"]:
            found = [c for c in chunks if g["evidence"] in c["text"]]
            assert 1 <= len(found) <= 2


def test_eval_makes_no_calls_without_yes(monkeypatch, capsys, co, index):
    monkeypatch.setattr("sys.argv", ["eval.py"])
    evaluation.main()
    assert "up to 7 Cohere calls" in capsys.readouterr().out
    assert co.calls == []


def test_eval_flow_and_cache(monkeypatch, capsys, co, index, tmp_path):
    for name in ("sample.md", "gold.json"):
        (tmp_path / name).write_bytes((evaluation.FOLDER / name).read_bytes())
    monkeypatch.setattr(evaluation, "FOLDER", Path(tmp_path))
    monkeypatch.setattr("sys.argv", ["eval.py", "--yes", "--search-only"])
    evaluation.main()
    assert len(co.calls) == 7
    evaluation.main()
    assert len(co.calls) == 7
    assert "hit@5 after rerank" in capsys.readouterr().out


@pytest.mark.parametrize("answer, source, answered, success", [
    ("At least 15 characters [1].", "to be a minimum of 15 characters in length", True, True),
    ("At least 15 characters [1].", "unrelated", True, False),
    ("At least 15\u202fcharacters [1].", "to be a minimum of 15 characters in length", True, True),
    ("At least 150 characters [1].", "to be a minimum of 15 characters in length", True, False),
    ("At least 8 characters [1].", "to be a minimum of 15 characters in length", True, False),
])
def test_success_needs_the_fact_and_the_right_source(answer, source, answered, success):
    gold = json.loads((evaluation.FOLDER / "gold.json").read_text(encoding="utf-8"))[0]
    assert evaluation.is_success(gold, {"answer": answer, "answered": answered, "sources": [{"text": source}]}) is success


def test_tests_cannot_reach_the_network():
    with pytest.raises(AssertionError, match="api.groq.com"):
        socket.create_connection(("api.groq.com", 443))


@pytest.mark.parametrize("text", ["one in 10\u202f000", "one in 10,000", "one in 10000"])
def test_number_formats_match(text):
    assert evaluation.plain(text) == "one in 10000"
