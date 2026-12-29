"""Local text embeddings for content matching, using a Hugging Face sentence-transformer.

Runs on the machine, no API, no Foundry deployment. The model downloads once (~90 MB) to the
Hugging Face cache, then works offline. Shared by the indexer and the search so both embed the
same way.

Model: sentence-transformers/all-MiniLM-L6-v2 (384-dim, fast on CPU). Override with
MENTOR_EMBED_MODEL if you want a different sentence-transformers model.
"""
from __future__ import annotations

import os

MODEL_NAME = os.getenv("MENTOR_EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
_model = None


def available() -> bool:
    try:
        import sentence_transformers  # noqa: F401
        return True
    except Exception:
        return False


def _load():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL_NAME)
    return _model


def embed(texts: list[str]) -> list[list[float]]:
    """Normalised embeddings, so a dot product is cosine similarity."""
    model = _load()
    vecs = model.encode(texts, normalize_embeddings=True, convert_to_numpy=True)
    return [v.tolist() for v in vecs]


def embed_one(text: str) -> list[float]:
    return embed([text])[0]
