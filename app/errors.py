import logging
from contextlib import contextmanager

log = logging.getLogger("mini_rag")

KEY_NAMES = {
    "Cohere": "COHERE_API_KEY",
    "Pinecone": "PINECONE_API_KEY",
    "Groq": "GROQ_API_KEY",
    "Gemini": "GEMINI_API_KEY",
}
LIMITS = {
    "Cohere": "Cohere's limit was reached. Trial keys allow 1,000 calls a month and 10 reranks a minute.",
    "Pinecone": "Pinecone's limit was reached. Wait a moment and try again.",
    "Groq": "Groq's free limit was reached. It fits about one question a minute.",
    "Gemini": "Gemini's limit was reached. Wait a moment and try again.",
}


class AppError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


@contextmanager
def provider_call(name):
    try:
        yield
    except AppError:
        raise
    except Exception as error:
        status = getattr(error, "status_code", None)
        # Provider messages can echo keys or user text, so only the type and status are logged.
        log.warning("%s call failed: %s, status %s", name, type(error).__name__, status)
        if status == 429:
            headers = getattr(getattr(error, "response", None), "headers", None) or {}
            wait = headers.get("retry-after")
            raise AppError(429, LIMITS[name] + (f" Try again in {wait} seconds." if wait else "")) from error
        if status in (401, 403):
            raise AppError(502, f"{name} rejected the API key. Check {KEY_NAMES[name]}.") from error
        if status == 413:
            raise AppError(413, f"The passages are too long for the current {name} plan.") from error
        if status and status < 500:
            raise AppError(502, f"{name} rejected the request (status {status}).") from error
        raise AppError(502, f"{name} is not responding. Try again shortly.") from error
