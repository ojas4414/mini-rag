import re
from bisect import bisect_left
from functools import lru_cache

import tiktoken

from app.config import CHUNK_TOKENS, OVERLAP_TOKENS

PARAGRAPH = re.compile(r"\n\s*\n")
SENTENCE = re.compile(r"\n|(?<=[.!?])(?=\s)")
HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", re.M)


@lru_cache
def encoder():
    return tiktoken.get_encoding("cl100k_base")


def chunk_text(text):
    tokens = encoder().encode_ordinary(text)
    offsets = encoder().decode_with_offsets(tokens)[1] + [len(text)]
    paragraphs, sentences = (
        [bisect_left(offsets, m.end()) for m in pattern.finditer(text)]
        for pattern in (PARAGRAPH, SENTENCE)
    )
    headings = [(m.start(), m[1]) for m in HEADING.finditer(text)]

    chunks = []
    start = fresh = 0
    while fresh < len(tokens):
        limit = start + CHUNK_TOKENS
        if limit >= len(tokens):
            end = len(tokens)
        else:
            end = last_break(paragraphs, fresh, limit) or last_break(sentences, fresh, limit) or limit
        body = text[offsets[fresh]:]
        fresh_at = len(text) - len(body.lstrip())
        chunks.append({
            "position": len(chunks),
            "section": next((name for at, name in reversed(headings) if at <= fresh_at), ""),
            "text": text[offsets[start]:offsets[end]].strip(),
        })
        fresh = end
        start = max(0, end - OVERLAP_TOKENS)
    return chunks


def last_break(breaks, after, limit):
    return max((b for b in breaks if after < b <= limit), default=None)
