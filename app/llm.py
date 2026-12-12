from openai import OpenAI

from app.config import MAX_ANSWER_TOKENS, llm_settings, require
from app.errors import AppError, provider_call
from app.limits import spend


def generate(system, user):
    llm = llm_settings()
    client = OpenAI(base_url=llm["url"], api_key=require(llm["key"]), max_retries=0, timeout=60)
    spend("llm")
    with provider_call(llm["name"]):
        response = client.chat.completions.create(
            model=llm["model"],
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            reasoning_effort="low",
            max_completion_tokens=MAX_ANSWER_TOKENS,
        )
    text = (response.choices[0].message.content or "").strip()
    if not text:
        raise AppError(502, f"{llm['name']} returned an empty answer. Try again.")
    return text, response.usage.prompt_tokens, response.usage.completion_tokens
