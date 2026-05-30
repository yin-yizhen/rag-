from __future__ import annotations

from typing import Any, Iterable
from uuid import NAMESPACE_URL, uuid5

try:
    from qdrant_client import QdrantClient
    from qdrant_client.http import models as qdrant_models
except ImportError:  # pragma: no cover - exercised only when dependency is absent.
    QdrantClient = None
    qdrant_models = None

from app.models import KnowledgeObject


PAYLOAD_FIELDS = (
    "project_id",
    "file_id",
    "object_id",
    "target_object_id",
    "parent_id",
    "object_type",
    "page_start",
    "page_end",
    "heading_path",
    "vector_type",
)


class QdrantVectorStore:
    def __init__(
        self,
        *,
        client: Any | None = None,
        url: str | None = None,
        collection_name: str,
        cleanup_collection_names: Iterable[str] | None = None,
    ) -> None:
        if client is None:
            if QdrantClient is None:
                raise RuntimeError("qdrant-client is required when no client is supplied")
            if url is None:
                raise ValueError("url is required when no Qdrant client is supplied")
            client = QdrantClient(url=url, trust_env=False)

        self.client = client
        self.collection_name = collection_name
        cleanup_names = cleanup_collection_names or ()
        self.cleanup_collection_names = tuple(
            name for name in cleanup_names if name and name != collection_name
        )

    def ensure_collection(self, dimension: int) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be positive")

        if self._collection_exists():
            self._validate_existing_collection(dimension)
            return

        vectors_config = self._vectors_config(dimension)
        self.client.create_collection(
            collection_name=self.collection_name,
            vectors_config=vectors_config,
        )

    def _vectors_config(self, dimension: int) -> Any:
        if qdrant_models is None:
            return {"size": dimension, "distance": "Cosine"}
        return qdrant_models.VectorParams(
            size=dimension, distance=qdrant_models.Distance.COSINE
        )

    def _validate_existing_collection(self, dimension: int) -> None:
        collection = self.client.get_collection(self.collection_name)
        vectors_config = self._existing_vectors_config(collection)
        existing_size, existing_distance = self._vector_size_and_distance(vectors_config)

        if existing_size != dimension:
            raise ValueError(
                f"Qdrant collection {self.collection_name!r} dimension mismatch: "
                f"expected {dimension}, found {existing_size}"
            )
        if self._normalize_distance(existing_distance) != "cosine":
            raise ValueError(
                f"Qdrant collection {self.collection_name!r} distance mismatch: "
                f"expected Cosine, found {existing_distance}"
            )

    def _existing_vectors_config(self, collection: Any) -> Any:
        config = getattr(collection, "config", None)
        params = getattr(config, "params", None)
        vectors = getattr(params, "vectors", None)
        if vectors is None and isinstance(collection, dict):
            vectors = (
                collection.get("config", {})
                .get("params", {})
                .get("vectors")
            )
        return vectors

    def _vector_size_and_distance(self, vectors_config: Any) -> tuple[int, Any]:
        if isinstance(vectors_config, dict):
            if "size" in vectors_config and "distance" in vectors_config:
                return vectors_config["size"], vectors_config["distance"]
            if len(vectors_config) == 1:
                return self._vector_size_and_distance(next(iter(vectors_config.values())))

        size = getattr(vectors_config, "size", None)
        distance = getattr(vectors_config, "distance", None)
        if size is None or distance is None:
            raise ValueError(
                f"Qdrant collection {self.collection_name!r} has unsupported vector config"
            )
        return size, distance

    def _normalize_distance(self, distance: Any) -> str:
        value = getattr(distance, "value", distance)
        return str(value).lower()

    def upsert_objects(
        self,
        objects: list[KnowledgeObject] | list[dict[str, Any]],
        vectors: list[list[float]],
    ) -> None:
        if len(objects) != len(vectors):
            raise ValueError("objects and vectors must have the same length")

        points = [
            {
                "id": self._point_id(obj),
                "vector": vector,
                "payload": self._payload(obj),
            }
            for obj, vector in zip(objects, vectors)
        ]
        self.client.upsert(collection_name=self.collection_name, points=points)

    def search(
        self, project_id: str | int, query_vector: list[float], top_k: int
    ) -> Iterable[Any]:
        query_filter = self._project_filter(project_id)
        if hasattr(self.client, "search"):
            return self.client.search(
                collection_name=self.collection_name,
                query_vector=query_vector,
                query_filter=query_filter,
                limit=top_k,
            )

        result = self.client.query_points(
            collection_name=self.collection_name,
            query=query_vector,
            query_filter=query_filter,
            limit=top_k,
        )
        return getattr(result, "points", result)

    def delete_project(self, project_id: str | int) -> None:
        for collection_name in self._delete_collection_names():
            if collection_name != self.collection_name and not self._collection_exists(
                collection_name
            ):
                continue
            self.client.delete(
                collection_name=collection_name,
                points_selector=self._delete_project_selector(project_id),
            )

    def _delete_collection_names(self) -> tuple[str, ...]:
        return (self.collection_name, *self.cleanup_collection_names)

    def _collection_exists(self, collection_name: str | None = None) -> bool:
        name = collection_name or self.collection_name
        if hasattr(self.client, "collection_exists"):
            return bool(self.client.collection_exists(name))
        try:
            self.client.get_collection(name)
        except Exception:
            return False
        return True

    def _delete_project_selector(self, project_id: str | int) -> Any:
        if qdrant_models is None:
            return {"filter": self._project_filter(project_id)}
        return qdrant_models.FilterSelector(
            filter=qdrant_models.Filter(
                must=[
                    qdrant_models.FieldCondition(
                        key="project_id",
                        match=qdrant_models.MatchValue(value=str(project_id)),
                    )
                ]
            )
        )

    def _payload(self, obj: KnowledgeObject | dict[str, Any]) -> dict[str, Any]:
        payload = {}
        for field in PAYLOAD_FIELDS:
            value = self._vector_type(obj) if field == "vector_type" else self._field_value(obj, field)
            if field in {
                "project_id",
                "file_id",
                "object_id",
                "target_object_id",
                "parent_id",
                "vector_type",
            }:
                value = self._optional_string(value)
            payload[field] = value
        return payload

    def _point_id(self, obj: KnowledgeObject | dict[str, Any]) -> str:
        object_id = self._optional_string(self._field_value(obj, "object_id"))
        if object_id is None:
            raise ValueError("object_id is required to build Qdrant point id")
        vector_type = self._optional_string(self._vector_type(obj)) or ""
        name = f"{self.collection_name}:{object_id}:{vector_type}"
        return str(uuid5(NAMESPACE_URL, name))

    def _field_value(self, obj: KnowledgeObject | dict[str, Any], field: str) -> Any:
        if isinstance(obj, dict):
            if field == "object_id":
                return obj.get("object_id", obj.get("id"))
            return obj.get(field)

        if field == "object_id":
            return getattr(obj, "id")
        return getattr(obj, field, None)

    def _vector_type(self, obj: KnowledgeObject | dict[str, Any]) -> Any:
        metadata: dict[str, Any] | None
        if isinstance(obj, dict):
            metadata = obj.get("metadata") or obj.get("object_metadata")
            object_type = obj.get("object_type")
        else:
            metadata = getattr(obj, "object_metadata", None)
            object_type = getattr(obj, "object_type", None)

        if isinstance(metadata, dict):
            return metadata.get("vector_kind") or object_type
        return object_type

    def _optional_string(self, value: Any) -> str | None:
        if value is None:
            return None
        return str(value)

    def _project_filter(self, project_id: str | int) -> dict[str, Any]:
        return {"must": [{"key": "project_id", "match": {"value": str(project_id)}}]}


__all__ = ["QdrantVectorStore"]
