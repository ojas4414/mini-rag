import os

os.environ["COHERE_API_KEY"] = "test"
os.environ["PINECONE_API_KEY"] = "test"
os.environ["GROQ_API_KEY"] = "test"
os.environ["LLM_PROVIDER"] = "groq"

import socket
import uuid
import zlib
from types import SimpleNamespace as NS

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import limits, main, rag, store


class FakeIndex:
    def __init__(self):
        self.rows = {}
        self.usage = {}
        self.log = []
        self.fail_upsert_at = None
        self.lag = 0
        self.hidden = {}

    def fetch(self, ids, namespace=None):
        rows = self.usage if namespace else self.rows
        return NS(vectors={i: rows[i] for i in ids if i in rows})

    def fetch_by_metadata(self, filter, limit, pagination_token):
        def matches(meta):
            return all(
                meta[k] == rule["$eq"] if "$eq" in rule else meta[k] != rule["$ne"]
                for k, rule in filter.items()
            )

        found = [i for i, row in self.rows.items() if matches(row.metadata) and not self.hidden.get(i)]
        self.hidden = {i: n - 1 for i, n in self.hidden.items() if n > 1}
        at = int(pagination_token or 0)
        more = str(at + 2) if at + 2 < len(found) else None
        return NS(vectors={i: self.rows[i] for i in found[at:at + 2]}, pagination=NS(next=more))

    def upsert(self, vectors, namespace=None):
        if namespace:
            self.usage.update({v["id"]: NS(metadata=v["metadata"]) for v in vectors})
            return
        if self.fail_upsert_at == sum(op == "upsert" for op in self.log):
            raise RuntimeError("upsert failed")
        self.log.append("upsert")
        for v in vectors:
            self.hidden[v["id"]] = self.lag
            self.rows[v["id"]] = NS(values=v["values"], metadata=v["metadata"])

    def query(self, vector, top_k, filter, include_values, include_metadata):
        session = filter["session_id"]["$eq"]
        mine = [r for r in self.rows.values() if r.metadata["session_id"] == session]
        mine.sort(key=lambda r: -float(np.dot(r.values, vector)))
        return NS(matches=[NS(values=r.values, metadata={**r.metadata, "position": float(r.metadata["position"])}) for r in mine[:top_k]])

    def describe_index_stats(self):
        return NS(total_vector_count=len(self.rows))

    def delete(self, ids):
        self.log.append("delete")
        for i in ids:
            del self.rows[i]


class FakeCohere:
    def __init__(self):
        self.calls = []

    def embed(self, **kwargs):
        self.calls.append(kwargs)
        return NS(embeddings=NS(float_=[vector(t) for t in kwargs["texts"]]), meta=usage(7))

    def rerank(self, **kwargs):
        self.calls.append(kwargs)
        words = set(kwargs["query"].lower().split())
        scores = [len(words & set(d.lower().split())) / len(words) for d in kwargs["documents"]]
        best = sorted(range(len(scores)), key=lambda i: -scores[i])[:kwargs["top_n"]]
        return NS(results=[NS(index=i, relevance_score=scores[i]) for i in best], meta=usage(50))


def usage(tokens):
    return NS(billed_units=NS(input_tokens=tokens), tokens=None)


def vector(text):
    rng = np.random.default_rng(zlib.crc32(text.encode()))
    return rng.normal(size=1024).tolist()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(host, *args, **kwargs):
        raise AssertionError(f"a test tried to reach {host}")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch):
    monkeypatch.setattr(limits, "usage", {"day": limits.today(), "counts": {}})
    monkeypatch.setattr(limits, "visitors", {"day": None, "requests": {}})
    monkeypatch.setattr(limits, "writer", NS(submit=lambda save, snapshot: save(snapshot)))
    monkeypatch.setattr(limits, "VISITOR_PER_MINUTE", 1000)
    monkeypatch.setattr(limits, "VISITOR_PER_DAY", 1000)


@pytest.fixture
def index(monkeypatch):
    fake = FakeIndex()
    monkeypatch.setattr(store, "get_index", lambda: fake)
    monkeypatch.setattr(limits, "get_index", lambda: fake)
    monkeypatch.setattr(limits, "usage", {"day": None, "counts": {}})
    monkeypatch.setattr(store, "VISIBLE_POLL", 0)
    return fake


@pytest.fixture
def co(monkeypatch):
    fake = FakeCohere()
    monkeypatch.setattr(store, "cohere_client", lambda: fake)
    return fake


@pytest.fixture
def ingest(index, co):
    client = TestClient(main.app, raise_server_exceptions=False)
    session = str(uuid.uuid4())

    def post(text="", title="", session_id=session, file=None):
        data = {"session_id": session_id, "title": title, "text": text}
        return client.post("/ingest", data=data, files={"file": file} if file else None)

    post.session = session
    return post


@pytest.fixture
def llm(monkeypatch):
    fake = NS(reply="Yes [1].", prompts=[])

    def generate(system, user):
        fake.prompts.append(user)
        return fake.reply, 100, 20

    monkeypatch.setattr(rag, "generate", generate)
    return fake


@pytest.fixture
def ask(ingest, llm):
    client = TestClient(main.app, raise_server_exceptions=False)
    session = ingest.session

    def post(question, session_id=session):
        return client.post("/query", json={"session_id": session_id, "question": question})

    return post
