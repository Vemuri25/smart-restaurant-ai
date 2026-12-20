"""Where the agent keeps its memory and conversations.

* In memory (default for tests): fast, and gone when the program stops.
* In a SQLite file (the app and demos): survives restarts. Long-term memory,
  feedback and orders go into a LangGraph SqliteStore; each conversation's thread
  state goes into a SqliteSaver checkpointer. Both live in the same database file.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.store.sqlite import SqliteStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "restaurant.db"


@dataclass
class Storage:
    store: BaseStore
    checkpointer: BaseCheckpointSaver
    path: Path | None = None
    _connections: list[sqlite3.Connection] = field(default_factory=list, repr=False)

    @property
    def persistent(self) -> bool:
        return self.path is not None

    def close(self) -> None:
        for conn in self._connections:
            conn.close()
        self._connections.clear()


def open_storage(db_path: str | Path | None = None) -> Storage:
    """db_path=None -> in memory; otherwise a SQLite file (created if missing)."""
    if db_path is None:
        return Storage(InMemoryStore(), InMemorySaver())

    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # The store manages its own transactions, so its connection runs in autocommit mode.
    store_conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    store_conn.execute("PRAGMA journal_mode=WAL")     # store and checkpointer share the file safely
    store = SqliteStore(store_conn)
    store.setup()
    saver_conn = sqlite3.connect(path, check_same_thread=False)
    checkpointer = SqliteSaver(saver_conn)
    checkpointer.setup()
    return Storage(store, checkpointer, path, [store_conn, saver_conn])
