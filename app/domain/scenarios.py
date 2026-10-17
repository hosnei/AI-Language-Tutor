"""Scenario catalogue, loaded once from `app/data/scenarios.json`.

Scenarios are content, not code: adding an exam situation means editing JSON.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from app.core.errors import NotFoundError
from app.domain.models import Level, Scenario

_DATA = Path(__file__).resolve().parent.parent / "data" / "scenarios.json"


class ScenarioCatalog:
    def __init__(self, scenarios: list[Scenario]) -> None:
        ids = [s.id for s in scenarios]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate scenario ids in catalogue")
        self._by_id = {s.id: s for s in scenarios}

    @classmethod
    def from_file(cls, path: Path = _DATA) -> ScenarioCatalog:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls([Scenario.model_validate(item) for item in raw])

    def list(self, level: Level | None = None) -> list[Scenario]:
        items = list(self._by_id.values())
        return [s for s in items if level is None or level in s.levels]

    def get(self, scenario_id: str) -> Scenario:
        try:
            return self._by_id[scenario_id]
        except KeyError as exc:
            raise NotFoundError(f"Unknown scenario '{scenario_id}'.") from exc


@lru_cache
def get_catalog() -> ScenarioCatalog:
    return ScenarioCatalog.from_file()
