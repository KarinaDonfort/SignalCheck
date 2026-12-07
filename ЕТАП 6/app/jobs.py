import hashlib
import secrets
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.models import (
    AnalysisJobEvent,
    AnalysisJobResponse,
    AnalysisJobStatus,
    AnalysisResponse,
    ErrorDetails,
)


class JobNotFound(LookupError):
    pass


class IdempotencyConflict(ValueError):
    pass


class JobNotCancellable(ValueError):
    pass


class JobCapacityError(RuntimeError):
    pass


@dataclass
class _AnalysisJob:
    id: str
    request_id: str
    idempotency_key: str
    input_digest: str
    status: AnalysisJobStatus
    created_at: datetime
    updated_at: datetime
    result: AnalysisResponse | None = None
    error: ErrorDetails | None = None
    cancellation_requested: bool = False
    events: list[AnalysisJobEvent] = field(default_factory=list)


class AnalysisJobs:
    def __init__(
        self,
        retention: timedelta = timedelta(minutes=30),
        max_active_jobs: int = 20,
    ) -> None:
        self._retention = retention
        self._max_active_jobs = max_active_jobs
        self._lock = threading.RLock()
        self._jobs: dict[str, _AnalysisJob] = {}
        self._idempotency: dict[str, str] = {}

    @staticmethod
    def digest_input(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def create(
        self,
        idempotency_key: str,
        input_digest: str,
        request_id: str,
    ) -> tuple[AnalysisJobResponse, bool]:
        now = datetime.now(timezone.utc)
        with self._lock:
            self._prune(now)
            existing_id = self._idempotency.get(idempotency_key)
            if existing_id:
                existing = self._jobs[existing_id]
                if existing.input_digest != input_digest:
                    raise IdempotencyConflict(
                        "Цей ключ уже використано для іншого тексту."
                    )
                return self._snapshot(existing), False

            active_count = sum(
                job.status in {"queued", "running"}
                for job in self._jobs.values()
            )
            if active_count >= self._max_active_jobs:
                raise JobCapacityError("Наразі забагато активних завдань.")

            job = _AnalysisJob(
                id=secrets.token_urlsafe(24),
                request_id=request_id,
                idempotency_key=idempotency_key,
                input_digest=input_digest,
                status="queued",
                created_at=now,
                updated_at=now,
            )
            self._jobs[job.id] = job
            self._idempotency[idempotency_key] = job.id
            self._append_event(job, "Завдання прийнято до черги.")
            return self._snapshot(job), True

    def start(self, job_id: str) -> bool:
        with self._lock:
            job = self._get(job_id)
            if job.status != "queued":
                return False
            if job.cancellation_requested:
                self._set_terminal(job, "cancelled", "Завдання скасовано до запуску.")
                return False
            job.status = "running"
            job.updated_at = datetime.now(timezone.utc)
            self._append_event(job, "Провайдер розпочав аналіз.")
            return True

    def complete(self, job_id: str, result: AnalysisResponse) -> None:
        with self._lock:
            job = self._get(job_id)
            if job.cancellation_requested:
                self._set_cancelled(job, "Результат відкинуто після скасування.")
                return
            job.result = result
            self._set_terminal(job, "succeeded", "Аналіз завершено.")

    def fail(self, job_id: str, error: ErrorDetails) -> None:
        with self._lock:
            job = self._get(job_id)
            job.error = error
            self._set_terminal(
                job,
                "failed",
                "Під час аналізу сталася помилка.",
                error=error,
            )

    def finish_cancelled(
        self,
        job_id: str,
        error: ErrorDetails | None = None,
    ) -> None:
        with self._lock:
            job = self._get(job_id)
            job.error = error
            self._set_cancelled(job, "Завдання скасовано.")

    def cancel(self, job_id: str) -> AnalysisJobResponse:
        with self._lock:
            job = self._get(job_id)
            if job.status in {"succeeded", "failed", "cancelled"}:
                raise JobNotCancellable("Завершене завдання не можна скасувати.")
            if not job.cancellation_requested:
                job.cancellation_requested = True
                job.updated_at = datetime.now(timezone.utc)
                self._append_event(
                    job,
                    "Запит на скасування прийнято; поточний виклик провайдера може завершитися.",
                )
                if job.status == "queued":
                    self._set_cancelled(job, "Завдання скасовано до запуску.")
            return self._snapshot(job)

    def cancellation_requested(self, job_id: str) -> bool:
        with self._lock:
            return self._get(job_id).cancellation_requested

    def get(self, job_id: str) -> AnalysisJobResponse:
        with self._lock:
            self._prune(datetime.now(timezone.utc))
            return self._snapshot(self._get(job_id))

    def events_since(self, job_id: str, sequence: int) -> list[AnalysisJobEvent]:
        with self._lock:
            job = self._get(job_id)
            return [event for event in job.events if event.sequence > sequence]

    def last_sequence(self, job_id: str) -> int:
        with self._lock:
            job = self._get(job_id)
            return job.events[-1].sequence if job.events else 0

    def _get(self, job_id: str) -> _AnalysisJob:
        try:
            return self._jobs[job_id]
        except KeyError as error:
            raise JobNotFound("Завдання не знайдено або термін його зберігання минув.") from error

    def _snapshot(self, job: _AnalysisJob) -> AnalysisJobResponse:
        return AnalysisJobResponse(
            id=job.id,
            status=job.status,
            request_id=job.request_id,
            created_at=job.created_at,
            updated_at=job.updated_at,
            result=job.result,
            error=job.error,
            cancellation_requested=job.cancellation_requested,
        )

    def _append_event(self, job: _AnalysisJob, message: str) -> None:
        job.events.append(
            AnalysisJobEvent(
                sequence=len(job.events) + 1,
                status=job.status,
                message=message,
                occurred_at=job.updated_at,
                error=job.error if job.status == "failed" else None,
            )
        )

    def _set_terminal(
        self,
        job: _AnalysisJob,
        status: AnalysisJobStatus,
        message: str,
        error: ErrorDetails | None = None,
    ) -> None:
        job.status = status
        job.updated_at = datetime.now(timezone.utc)
        if error is not None:
            job.error = error
        self._append_event(job, message)

    def _set_cancelled(self, job: _AnalysisJob, message: str) -> None:
        self._set_terminal(job, "cancelled", message)

    def _prune(self, now: datetime) -> None:
        expired = [
            job_id
            for job_id, job in self._jobs.items()
            if job.status in {"succeeded", "failed", "cancelled"}
            and now - job.updated_at > self._retention
        ]
        for job_id in expired:
            job = self._jobs.pop(job_id)
            if self._idempotency.get(job.idempotency_key) == job_id:
                del self._idempotency[job.idempotency_key]
