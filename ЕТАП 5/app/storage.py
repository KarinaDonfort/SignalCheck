import sqlite3
from pathlib import Path
from typing import Protocol

from app.models import AnalysisRecord


class StorageError(RuntimeError):
    pass


class AnalysisStorage(Protocol):
    def initialize(self) -> None: ...

    def save(self, record: AnalysisRecord) -> None: ...

    def is_ready(self) -> bool: ...


class SQLiteStorage:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._memory_connection: sqlite3.Connection | None = None

    def initialize(self) -> None:
        if self.db_path == ":memory:":
            if self._memory_connection is None:
                self._memory_connection = sqlite3.connect(
                    ":memory:",
                    check_same_thread=False,
                )
            connection = self._memory_connection
        else:
            path = Path(self.db_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(path)

        try:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS analysis_records (
                    request_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    indicator_count INTEGER NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    latency_ms REAL NOT NULL
                )
                """
            )
            connection.commit()
        except sqlite3.Error as error:
            raise StorageError("Не вдалося ініціалізувати сховище") from error
        finally:
            if connection is not self._memory_connection:
                connection.close()

    def save(self, record: AnalysisRecord) -> None:
        connection = self._connect()
        try:
            connection.execute(
                """
                INSERT INTO analysis_records
                    (request_id, created_at, risk_level, indicator_count,
                     provider, model, latency_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.request_id,
                    record.created_at.isoformat(),
                    record.risk_level,
                    record.indicator_count,
                    record.provider,
                    record.model,
                    record.latency_ms,
                ),
            )
            connection.commit()
        except sqlite3.Error as error:
            raise StorageError("Не вдалося зберегти результат перевірки") from error
        finally:
            if connection is not self._memory_connection:
                connection.close()

    def is_ready(self) -> bool:
        try:
            connection = self._connect()
        except StorageError:
            return False
        try:
            row = connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = 'analysis_records'"
            ).fetchone()
            return row is not None
        except sqlite3.Error:
            return False
        finally:
            if connection is not self._memory_connection:
                connection.close()

    def _connect(self) -> sqlite3.Connection:
        if self._memory_connection is not None:
            return self._memory_connection
        try:
            return sqlite3.connect(self.db_path)
        except sqlite3.Error as error:
            raise StorageError("Сховище недоступне") from error


class MemoryStorage:
    def __init__(self) -> None:
        self.records: dict[str, AnalysisRecord] = {}

    def initialize(self) -> None:
        return None

    def save(self, record: AnalysisRecord) -> None:
        self.records[record.request_id] = record

    def is_ready(self) -> bool:
        return True
