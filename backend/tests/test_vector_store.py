import math
import re

import pytest

from app.services.embeddings import EmbeddingClient, FakeEmbeddingClient
from app.services.vector_store import QdrantVectorStore


class RecordingHttpClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return RecordingResponse(self.payload)


class RecordingResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FailingResponse:
    status_code = 400
    text = '{"error":{"message":"quota exceeded"}}'

    def raise_for_status(self):
        import httpx

        request = httpx.Request("POST", "http://embedding.local/embeddings")
        response = httpx.Response(
            self.status_code,
            request=request,
            text=self.text,
        )
        raise httpx.HTTPStatusError("bad request", request=request, response=response)


class FailingHttpClient:
    async def post(self, url, **kwargs):
        return FailingResponse()


class FlakyTransportHttpClient:
    def __init__(self):
        self.calls = []

    async def post(self, url, **kwargs):
        import httpx

        self.calls.append({"url": url, **kwargs})
        if len(self.calls) == 1:
            raise httpx.ConnectError("")
        return RecordingResponse({"data": [{"embedding": [0.1, 0.2]}]})


class AlwaysFailingTransportHttpClient:
    def __init__(self):
        self.calls = []

    async def post(self, url, **kwargs):
        import httpx

        self.calls.append({"url": url, **kwargs})
        raise httpx.ConnectError("")


class FakeQdrantClient:
    uuid_pattern = re.compile(
        r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )

    def __init__(self, existing_collection=None):
        self.existing_collection = existing_collection
        self.collection_dimension = (
            existing_collection.config.params.vectors["size"]
            if existing_collection is not None
            else None
        )
        self.created_collections = []
        self.recreated_collections = []
        self.upserts = []
        self.searches = []
        self.deletes = []

    def collection_exists(self, collection_name):
        return self.existing_collection is not None

    def get_collection(self, collection_name):
        return self.existing_collection

    def create_collection(self, **kwargs):
        vectors_config = kwargs["vectors_config"]
        assert self._config_size(vectors_config) > 0
        assert str(self._config_distance(vectors_config)).lower() == "cosine"
        self.collection_dimension = self._config_size(vectors_config)
        self.existing_collection = FakeCollection(
            size=self.collection_dimension,
            distance=self._config_distance(vectors_config),
        )
        self.created_collections.append(kwargs)

    def recreate_collection(self, **kwargs):
        self.recreated_collections.append(kwargs)

    def upsert(self, **kwargs):
        for point in kwargs["points"]:
            assert isinstance(point["id"], int) or self.uuid_pattern.match(point["id"])
            assert isinstance(point["vector"], list)
            assert all(
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
                for value in point["vector"]
            )
            if self.collection_dimension is not None:
                assert len(point["vector"]) == self.collection_dimension
            assert isinstance(point["payload"], dict)
        self.upserts.append(kwargs)

    def search(self, **kwargs):
        project_filter = kwargs["query_filter"]["must"][0]
        assert project_filter["key"] == "project_id"
        assert isinstance(project_filter["match"]["value"], str)
        self.searches.append(kwargs)
        return []

    def delete(self, **kwargs):
        project_filter = self._delete_project_filter(kwargs["points_selector"])
        assert project_filter["key"] == "project_id"
        assert isinstance(project_filter["value"], str)
        self.deletes.append(kwargs)

    def _delete_project_filter(self, selector):
        if isinstance(selector, dict):
            condition = selector["filter"]["must"][0]
            return {
                "key": condition["key"],
                "value": condition["match"]["value"],
            }
        condition = selector.filter.must[0]
        return {
            "key": condition.key,
            "value": condition.match.value,
        }

    def _config_size(self, config):
        if hasattr(config, "size"):
            return config.size
        return config["size"]

    def _config_distance(self, config):
        if hasattr(config, "distance"):
            return config.distance
        return config["distance"]


class FakeQdrantQueryPointsClient:
    def __init__(self):
        self.query_calls = []

    def query_points(self, **kwargs):
        query_filter = kwargs["query_filter"]["must"][0]
        assert query_filter["key"] == "project_id"
        assert isinstance(query_filter["match"]["value"], str)
        self.query_calls.append(kwargs)
        return FakeQueryResponse(points=[{"id": "point-1", "score": 0.9, "payload": {"object_id": "1"}}])


class FakeQueryResponse:
    def __init__(self, points):
        self.points = points


class FakeCollection:
    def __init__(self, size, distance):
        self.config = FakeCollectionConfig(size=size, distance=distance)


class FakeCollectionConfig:
    def __init__(self, size, distance):
        self.params = FakeCollectionParams(size=size, distance=distance)


class FakeCollectionParams:
    def __init__(self, size, distance):
        self.vectors = {"size": size, "distance": distance}


