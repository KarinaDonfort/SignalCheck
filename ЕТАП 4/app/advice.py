import json
import math
import threading
from pathlib import Path
from typing import Callable, Iterable, Protocol, Sequence

import httpx
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field
from requests.exceptions import RequestException


EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
CORPUS_PATH = Path(__file__).parent / "advice_corpus.json"
RESULT_LIMIT = 3


class AdviceSearchError(RuntimeError):
    pass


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
    ) -> None:
        self._documents = documents if documents is not None else load_advice_documents()
        if not self._documents:
            raise ValueError("База порад не може бути порожньою")
        self._encoder_factory = encoder_factory
        self._encoder: TextEncoder | None = None
        self._document_vectors: list[Sequence[float]] | None = None
        self._lock = threading.Lock()

    @property
    def is_loaded(self) -> bool:
        return self._document_vectors is not None

    def search(self, query: str) -> list[AdviceResult]:
        normalized_query = query.strip()
        if not 3 <= len(normalized_query) <= 500:
            raise ValueError("Запит для пошуку має містити від 3 до 500 символів")

        with self._lock:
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

        return [
            AdviceResult.model_validate(self._documents[index].model_dump())
            for _, index in ranked[:RESULT_LIMIT]
        ]

    @staticmethod
    def _validate_vectors(
        vectors: list[Sequence[float]],
        expected_count: int,
    ) -> None:
        if len(vectors) != expected_count or not vectors:
            raise AdviceSearchError("Модель повернула неочікувану кількість векторів")
        dimension = len(vectors[0])
        if not dimension:
            raise AdviceSearchError("Модель повернула порожній вектор")
        for vector in vectors:
            if len(vector) != dimension or not all(
                math.isfinite(float(value)) for value in vector
            ):
                raise AdviceSearchError("Модель повернула некоректний вектор")

    @staticmethod
    def _cosine_similarity(
        left: Sequence[float],
        right: Sequence[float],
    ) -> float:
        if len(left) != len(right):
            raise AdviceSearchError("Розмірності векторів пошуку не збігаються")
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
