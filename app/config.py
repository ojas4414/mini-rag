import os

from dotenv import load_dotenv

from app.errors import AppError

load_dotenv()

EMBED_MODEL = "embed-v4.0"
RERANK_MODEL = "rerank-v5.0-pro"
DIMENSIONS = 1024
INDEX_NAME = os.getenv("PINECONE_INDEX") or "mini-rag"

CHUNK_TOKENS = 1000
OVERLAP_TOKENS = 120
MAX_BYTES = 200_000
MAX_CHUNKS = 96  # Cohere's per-call limit, so one ingest is one embed call
UPSERT_BATCH = 50
VISIBLE_TIMEOUT = 15
VISIBLE_POLL = 0.3

CANDIDATES = 40
MMR_KEEP = 20
MMR_WEIGHT = 0.7
TOP_N = 5
NO_ANSWER_THRESHOLD = 0.3
MAX_QUESTION = 1000
MAX_ANSWER_TOKENS = 1200

# Two Cohere calls and one LLM call per question. Cohere's trial key allows 1,000 calls a month.
DAILY_CAPS = {
    "cohere": int(os.getenv("COHERE_DAILY_CAP") or 60),
    "llm": int(os.getenv("LLM_DAILY_CAP") or 40),
}
VISITOR_PER_MINUTE = 5
VISITOR_PER_DAY = 30

LLM_PROVIDER = (os.getenv("LLM_PROVIDER") or "groq").lower()
LLMS = {
    "groq": {
        "name": "Groq",
        "key": "GROQ_API_KEY",
        "url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
        "price": (0.33, 0.71),
    },
    "gemini": {
        "name": "Gemini",
        "key": "GEMINI_API_KEY",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-4-hydrogen",
        "price": (1.50, 7.50),
    },
}

# USD per 1M tokens, from the providers' pricing pages on 2026-12-12.
# Cohere no longer lists Embed 4, so this uses the Embed 5 Pro price.
EMBED_PRICE = 0.12
RERANK_PRICE = 0.05


def require(name):
    value = os.getenv(name)
    if not value:
        raise AppError(503, f"The server is missing {name}.")
    return value


def llm_settings():
    if LLM_PROVIDER not in LLMS:
        raise AppError(503, f"LLM_PROVIDER must be one of: {', '.join(LLMS)}.")
    return LLMS[LLM_PROVIDER]