@pytest.mark.asyncio
async def test_embedding_client_sends_openai_compatible_embeddings_request():
    http_client = RecordingHttpClient(
        {"data": [{"embedding": [0.1, 0.2]}, {"embedding": [0.3, 0.4]}]}
    )
    client = EmbeddingClient(
        base_url="http://embedding.local/v1/",
        model="embedding-model",
        api_key="secret",
        http_client=http_client,
    )

    vectors = await client.embed_texts(["text1", "text2"])

    assert vectors == [[0.1, 0.2], [0.3, 0.4]]
    assert http_client.calls == [
        {
            "url": "http://embedding.local/v1/embeddings",
            "json": {"model": "embedding-model", "input": ["text1", "text2"]},
            "headers": {"Authorization": "Bearer secret"},
        }
    ]


@pytest.mark.asyncio
async def test_embedding_client_supports_dashscope_native_embeddings_request():
    http_client = RecordingHttpClient(
        {
            "output": {
                "embeddings": [
                    {"text_index": 1, "embedding": [0.3, 0.4]},
                    {"text_index": 0, "embedding": [0.1, 0.2]},
                ]
            },
            "usage": {},
            "request_id": "request-1",
        }
    )
    client = EmbeddingClient(
        base_url=(
            "https://dashscope.aliyuncs.com/api/v1/services/embeddings/"
            "text-embedding/text-embedding"
        ),
        model="text-embedding-v4",
        api_key="secret",
        dimension=2,
        http_client=http_client,
    )

    vectors = await client.embed_texts(["text1", "text2"])

    assert vectors == [[0.1, 0.2], [0.3, 0.4]]
    assert http_client.calls == [
        {
            "url": (
                "https://dashscope.aliyuncs.com/api/v1/services/embeddings/"
                "text-embedding/text-embedding"
            ),
            "json": {
                "model": "text-embedding-v4",
                "input": {"texts": ["text1", "text2"]},
                "parameters": {"dimension": 2, "output_type": "dense"},
            },
            "headers": {"Authorization": "Bearer secret"},
        }
    ]


@pytest.mark.asyncio
async def test_embedding_client_omits_authorization_header_without_api_key():
    http_client = RecordingHttpClient({"data": [{"embedding": [0.1]}]})
    client = EmbeddingClient(
        base_url="http://embedding.local",
        model="embedding-model",
        http_client=http_client,
    )

    await client.embed_texts(["text"])

    assert http_client.calls[0]["headers"] == {}


@pytest.mark.asyncio
async def test_embedding_client_disables_environment_proxy_for_default_http_client(monkeypatch):
    client_options = []

    class RecordingAsyncClient:
        def __init__(self, **kwargs):
            client_options.append(kwargs)

        async def __aenter__(self):
            return RecordingHttpClient({"data": [{"embedding": [0.1]}]})

        async def __aexit__(self, exc_type, exc, traceback):
            return None

    monkeypatch.setattr(
        "app.services.embeddings.httpx.AsyncClient", RecordingAsyncClient
    )
    client = EmbeddingClient(base_url="http://127.0.0.1:8100/v1", model="embed")

    await client.embed_texts(["text"])

    assert client_options == [{"trust_env": False, "timeout": 120.0}]


@pytest.mark.asyncio
async def test_embedding_client_rejects_partial_provider_response():
    http_client = RecordingHttpClient({"data": [{"embedding": [0.1]}]})
    client = EmbeddingClient(
        base_url="http://embedding.local",
        model="embedding-model",
        http_client=http_client,
    )

    with pytest.raises(ValueError, match="returned 1 embeddings for 2 inputs"):
        await client.embed_texts(["first", "second"])


@pytest.mark.asyncio
async def test_embedding_client_includes_provider_error_body_on_http_failure():
    client = EmbeddingClient(
        base_url="http://embedding.local",
        model="embedding-model",
        http_client=FailingHttpClient(),
    )

    with pytest.raises(RuntimeError, match="quota exceeded"):
        await client.embed_texts(["text"])


@pytest.mark.asyncio
async def test_embedding_client_retries_transient_transport_errors():
    http_client = FlakyTransportHttpClient()
    client = EmbeddingClient(
        base_url="http://embedding.local",
        model="embedding-model",
        http_client=http_client,
        retry_backoff_seconds=0,
    )

    vectors = await client.embed_texts(["text"])

    assert vectors == [[0.1, 0.2]]
    assert len(http_client.calls) == 2


@pytest.mark.asyncio
async def test_embedding_client_reports_transport_error_after_retries():
    http_client = AlwaysFailingTransportHttpClient()
    client = EmbeddingClient(
        base_url="http://embedding.local",
        model="embedding-model",
        http_client=http_client,
        max_retries=2,
        retry_backoff_seconds=0,
    )

    with pytest.raises(RuntimeError, match="connection failed after 3 attempts"):
        await client.embed_texts(["text"])
    assert len(http_client.calls) == 3


