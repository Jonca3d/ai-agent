import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from config.settings import settings
from src.core.debug import debug_event
from src.core.receipt_patterns import OllamaEmbeddingClient


@dataclass(frozen=True)
class ProductNameAliasMatch:
    alias_id: str
    score: float
    payload: dict[str, Any]
    match_type: str


def normalize_alias_key(raw_name: str) -> str:
    text = str(raw_name or "").strip().lower().replace("ё", "е")
    text = re.sub(r"[.\-/\\]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


class ProductNameAliasStore:
    def __init__(
        self,
        qdrant_url: str | None = None,
        collection: str | None = None,
        embeddings: OllamaEmbeddingClient | None = None,
        timeout: float = 20.0,
    ):
        self.qdrant_url = (qdrant_url or settings.qdrant_url).rstrip("/")
        self.collection = collection or settings.qdrant_product_name_aliases_collection
        self.embeddings = embeddings or OllamaEmbeddingClient()
        self.timeout = timeout

    async def find(self, raw_name: str) -> ProductNameAliasMatch | None:
        exact = await self.find_exact(raw_name)
        if exact is not None:
            return exact
        return await self.find_vector(raw_name)

    async def find_exact(self, raw_name: str) -> ProductNameAliasMatch | None:
        alias_key = normalize_alias_key(raw_name)
        if not alias_key:
            return None

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.qdrant_url}/collections/{self.collection}/points/scroll",
                    json={
                        "filter": {"must": [{"key": "alias_key", "match": {"value": alias_key}}]},
                        "limit": 1,
                        "with_payload": True,
                    },
                )
                if response.status_code == 404:
                    debug_event("qdrant_collection_missing", collection=self.collection)
                    return None
                response.raise_for_status()
                points = response.json().get("result", {}).get("points") or []
        except Exception as exc:
            debug_event("product_name_alias_find_exact_error", error=f"{type(exc).__name__}: {exc}")
            return None

        if not points:
            return None

        point = points[0]
        payload = point.get("payload") or {}
        return ProductNameAliasMatch(
            alias_id=str(point.get("id") or payload.get("alias_id") or ""),
            score=1.0,
            payload=payload,
            match_type="exact",
        )

    async def find_vector(self, raw_name: str) -> ProductNameAliasMatch | None:
        alias_key = normalize_alias_key(raw_name)
        if not alias_key:
            return None

        try:
            vector = await self.embeddings.embed(alias_key)
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.qdrant_url}/collections/{self.collection}/points/search",
                    json={"vector": vector, "limit": 1, "with_payload": True},
                )
                if response.status_code == 404:
                    debug_event("qdrant_collection_missing", collection=self.collection)
                    return None
                response.raise_for_status()
                result = response.json().get("result") or []
        except Exception as exc:
            debug_event("product_name_alias_find_vector_error", error=f"{type(exc).__name__}: {exc}")
            return None

        if not result:
            return None

        item = result[0]
        score = float(item.get("score") or 0.0)
        if score < settings.product_name_alias_match_threshold:
            return None

        payload = item.get("payload") or {}
        return ProductNameAliasMatch(
            alias_id=str(item.get("id") or payload.get("alias_id") or ""),
            score=score,
            payload=payload,
            match_type="vector",
        )

    async def save(
        self,
        raw_name: str,
        normalized_name: str,
        *,
        issue_types: list[str] | None = None,
        confirmed_by_user: bool = True,
    ) -> str | None:
        alias_key = normalize_alias_key(raw_name)
        normalized_name = str(normalized_name or "").strip()
        if not alias_key or not normalized_name:
            return None

        existing = await self.find_exact(raw_name)
        alias_id = str(existing.alias_id) if existing else str(uuid.uuid4())
        previous_count = int((existing.payload if existing else {}).get("success_count") or 0)

        stored_payload = {
            "alias_id": alias_id,
            "alias_key": alias_key,
            "raw_name": raw_name.strip(),
            "normalized_name": normalized_name,
            "issue_types": list(issue_types or []),
            "confirmed_by_user": confirmed_by_user,
            "success_count": previous_count + 1,
            "schema_version": "product_name_alias.v1",
            "embedding_model": self.embeddings.model,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        if existing is None:
            stored_payload["created_at"] = stored_payload["updated_at"]
        else:
            stored_payload["created_at"] = existing.payload.get("created_at") or stored_payload["updated_at"]

        try:
            vector = await self.embeddings.embed(alias_key)
            await self._ensure_collection(len(vector))
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.put(
                    f"{self.qdrant_url}/collections/{self.collection}/points",
                    json={
                        "points": [
                            {
                                "id": alias_id,
                                "vector": vector,
                                "payload": stored_payload,
                            }
                        ]
                    },
                )
                response.raise_for_status()
        except Exception as exc:
            debug_event("product_name_alias_save_error", error=f"{type(exc).__name__}: {exc}")
            return None

        return alias_id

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
