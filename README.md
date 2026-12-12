# Mini RAG

Paste or upload text, ask questions about it, and get answers with inline citations to the passages they came from.

- **Live URL:** https://mini-rag-18gr.onrender.com
- **Resume:** [Google Drive](https://drive.google.com/file/d/1iDGcSnhnHOHMLT3BYBLeRA6iYs27Ku2L/view?usp=sharing)

## Architecture

```mermaid
flowchart LR
  subgraph Ingest
    A[Text or .txt/.md file] --> B[Chunk: 1000 tokens, 120 overlap]
    B --> C[Cohere embed-v4.0]
    C --> D[(Pinecone)]
  end
  subgraph Query
    Q[Question] --> E[Cohere embed-v4.0]
    E --> F[Top 40, filtered by session]
    D --> F
    F --> G[MMR keeps 20]
    G --> H[Cohere rerank keeps 5]
    H --> I{Best score at or above threshold?}
    I -- no --> J[Say the text has no answer]
    I -- yes --> K[LLM on Groq or Gemini]
    K --> L[Answer, cited sources, timings, cost]
  end
```

## Settings

| Part | Setting |
|---|---|
| Chunking | Up to 1000 tokens including a 120-token overlap, counted with tiktoken `cl100k_base`. Splits at paragraphs, then sentences, then anywhere. |
| Embeddings | Cohere `embed-v4.0`, 1024 dimensions, `search_document` for chunks and `search_query` for questions |
| Index | Pinecone serverless, `mini-rag`, AWS us-east-1, cosine, 1024 dimensions, created on first use |
| Metadata | `source`, `title`, `section`, `position`, `text`, `session_id`, `doc_hash` |
| Upsert | ID is `uuid5(session_id + document hash + position)`, so the same text overwrites itself and is not embedded again |
| Retriever | 40 nearest chunks in the session, then MMR (weight 0.7) keeps 20 |
| Reranker | Cohere `rerank-v5.0-pro`, top 5 |
| No answer | The LLM is skipped if the best rerank score is under 0.3 |
| LLM | Groq `openai/gpt-oss-120b`, or Gemini `gemini-4-hydrogen`, chosen with `LLM_PROVIDER` |
| Visitor limit | 5 requests a minute and 30 a day for each IP address |
| Daily caps | 60 Cohere calls and 40 LLM calls for the whole demo, set with `COHERE_DAILY_CAP` and `LLM_DAILY_CAP` |
| Size limits | 200 KB and 96 chunks per document, 1,000 characters per question |

Uploading edited text under the same title replaces the old version. The old chunks are deleted only after the new ones are searchable. Untitled pastes get a name based on their content and never replace anything.

## Quick start

Needs Python 3.14 and keys for Cohere, Pinecone and Groq (or Gemini).

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env             # then add your keys
uvicorn app.main:app
```

Open http://localhost:8000. Run the tests with `pytest`. They use mocks and cannot reach the network.

| Endpoint | Purpose |
|---|---|
| `POST /ingest` | Form fields `session_id`, `title`, and `text` or `file` |
| `POST /query` | JSON with `session_id` and `question` |
| `GET /health` | Checks the keys are set and makes a real Pinecone call |

## Evaluation

`eval.py` uses sections 2 to 5 of NIST SP 800-63B-4 (30 chunks) and five questions, one of them unanswerable. An answer passes only if it states the expected fact and cites a passage that contains it.

Results from the run on 12 December 2026:

| Measure | Result |
|---|---|
| Retrieval hit@5, before rerank | 4/4 |
| Retrieval hit@5, after rerank | 4/4 |
| Answer success | 5/5 |

- **Threshold tuned on the same questions:** the 0.3 no-answer threshold was chosen using these same 5 questions, so the answer score is likely to be optimistic. The lowest top score for an answerable question was 0.634, and the unanswerable one scored 0.058.
- **Reranking showed no gain here:** vector search already ranked the right passage first for all four answerable questions.
- **One scoring fix:** the first automatic score was 2/5. The model writes "15 minutes" and "10 000" with special space characters that the text match missed. The same saved answers were scored again after fixing the match. They are in [eval/results.json](eval/results.json).

```bash
python eval.py          # shows how many API calls it will make
python eval.py --yes    # runs it
```

## Remarks

**Provider limits**
- **Cohere trial key:** 1,000 calls a month. Adding text uses one call and each question uses two. At the default cap, 1,000 calls last at least 16 days.
- **Groq free tier:** 8,000 tokens a minute for this model. Five full chunks use most of that, so expect about one question a minute on long documents. The app shows a clear message at the limit and does not retry.
- **Pinecone Starter:** a free index may be paused or archived after about a week without use. `/health` makes a real Pinecone call, so a regular ping also keeps the index active.
- **Render free tier:** the service sleeps after 15 idle minutes, and the next visit takes about a minute to load.

**Trade-offs**
- **Sessions are not logins.** Each browser gets a random ID, and every query filters on it. Anyone who has the ID can read that session's text.
- **Adding text takes a second or two longer** because it waits until Pinecone can search the new chunks.
- **The daily count is stored in Pinecone** so it survives restarts. It assumes one running server, and a Cohere call that is retried counts once. Visitor limits are kept in memory and reset on restart.
- **The section label can be imprecise.** A chunk that spans several headings is labelled with the first one that applies to its new text.
- **Cost is an estimate** at paid list prices from 12 December 2026. Cohere no longer lists a price for Embed 4, so the estimate uses the Embed 5 Pro price.
- **The evaluation is small.** Five questions show that the pipeline works, not how accurate it is in general.

**Next steps**
- Send only the relevant passages of each chunk to the LLM, using Rerank 5's Context Focus, to fit more questions into Groq's limit.
- Delete old sessions on a schedule.
- Compare Embed 5 with Embed 4 on a larger question set.

## Credits

No template was used. The sample text is from [NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b.html), a US government publication, converted to Markdown.
