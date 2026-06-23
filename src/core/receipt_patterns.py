import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from config.settings import settings
from src.core.debug import debug_event


@dataclass(frozen=True)
class ReceiptPatternMatch:
    pattern_id: str
    score: float
    payload: dict[str, Any]


def normalize_receipt_structure_text(text: str) -> str:
    """Keep layout/marker signals while reducing volatile receipt values."""
    lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip().lower()
        if not line:
            continue
        line = re.sub(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b", "<date>", line)
        line = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", "<time>", line)
        line = re.sub(r"\b\d+[,.]\d{2}\b", "<money>", line)
        line = re.sub(r"\b\d{6,}\b", "<number>", line)
        line = re.sub(r"\b\d+\b", "<num>", line)
        line = re.sub(r"\s+", " ", line)
        lines.append(line)
    return "\n".join(lines[:120])


def extract_merchant_inn(text: str) -> str | None:
    match = re.search(r"(?:инн|inn)\D{0,8}(\d{10,12})", text, flags=re.IGNORECASE)
    return match.group(1) if match else None


class OllamaEmbeddingClient:
    def __init__(self, base_url: str | None = None, model: str | None = None, timeout: float = 20.0):
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = model or settings.ollama_embedding_model
        self.timeout = timeout

    async def embed(self, text: str) -> list[float]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/api/embeddings",
                json={"model": self.model, "prompt": text},
            )
            if response.status_code == 404:
                response = await client.post(
                    f"{self.base_url}/api/embed",
                    json={"model": self.model, "input": text},
                )
            response.raise_for_status()
            payload = response.json()

        embedding = payload.get("embedding")
        if embedding is None:
            embeddings = payload.get("embeddings")
            if isinstance(embeddings, list) and embeddings:
                embedding = embeddings[0]
        if not isinstance(embedding, list) or not embedding:
            raise ValueError("Ollama embedding response does not contain a vector.")
        return [float(value) for value in embedding]


class ReceiptPatternStore:
    def __init__(
        self,
        qdrant_url: str | None = None,
        collection: str | None = None,
        embeddings: OllamaEmbeddingClient | None = None,
        timeout: float = 20.0,
    ):
        self.qdrant_url = (qdrant_url or settings.qdrant_url).rstrip("/")
        self.collection = collection or settings.qdrant_receipt_patterns_collection
        self.embeddings = embeddings or OllamaEmbeddingClient()
        self.timeout = timeout

    async def find(self, receipt_text: str, limit: int = 1) -> ReceiptPatternMatch | None:
        vector_text = normalize_receipt_structure_text(receipt_text)
        if not vector_text:
            return None

        try:
            vector = await self.embeddings.embed(vector_text)
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.qdrant_url}/collections/{self.collection}/points/search",
                    json={"vector": vector, "limit": limit, "with_payload": True},
                )
                if response.status_code == 404:
                    debug_event("qdrant_collection_missing", collection=self.collection)
                    return None
                response.raise_for_status()
                result = response.json().get("result") or []
        except Exception as exc:
            debug_event("receipt_pattern_find_error", error=f"{type(exc).__name__}: {exc}")
            return None

        if not result:
            return None

        item = result[0]
        payload = item.get("payload") or {}
        return ReceiptPatternMatch(
            pattern_id=str(item.get("id") or payload.get("pattern_id") or ""),
            score=float(item.get("score") or 0.0),
            payload=payload,
        )

    async def save(self, receipt_text: str, payload: dict[str, Any]) -> str | None:
        vector_text = normalize_receipt_structure_text(receipt_text)
        if not vector_text:
            return None

        pattern_id = str(payload.get("pattern_id") or uuid.uuid4())
        stored_payload = {
            **payload,
            "pattern_id": pattern_id,
            "pattern_version": int(payload.get("pattern_version") or 1),
            "schema_version": payload.get("schema_version") or "receipt_pattern.v1",
            "embedding_model": self.embeddings.model,
            "confirmed_by_user": True,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        stored_payload.setdefault("created_at", stored_payload["updated_at"])
        stored_payload.setdefault("merchant_inn", extract_merchant_inn(receipt_text))

        try:
            vector = await self.embeddings.embed(vector_text)
            await self._ensure_collection(len(vector))
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.put(
                    f"{self.qdrant_url}/collections/{self.collection}/points",
                    json={
                        "points": [
                            {
                                "id": pattern_id,
                                "vector": vector,
                                "payload": stored_payload,
                            }
                        ]
                    },
                )
                response.raise_for_status()
        except Exception as exc:
            debug_event("receipt_pattern_save_error", error=f"{type(exc).__name__}: {exc}")
            return None

        return pattern_id

    async def _ensure_collection(self, vector_size: int) -> None:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(f"{self.qdrant_url}/collections/{self.collection}")
            if response.status_code == 200:
                return
            if response.status_code != 404:
                response.raise_for_status()
            response = await client.put(
                f"{self.qdrant_url}/collections/{self.collection}",
                json={"vectors": {"size": vector_size, "distance": "Cosine"}},
            )
            response.raise_for_status()
