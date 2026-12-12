import argparse
import hashlib
import json
import re
import time
import unicodedata
import uuid
from pathlib import Path

from app import config
from app.chunking import chunk_text
from app.rag import search, write_answer
from app.store import embed, store_document

FOLDER = Path(__file__).parent / "eval"
SESSION = str(uuid.uuid5(uuid.NAMESPACE_OID, "mini-rag-eval"))
LLM_GAP = 65  # one prompt uses most of Groq's free 8,000 tokens a minute


def load():
    text = (FOLDER / "sample.md").read_text(encoding="utf-8").strip()
    gold = json.loads((FOLDER / "gold.json").read_text(encoding="utf-8"))
    return text, gold


def has_evidence(chunks, evidence):
    return any(evidence in c["text"] for c in chunks)


def run_search(text, gold):
    # Reuses the last run if nothing has changed, so tuning the threshold makes no Cohere calls.
    settings = [
        config.EMBED_MODEL, config.RERANK_MODEL, config.CHUNK_TOKENS, config.OVERLAP_TOKENS,
        config.CANDIDATES, config.MMR_KEEP, config.MMR_WEIGHT, config.TOP_N,
    ]
    key = hashlib.sha256(json.dumps([text, [g["question"] for g in gold], settings]).encode()).hexdigest()
    path = FOLDER / "cache.json"
    if path.exists():
        cache = json.loads(path.read_text(encoding="utf-8"))
        if cache["key"] == key:
            return cache["results"]

    store_document(SESSION, "sample.md", "NIST SP 800-63B-4", text, chunk_text(text))
    vectors, _ = embed([g["question"] for g in gold], "search_query")
    results = []
    for g, vector in zip(gold, vectors):
        retrieved, ranked, _ = search(SESSION, g["question"], vector, {})
        results.append({"retrieved": retrieved, "ranked": ranked})
    path.write_text(json.dumps({"key": key, "results": results}), encoding="utf-8")
    return results


def plain(text):
    # LLMs write "15 minutes" and "10 000" with special spaces. This makes them match "15 minutes" and "10000".
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"(?<=\d)[ ,](?=\d{3}\b)", "", text)


def is_success(gold, result):
    if gold["evidence"] is None:
        return not result["answered"]
    answer = plain(result["answer"])
    return (
        result["answered"]
        and all(re.search(rf"\b{re.escape(fact)}\b", answer) for fact in gold["expect"])
        and has_evidence(result["sources"], gold["evidence"])
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--yes", action="store_true", help="make the API calls")
    parser.add_argument("--search-only", action="store_true", help="skip the LLM")
    args = parser.parse_args()

    text, gold = load()
    if not args.yes:
        print(f"This makes up to {2 + len(gold)} Cohere calls (0 if cached) and {len(gold)} LLM calls.")
        print("Run it again with --yes to continue.")
        return

    results = run_search(text, gold)
    answerable = [(g, r) for g, r in zip(gold, results) if g["evidence"]]
    for name, key in (("before rerank", "retrieved"), ("after rerank", "ranked")):
        hits = sum(has_evidence(r[key][:5], g["evidence"]) for g, r in answerable)
        print(f"hit@5 {name}: {hits}/{len(answerable)}")
    for g, r in zip(gold, results):
        print(f"top score {r['ranked'][0]['score']:.3f}  {'answerable  ' if g['evidence'] else 'unanswerable'}  {g['question']}")
    if args.search_only:
        return

    answers, calls = [], 0
    for g, r in zip(gold, results):
        if calls and r["ranked"][0]["score"] >= config.NO_ANSWER_THRESHOLD:
            time.sleep(LLM_GAP)
        result, tokens_in, _ = write_answer(g["question"], r["ranked"])
        calls += tokens_in > 0
        success = is_success(g, result)
        answers.append({"question": g["question"], "answer": result["answer"], "success": success})
        print(f"{'PASS' if success else 'FAIL'}  {g['question']}\n      {result['answer']}")
    print(f"answer success: {sum(a['success'] for a in answers)}/{len(answers)} (threshold {config.NO_ANSWER_THRESHOLD}, {calls} LLM calls)")
    (FOLDER / "results.json").write_text(json.dumps(answers, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
