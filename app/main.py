import logging
from pathlib import Path
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.chunking import chunk_text
from app.config import MAX_BYTES, MAX_CHUNKS, MAX_QUESTION, llm_settings, require
from app.errors import AppError
from app.limits import limit_visitor, visitor_address
from app.rag import ask
from app.store import count_vectors, store_document

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for name in ("httpx", "httpx2"):
    logging.getLogger(name).setLevel(logging.WARNING)
log = logging.getLogger("mini_rag")

FORM_OVERHEAD = 10_000
TOO_LARGE = f"That is too large. The limit is {MAX_BYTES // 1000} KB."

app = FastAPI(title="Mini RAG")


class Question(BaseModel):
    session_id: UUID
    question: str


@app.exception_handler(AppError)
def app_error(request: Request, error: AppError):
    return JSONResponse({"detail": error.message}, error.status)


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, error: RequestValidationError):
    first = error.errors()[0]
    return JSONResponse({"detail": f"{first['loc'][-1]}: {first['msg']}"}, 422)


@app.exception_handler(Exception)
def unexpected(request: Request, error: Exception):
    return JSONResponse({"detail": "Something went wrong on the server."}, 500)


@app.middleware("http")
async def limit_body(request: Request, call_next):
    if request.method == "POST":
        length = request.headers.get("content-length")
        if length is None:
            return JSONResponse({"detail": "Content-Length is required."}, 411)
        if int(length) > MAX_BYTES + FORM_OVERHEAD:
            return JSONResponse({"detail": TOO_LARGE}, 413)
    return await call_next(request)


def visitor_limit(request: Request):
    limit_visitor(visitor_address(request))


@app.get("/health")
def health():
    require("COHERE_API_KEY")
    require(llm_settings()["key"])
    return {"status": "ok", "vectors": count_vectors(), "model": llm_settings()["model"]}


@app.post("/ingest", dependencies=[Depends(visitor_limit)])
def ingest(
    session_id: UUID = Form(),
    title: str = Form("", max_length=200),
    text: str = Form(""),
    file: UploadFile | None = File(None),
):
    title = " ".join(title.split())
    source = "paste"
    if file and file.filename:
        if text.strip():
            raise AppError(400, "Send pasted text or a file, not both.")
        if not file.filename.lower().endswith((".txt", ".md")):
            raise AppError(400, "Only .txt and .md files are supported.")
        try:
            text = file.file.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            raise AppError(400, "The file is not UTF-8 text.")
        source = file.filename[-200:]
        title = title or source

    text = clean(text)
    if not text:
        raise AppError(400, "There is no text to store.")
    if len(text.encode()) > MAX_BYTES:
        raise AppError(413, TOO_LARGE)

    chunks = chunk_text(text)
    if len(chunks) > MAX_CHUNKS:
        raise AppError(413, f"This text makes {len(chunks)} chunks. The limit is {MAX_CHUNKS}.")
    result = store_document(str(session_id), source, clean(title), text, chunks)
    log.info("ingest: %(chunks)s chunks, %(embedded)s embedded, %(replaced)s replaced", result)
    return result


@app.post("/query", dependencies=[Depends(visitor_limit)])
def query(body: Question):
    question = clean(body.question)
    if not question:
        raise AppError(400, "Type a question first.")
    if len(question) > MAX_QUESTION:
        raise AppError(413, f"The question is too long. The limit is {MAX_QUESTION} characters.")
    result = ask(str(body.session_id), question)
    log.info("query: answered=%(answered)s timings=%(timings_ms)s tokens=%(tokens)s", result)
    return result


def clean(text):
    return text.encode("utf-8", "replace").decode().replace("\r\n", "\n").strip()


app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "static", html=True))