@pytest.mark.asyncio
async def test_embedding_client_rejects_malformed_embedding_response():
    http_client = RecordingHttpClient({"data": [{"embedding": "not-a-list"}]})
    client = EmbeddingClient(
        base_url="http://embedding.local",
        model="embedding-model",
        http_client=http_client,
    )

    with pytest.raises(ValueError, match="embedding at index 0 must be a list"):
        await client.embed_texts(["text"])


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_value", ["0.1", True, float("nan"), float("inf")])
async def test_embedding_client_rejects_non_finite_numeric_embedding_values(bad_value):
    http_client = RecordingHttpClient({"data": [{"embedding": [0.1, bad_value]}]})
    client = EmbeddingClient(
        base_url="http://embedding.local",
        model="embedding-model",
        http_client=http_client,
    )

    with pytest.raises(ValueError, match="finite numeric"):
        await client.embed_texts(["text"])


@pytest.mark.asyncio
async def test_embedding_client_rejects_mixed_embedding_dimensions():
    http_client = RecordingHttpClient(
        {"data": [{"embedding": [0.1, 0.2]}, {"embedding": [0.3]}]}
    )
    client = EmbeddingClient(
        base_url="http://embedding.local",
        model="embedding-model",
        http_client=http_client,
    )

    with pytest.raises(ValueError, match="dimension mismatch"):
        await client.embed_texts(["first", "second"])


@pytest.mark.asyncio
async def test_embedding_client_rejects_configured_dimension_mismatch():
    http_client = RecordingHttpClient({"data": [{"embedding": [0.1, 0.2]}]})
    client = EmbeddingClient(
        base_url="http://embedding.local",
        model="embedding-model",
        dimension=3,
        http_client=http_client,
    )

    with pytest.raises(ValueError, match="expected dimension 3"):
        await client.embed_texts(["text"])


@pytest.mark.asyncio
async def test_fake_embedding_returns_repeatable_fixed_dimension_vectors():
    client = FakeEmbeddingClient(dimension=8)

    first = await client.embed_texts(["alpha", "beta", "alpha"])
    second = await client.embed_texts(["alpha"])

    assert [len(vector) for vector in first] == [8, 8, 8]
    assert first[0] == first[2]
    assert first[0] == second[0]
    assert first[0] != first[1]


def test_qdrant_upsert_payload_includes_required_object_metadata():
    qdrant = FakeQdrantClient()
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")
    objects = [
        {
            "id": "object-1",
            "project_id": 1,
            "file_id": 9,
            "object_id": 22,
            "target_object_id": 33,
            "parent_id": None,
            "object_type": "paragraph_chunk",
            "page_start": 2,
            "page_end": 3,
            "heading_path": ["A", "B"],
            "metadata": {"vector_kind": "context"},
            "display_text": "Display",
            "embedding_text": "Embedding",
        }
    ]

    store.upsert_objects(objects, [[0.1, 0.2]])

    point = qdrant.upserts[0]["points"][0]
    assert FakeQdrantClient.uuid_pattern.match(point["id"])
    assert point["vector"] == [0.1, 0.2]
    assert point["payload"] == {
        "project_id": "1",
        "file_id": "9",
        "object_id": "22",
        "target_object_id": "33",
        "parent_id": None,
        "object_type": "paragraph_chunk",
        "page_start": 2,
        "page_end": 3,
        "heading_path": ["A", "B"],
        "vector_type": "context",
    }


def test_qdrant_point_ids_are_deterministic_uuid_strings_for_arbitrary_object_ids():
    qdrant = FakeQdrantClient()
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")
    obj = {
        "id": "file-1",
        "project_id": "project-1",
        "file_id": "file-1",
        "object_type": "paragraph_chunk",
        "page_start": None,
        "page_end": None,
        "heading_path": [],
    }

    store.upsert_objects([obj], [[0.1]])
    store.upsert_objects([obj], [[0.2]])

    first = qdrant.upserts[0]["points"][0]["id"]
    second = qdrant.upserts[1]["points"][0]["id"]
    assert first == second
    assert FakeQdrantClient.uuid_pattern.match(first)


def test_fake_qdrant_rejects_vector_dimension_that_does_not_match_collection():
    qdrant = FakeQdrantClient()
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")
    store.ensure_collection(dimension=2)

    with pytest.raises(AssertionError):
        store.upsert_objects(
            [
                {
                    "id": "object-1",
                    "project_id": "project-1",
                    "file_id": "file-1",
                    "object_type": "paragraph_chunk",
                    "page_start": None,
                    "page_end": None,
                    "heading_path": [],
                }
            ],
            [[0.1]],
        )


