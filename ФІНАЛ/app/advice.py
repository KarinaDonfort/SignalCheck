import hashlib
import json
import math
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Iterable, Protocol, Sequence

import httpx
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field
from requests.exceptions import RequestException


EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
CORPUS_PATH = Path(__file__).parent / "advice_corpus.json"
RESULT_LIMIT = 6


class AdviceSearchError(RuntimeError):
    def __init__(
        self,
        message: str,
        kind: str = "advice_unavailable",
        retry_after_s: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.retry_after_s = retry_after_s


class AdviceDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=600)
    source_name: str = Field(min_length=1, max_length=120)
    source_url: AnyHttpUrl

    @property
    def embedding_text(self) -> str:
        return f"{self.title}. {self.summary}"


class AdviceResult(BaseModel):
    id: str
    title: str
    summary: str
    source_name: str
    source_url: AnyHttpUrl


class TextEncoder(Protocol):
    def embed(self, texts: list[str]) -> Iterable[Sequence[float]]:
        ...


def load_advice_documents(path: Path = CORPUS_PATH) -> list[AdviceDocument]:
    raw_documents = json.loads(path.read_text(encoding="utf-8"))
    documents = [AdviceDocument.model_validate(item) for item in raw_documents]
    ids = [document.id for document in documents]
    if not documents or len(ids) != len(set(ids)):
        raise ValueError("База порад має бути непорожньою та містити унікальні ID")
    return documents


class FastEmbedEncoder:
    def __init__(self) -> None:
        try:
            from fastembed import TextEmbedding
        except ImportError as error:
            raise AdviceSearchError(
                "Не встановлено залежність fastembed для локального пошуку"
            ) from error
        try:
            self._model = TextEmbedding(model_name=EMBEDDING_MODEL)
        except (
            httpx.HTTPError,
            OSError,
            RequestException,
            RuntimeError,
            TimeoutError,
            ValueError,
        ) as error:
            raise AdviceSearchError(
                "Не вдалося завантажити локальну модель семантичного пошуку"
            ) from error

    def embed(self, texts: list[str]) -> Iterable[Sequence[float]]:
        try:
            return list(self._model.embed(texts))
        except (
            httpx.HTTPError,
            OSError,
            RequestException,
            RuntimeError,
            TimeoutError,
            ValueError,
        ) as error:
            raise AdviceSearchError(
                "Не вдалося обчислити вектори для семантичного пошуку"
            ) from error


class AdviceSearchService:
    def __init__(
        self,
        documents: list[AdviceDocument] | None = None,
        encoder_factory: Callable[[], TextEncoder] = FastEmbedEncoder,
        cache_ttl_s: float = 300.0,
    ) -> None:
        self._documents = documents if documents is not None else load_advice_documents()
        if not self._documents:
            raise ValueError("База порад не може бути порожньою")
        self._encoder_factory = encoder_factory
        self._cache_ttl_s = max(0.0, cache_ttl_s)
        self._encoder: TextEncoder | None = None
        self._document_vectors: list[Sequence[float]] | None = None
        self._lock = threading.Lock()
        corpus_fingerprint = json.dumps(
            [document.model_dump(mode="json") for document in self._documents],
            sort_keys=True,
            ensure_ascii=False,
        )
        self._corpus_version = hashlib.sha256(
            corpus_fingerprint.encode("utf-8")
        ).hexdigest()
        self._result_cache: OrderedDict[str, tuple[float, list[AdviceResult]]] = OrderedDict()
        self.cache_hits = 0
        self.cache_misses = 0

    @property
    def is_loaded(self) -> bool:
        return self._document_vectors is not None

    def search(self, query: str) -> list[AdviceResult]:
        results, _ = self.search_with_cache(query)
        return results

    def search_with_cache(
        self,
        query: str,
        *,
        bypass_cache: bool = False,
    ) -> tuple[list[AdviceResult], bool]:
        normalized_query = query.strip()
        if not 3 <= len(normalized_query) <= 500:
            raise ValueError("Запит для пошуку має містити від 3 до 500 символів")

        cache_key = hashlib.sha256(
            json.dumps(
                {
                    "schema": "advice-search-v1",
                    "model": EMBEDDING_MODEL,
                    "corpus": self._corpus_version,
                    "query": normalized_query,
                },
                ensure_ascii=False,
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        with self._lock:
            now = time.monotonic()
            cached = self._result_cache.get(cache_key)
            if (
                not bypass_cache
                and cached is not None
                and cached[0] > now
            ):
                self._result_cache.move_to_end(cache_key)
                self.cache_hits += 1
                return list(cached[1]), True
            if cached is not None:
                self._result_cache.pop(cache_key, None)
            self.cache_misses += 1
            if self._encoder is None:
                self._encoder = self._encoder_factory()
            if self._document_vectors is None:
                vectors = list(
                    self._encoder.embed(
                        [document.embedding_text for document in self._documents]
                    )
                )
                self._validate_vectors(vectors, len(self._documents))
                self._document_vectors = vectors

            query_vectors = list(self._encoder.embed([normalized_query]))
            self._validate_vectors(query_vectors, 1)
            query_vector = query_vectors[0]
            ranked = sorted(
                (
                    (self._cosine_similarity(query_vector, document_vector), index)
                    for index, document_vector in enumerate(self._document_vectors)
                ),
                key=lambda item: (-item[0], self._documents[item[1]].id),
            )

        results = [
            AdviceResult.model_validate(self._documents[index].model_dump())
            for _, index in ranked[:RESULT_LIMIT]
        ]
        if self._cache_ttl_s > 0:
            with self._lock:
                self._result_cache[cache_key] = (
                    time.monotonic() + self._cache_ttl_s,
                    results,
                )
                self._result_cache.move_to_end(cache_key)
                while len(self._result_cache) > 256:
                    self._result_cache.popitem(last=False)
        return results, False

    @staticmethod
    def _validate_vectors(
        vectors: list[Sequence[float]],
        expected_count: int,
    ) -> None:
        if len(vectors) != expected_count or not vectors:
            raise AdviceSearchError(
                "Модель повернула неочікувану кількість векторів",
                kind="invalid_output",
            )
        dimension = len(vectors[0])
        if not dimension:
            raise AdviceSearchError("Модель повернула порожній вектор", kind="invalid_output")
        for vector in vectors:
            if len(vector) != dimension or not all(
                math.isfinite(float(value)) for value in vector
            ):
                raise AdviceSearchError("Модель повернула некоректний вектор", kind="invalid_output")

    @staticmethod
    def _cosine_similarity(
        left: Sequence[float],
        right: Sequence[float],
    ) -> float:
        if len(left) != len(right):
            raise AdviceSearchError("Розмірності векторів пошуку не збігаються", kind="invalid_output")
        left_values = [float(value) for value in left]
        right_values = [float(value) for value in right]
        left_norm = math.sqrt(math.fsum(value * value for value in left_values))
        right_norm = math.sqrt(math.fsum(value * value for value in right_values))
        if left_norm == 0 or right_norm == 0:
            return 0.0
        dot_product = math.fsum(
            left_value * right_value
            for left_value, right_value in zip(left_values, right_values)
        )
        return dot_product / (left_norm * right_norm)
