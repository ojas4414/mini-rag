import uuid

import httpx
import pytest

from app import limits, store
from app.errors import AppError


def long_text(word, paragraphs=30):
    return "\n\n".join(f"{word} {i} " + "some filler words here. " * 40 for i in range(paragraphs))


def titles(index):
    return {row.metadata["title"] for row in index.rows.values()}


def test_stores_chunks_with_metadata_in_one_embed_call(ingest, index, co):
    body = ingest(long_text("apple"), "Fruit").json()
    assert body["chunks"] == body["embedded"] == len(index.rows) > 1
    assert len(co.calls) == 1
    assert co.calls[0]["input_type"] == "search_document"
    assert co.calls[0]["output_dimension"] == 1024
    meta = next(iter(index.rows.values())).metadata
    assert set(meta) == {"source", "title", "section", "position", "text", "session_id", "doc_hash"}


def test_same_text_again_is_not_embedded_or_duplicated(ingest, index, co):
    ingest(long_text("apple"), "Fruit")
    before = set(index.rows)
    body = ingest(long_text("apple").replace("\n", "\r\n"), "Fruit").json()
    assert (body["embedded"], body["replaced"], len(co.calls)) == (0, 0, 1)
    assert set(index.rows) == before


def test_edited_text_with_same_title_replaces_old_after_storing_new(ingest, index):
    old = ingest(long_text("apple"), "Fruit").json()
    index.log.clear()
    new = ingest(long_text("banana", 12), " Fruit ").json()
    assert new["replaced"] == old["chunks"] > 2
    assert index.log == ["upsert", "delete"]
    assert len(index.rows) == new["chunks"]
    assert all("apple" not in row.metadata["text"] for row in index.rows.values())


def test_old_chunks_survive_a_failed_upsert(ingest, index, monkeypatch):
    monkeypatch.setattr(store, "UPSERT_BATCH", 2)
    ingest(long_text("apple"), "Fruit")
    before = set(index.rows)
    index.log.clear()
    index.fail_upsert_at = 1
    assert ingest(long_text("banana"), "Fruit").status_code == 502
    assert index.log == ["upsert"]
    assert before <= set(index.rows)


def test_quick_edit_replaces_old_text_when_pinecone_lags(ingest, index):
    index.lag = 5
    ingest("First version.", "Fruit")
    assert ingest("Second version.", "Fruit").json()["replaced"] == 1
    assert [r.metadata["text"] for r in index.rows.values()] == ["Second version."]


def test_old_chunks_survive_if_new_ones_never_become_visible(ingest, index, monkeypatch):
    ingest("First version.", "Fruit")
    index.log.clear()
    index.lag = 10**9
    monkeypatch.setattr(store, "VISIBLE_TIMEOUT", 0.05)
    assert ingest("Second version.", "Fruit").status_code == 503
    assert index.log == ["upsert"]


def test_old_chunks_survive_a_failed_embed(ingest, index, co, monkeypatch):
    ingest(long_text("apple"), "Fruit")
    before = set(index.rows)
    monkeypatch.setattr(co, "embed", lambda **k: 1 / 0)
    assert ingest(long_text("banana"), "Fruit").status_code == 502
    assert set(index.rows) == before


def test_replacement_stays_inside_session_and_title(ingest, index):
    ingest("Other session.", "Fruit", session_id=str(uuid.uuid4()))
    ingest("Other title.", "Veg")
    ingest("First version.", "Fruit")
    assert ingest("Second version.", "Fruit").json()["replaced"] == 1
    assert {r.metadata["text"] for r in index.rows.values()} == {"Other session.", "Other title.", "Second version."}


def test_untitled_pastes_never_replace_each_other(ingest, index):
    first = ingest("One note.").json()
    second = ingest("Another note.").json()
    assert first["title"].startswith("Pasted text ") and first["title"] != second["title"]
    assert len(index.rows) == 2


def test_untitled_repeat_keeps_the_existing_title(ingest, index, co):
    ingest("One note.", "Named")
    assert ingest("One note.").json()["title"] == "Named"
    assert len(co.calls) == 1


def test_same_text_under_a_new_title_is_renamed_without_embedding(ingest, index, co):
    ingest("One note.", "Old name")
    assert ingest("One note.", "New name").json()["embedded"] == 0
    assert titles(index) == {"New name"}


def test_file_uses_its_name_as_title(ingest, index):
    body = ingest(file=("notes.md", "﻿# Hi\n\nText".encode())).json()
    assert body["title"] == "notes.md"
    meta = next(iter(index.rows.values())).metadata
    assert (meta["source"], meta["section"]) == ("notes.md", "Hi")


@pytest.mark.parametrize("kwargs, status", [
    ({"text": "  \n "}, 400),
    ({"text": "a", "file": ("a.txt", b"b")}, 400),
    ({"file": ("a.pdf", b"b")}, 400),
    ({"file": ("a.txt", b"\xff\xfe\x00")}, 400),
    ({"text": "a" * 200_001}, 413),
    ({"text": "a" * 2_000_000}, 413),
    ({"file": ("a.txt", b"a" * 200_001)}, 413),
    ({"text": "क्ष " * 19_000}, 413),
    ({"text": "a", "session_id": "nope"}, 422),
])
def test_bad_input_is_rejected_before_any_provider_call(ingest, index, co, kwargs, status):
    assert ingest(**kwargs).status_code == status
    assert not co.calls and not index.log


def test_cohere_is_retried_once_at_most(monkeypatch):
    monkeypatch.setattr(limits, "save_usage", lambda snapshot: None)
    attempts = []

    def fail(self, request):
        attempts.append(request)
        return httpx.Response(500, json={"message": "down"}, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fail)
    with pytest.raises(AppError):
        store.embed(["a"], "search_document")
    assert len(attempts) == 2
