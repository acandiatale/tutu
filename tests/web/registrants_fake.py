"""An in-memory stand-in for `sbmig.web.registrants.Registrants`, shared by the tests of v2.1z-ei.

Same public methods. `down = True` makes every asking method raise `RegistryUnavailable`. `calls` lists
(method, argument) in order, so a test can tell what was asked and what was not. `start_waits` lists the
`wait_s` of every `start` call.
"""
from __future__ import annotations

from sbmig.web.registrants import RegistryUnavailable


class FakeRegistrants:
    def __init__(self, rows: dict[str, str] | None = None) -> None:
        self.rows: dict[str, str] = dict(rows or {})
        self.down = False
        self.started = False
        self.closed = False
        self.calls: list[tuple[str, str | None]] = []
        self.start_waits: list[float] = []      # the wait_s of every start() call, in order

    def _ask(self, method: str, arg: str | None = None) -> None:
        self.calls.append((method, arg))
        if self.down:
            raise RegistryUnavailable("the registry of registrants cannot be reached")

    def start(self, wait_s: float = 0.0) -> bool:
        self.started = True
        self.start_waits.append(wait_s)
        return not self.down

    def ping(self) -> None:
        self._ask("ping")

    def record(self, key: str, person: str) -> None:
        self._ask("record", key)
        self.rows[key] = person

    def person_of(self, key: str) -> str | None:
        self._ask("person_of", key)
        return self.rows.get(key)

    def is_registrant(self, key: str, person: str) -> bool:
        self._ask("is_registrant", key)
        return self.rows.get(key) == person

    def keys_of(self, person: str) -> frozenset[str]:
        self._ask("keys_of", person)
        return frozenset(k for k, p in self.rows.items() if p == person)

    def everyone(self) -> dict[str, str]:
        self._ask("everyone")
        return dict(self.rows)

    def forget(self, key: str) -> None:
        self._ask("forget", key)
        self.rows.pop(key, None)

    def close(self) -> None:
        self.closed = True
