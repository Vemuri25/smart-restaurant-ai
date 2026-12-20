"""Who may read or write which memory.

Every guest and the manager is a *principal*. Memory is organised by namespace,
and each namespace has an owner rule:

    customers/<ID>/...      private to guest <ID>        (read + write: that guest only)
    manager/...             private to the manager       (read + write: manager only, e.g. drafts)
    restaurant/specials     shared                       (read: everyone, write: manager only)
    restaurant/settings     shared                       (read: everyone, write: manager only, e.g. clock)
    restaurant/..., feedback/...  shared                 (read: everyone, write: guests, waiter and
                                                          manager, through tools that validate records)

Principals: each guest, the manager (Menu agent) and the waiter system (Waiter agent,
which reads the shared board and records special sales, but can never write specials
or read a guest's private memory).

ScopedStore wraps the real store and checks the rule on every call, so a mistake
anywhere in the code cannot leak one guest's private data to another.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from langgraph.store.base import BaseStore

MANAGER_ID = "MANAGER"
WAITER_ID = "WAITER"
MANAGER_ONLY_WRITE = {("restaurant", "specials"), ("restaurant", "stock"), ("restaurant", "settings")}


class AccessDenied(PermissionError):
    """A principal tried to read or write memory it does not own."""


@dataclass(frozen=True)
class Principal:
    user_id: str
    role: str                     # "guest" | "manager" | "waiter"

    @staticmethod
    def guest(user_id: str) -> "Principal":
        uid = user_id.strip().upper()
        if not uid or uid in (MANAGER_ID, WAITER_ID):
            raise ValueError(f"'{user_id}' cannot be used as a guest id")
        return Principal(uid, "guest")

    @staticmethod
    def manager() -> "Principal":
        return Principal(MANAGER_ID, "manager")

    @staticmethod
    def waiter() -> "Principal":
        return Principal(WAITER_ID, "waiter")

    @staticmethod
    def of(user_id: str) -> "Principal":
        return Principal.manager() if user_id.strip().upper() == MANAGER_ID else Principal.guest(user_id)

    def __str__(self) -> str:
        return f"{self.role} {self.user_id}"


def can_read(who: Principal, namespace: tuple[str, ...]) -> bool:
    area = namespace[0] if namespace else ""
    if area == "customers":
        return who.role == "guest" and len(namespace) > 1 and namespace[1] == who.user_id
    if area == "manager":
        return who.role == "manager"
    return area in ("restaurant", "feedback")


def can_write(who: Principal, namespace: tuple[str, ...]) -> bool:
    if namespace[:2] in MANAGER_ONLY_WRITE:
        return who.role == "manager"
    return can_read(who, namespace)


class ScopedStore:
    """A view of the store as seen by one principal. Unauthorised calls raise AccessDenied."""

    def __init__(self, store: BaseStore, who: Principal):
        self._store = store
        self.who = who

    def _check(self, allowed: bool, action: str, namespace: tuple[str, ...]) -> None:
        if not allowed:
            raise AccessDenied(f"{self.who} may not {action} {'/'.join(namespace)}")

    def get(self, namespace: tuple[str, ...], key: str, **kwargs: Any):
        self._check(can_read(self.who, namespace), "read", namespace)
        return self._store.get(namespace, key, **kwargs)

    def search(self, namespace_prefix: tuple[str, ...], **kwargs: Any) -> Iterable:
        self._check(can_read(self.who, namespace_prefix), "read", namespace_prefix)
        return self._store.search(namespace_prefix, **kwargs)

    def put(self, namespace: tuple[str, ...], key: str, value: dict, **kwargs: Any) -> None:
        self._check(can_write(self.who, namespace), "write", namespace)
        self._store.put(namespace, key, value, **kwargs)

    def delete(self, namespace: tuple[str, ...], key: str) -> None:
        self._check(can_write(self.who, namespace), "write", namespace)
        self._store.delete(namespace, key)
