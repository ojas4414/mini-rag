from functools import lru_cache

from pinecone import Pinecone, ServerlessSpec

from app.config import DIMENSIONS, INDEX_NAME, require
from app.errors import provider_call


@lru_cache
def get_index():
    key = require("PINECONE_API_KEY")
    with provider_call("Pinecone"):
        pc = Pinecone(api_key=key)
        if not pc.has_index(INDEX_NAME):
            pc.create_index(
                name=INDEX_NAME,
                dimension=DIMENSIONS,
                metric="cosine",
                spec=ServerlessSpec(cloud="aws", region="us-east-1"),
            )
        return pc.Index(INDEX_NAME)
