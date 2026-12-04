from typing import Protocol

from app.models import ProviderRequest, ProviderResponse


class ProviderError(RuntimeError):
    def __init__(
        self,
        kind: str,
        message: str,
        *,
        retryable: bool,
        status_code: int,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retryable = retryable
        self.status_code = status_code


class Provider(Protocol):
    def generate(self, request: ProviderRequest) -> ProviderResponse: ...