@pytest.mark.parametrize("bad_value", ["0.1", True, float("nan"), float("inf")])
def test_fake_qdrant_rejects_non_finite_numeric_vector_values(bad_value):
    qdrant = FakeQdrantClient()
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")
    store.ensure_collection(dimension=2)

    with pytest.raises(AssertionError):
        store.upsert_objects(
            [
                {
                    "id": "object-1",
                    "project_id": "project-1",
                    "file_id": "file-1",
                    "object_type": "paragraph_chunk",
                    "page_start": None,
                    "page_end": None,
                    "heading_path": [],
                }
            ],
            [[0.1, bad_value]],
        )


def test_qdrant_search_includes_project_filter():
    qdrant = FakeQdrantClient()
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")

    store.search(project_id="project-1", query_vector=[0.1, 0.2], top_k=7)

    search = qdrant.searches[0]
    assert search["collection_name"] == "planning_objects"
    assert search["query_vector"] == [0.1, 0.2]
    assert search["limit"] == 7
    assert search["query_filter"] == {
        "must": [{"key": "project_id", "match": {"value": "project-1"}}]
    }


def test_qdrant_search_normalizes_project_filter_to_string():
    qdrant = FakeQdrantClient()
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")

    store.search(project_id=1, query_vector=[0.1, 0.2], top_k=7)

    assert qdrant.searches[0]["query_filter"] == {
        "must": [{"key": "project_id", "match": {"value": "1"}}]
    }


def test_qdrant_search_uses_query_points_when_search_api_is_unavailable():
    qdrant = FakeQdrantQueryPointsClient()
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")

    result = store.search(project_id="project-1", query_vector=[0.1, 0.2], top_k=7)

    query = qdrant.query_calls[0]
    assert result == [{"id": "point-1", "score": 0.9, "payload": {"object_id": "1"}}]
    assert query["collection_name"] == "planning_objects"
    assert query["query"] == [0.1, 0.2]
    assert query["limit"] == 7
    assert query["query_filter"] == {
        "must": [{"key": "project_id", "match": {"value": "project-1"}}]
    }


def test_qdrant_delete_project_uses_project_filter():
    qdrant = FakeQdrantClient()
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")

    store.delete_project(project_id=42)

    assert qdrant.deletes[0]["collection_name"] == "planning_objects"
    selector = qdrant.deletes[0]["points_selector"]
    if isinstance(selector, dict):
        assert selector == {
            "filter": {
                "must": [{"key": "project_id", "match": {"value": "42"}}]
            }
        }
    else:
        condition = selector.filter.must[0]
        assert condition.key == "project_id"
        assert condition.match.value == "42"


def test_qdrant_delete_project_also_cleans_legacy_collections():
    qdrant = FakeQdrantClient(existing_collection=FakeCollection(size=8, distance="Cosine"))
    store = QdrantVectorStore(
        client=qdrant,
        collection_name="planning_objects_1024",
        cleanup_collection_names=["planning_objects"],
    )

    store.delete_project(project_id=42)

    assert [delete["collection_name"] for delete in qdrant.deletes] == [
        "planning_objects_1024",
        "planning_objects",
    ]


def test_qdrant_client_disables_environment_proxy_when_constructed(monkeypatch):
    client_options = []

    class RecordingQdrantClient(FakeQdrantClient):
        def __init__(self, **kwargs):
            super().__init__()
            client_options.append(kwargs)

    monkeypatch.setattr(
        "app.services.vector_store.QdrantClient", RecordingQdrantClient
    )

    QdrantVectorStore(
        url="http://127.0.0.1:6333",
        collection_name="planning_objects",
    )

    assert client_options == [
        {"url": "http://127.0.0.1:6333", "trust_env": False}
    ]


def test_ensure_collection_creates_missing_collection_without_recreate():
    qdrant = FakeQdrantClient()
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")

    store.ensure_collection(dimension=8)

    assert len(qdrant.created_collections) == 1
    assert qdrant.recreated_collections == []


def test_ensure_collection_keeps_matching_existing_collection():
    qdrant = FakeQdrantClient(existing_collection=FakeCollection(size=8, distance="Cosine"))
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")

    store.ensure_collection(dimension=8)

    assert qdrant.created_collections == []
    assert qdrant.recreated_collections == []


def test_ensure_collection_rejects_existing_collection_dimension_mismatch():
    qdrant = FakeQdrantClient(existing_collection=FakeCollection(size=4, distance="Cosine"))
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")

    with pytest.raises(ValueError, match="dimension mismatch"):
        store.ensure_collection(dimension=8)


def test_ensure_collection_rejects_existing_collection_distance_mismatch():
    qdrant = FakeQdrantClient(existing_collection=FakeCollection(size=8, distance="Dot"))
    store = QdrantVectorStore(client=qdrant, collection_name="planning_objects")

    with pytest.raises(ValueError, match="distance mismatch"):
        store.ensure_collection(dimension=8)
