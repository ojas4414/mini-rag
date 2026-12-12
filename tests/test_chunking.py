from app.chunking import chunk_text, encoder


def count(text):
    return len(encoder().encode_ordinary(text))


def paragraph(label, sentences):
    return " ".join(f"Sentence {label}{i} talks about refunds and shipping." for i in range(sentences))


def overlap(a, b):
    return max(n for n in range(1, min(len(a), len(b)) + 1) if a.endswith(b[:n]))


def test_short_text_is_one_chunk():
    assert chunk_text("Hello there.") == [{"position": 0, "section": "", "text": "Hello there."}]


def test_paragraphs_stay_whole_and_chunks_overlap():
    paragraphs = [paragraph(c, 30) for c in "abcdefghij"]
    chunks = chunk_text("\n\n".join(paragraphs))
    assert len(chunks) > 2
    for c in chunks:
        assert count(c["text"]) <= 1000
        assert any(c["text"].endswith(p) for p in paragraphs)
    for a, b in zip(chunks, chunks[1:]):
        shared = b["text"][:overlap(a["text"], b["text"])]
        assert 115 <= count(shared) <= 122


def test_oversized_paragraph_splits_at_sentences_and_loses_nothing():
    text = paragraph("x", 600)
    chunks = chunk_text(text)
    assert all(c["text"].endswith(".") for c in chunks)
    rebuilt = chunks[0]["text"]
    for c in chunks[1:]:
        rebuilt += c["text"][overlap(rebuilt, c["text"]):]
    assert rebuilt == text


def test_text_with_no_breaks_still_splits():
    chunks = chunk_text("नमस्ते🙂" * 1500)
    assert len(chunks) > 1
    assert all("�" not in c["text"] for c in chunks)


def test_section_is_the_heading_over_the_new_text():
    text = f"# Refunds\n\n{paragraph('r', 85)}\n\n## Shipping ##\n\n{paragraph('s', 85)}"
    chunks = chunk_text(text)
    assert chunks[0]["section"] == "Refunds"
    assert chunks[-1]["section"] == "Shipping"


def test_special_token_text_is_plain_text():
    assert chunk_text("a <|endoftext|> b")[0]["text"] == "a <|endoftext|> b"
