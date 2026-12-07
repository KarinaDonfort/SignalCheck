from typing import Protocol

from app.error_catalog import ERROR_CATALOG
from app.models import ProviderRequest, ProviderResponse


class ProviderError(RuntimeError):
    def __init__(
        self,
        kind: str,
        message: str,
        *,
        retryable: bool,
        status_code: int,
        retry_after_s: int | None = None,
    ) -> None:
        if kind not in ERROR_CATALOG:
            kind = "internal"
            message = ERROR_CATALOG[kind].message
            retryable = ERROR_CATALOG[kind].retryable
            status_code = ERROR_CATALOG[kind].status_code
            retry_after_s = None
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
        self.retry_after_s = max(0, retry_after_s) if retry_after_s is not None else None


class Provider(Protocol):
    def generate(self, request: ProviderRequest) -> ProviderResponse: ...
