from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import yaml

from app.server.commands import COMMANDS


def test_catalog_has_all_owner_sets() -> None:
    path = Path(__file__).parents[1] / "data" / "kb" / "donate_privileges.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    sets = data["sets"]
    assert len(sets) == 48
    assert sum(len(item["items"]) for item in sets) == 330
    for item in sets:
        assert item["name"]
        assert item["rarity"]
        assert item["armor"]["rub"] > 0
        assert item["armor"]["uzs"] > 0
        assert item["armor"]["stars"] > 0

    assert min(part["rub"] for item in sets for part in item["items"]) >= 40
    assert max(item["armor"]["rub"] for item in sets) <= 800
    assert max(part["rub"] for item in sets for part in item["items"]) <= 800

    order = ["Редкий", "Эпический", "Легендарный", "Мифический", "Особый"]
    for lower, higher in pairwise(order):
        low_max = max(
            max(part["rub"] for part in item["items"]) for item in sets if item["rarity"] == lower
        )
        high_min = min(
            min(part["rub"] for part in item["items"]) for item in sets if item["rarity"] == higher
        )
        assert low_max < high_min, (lower, high_min)


def test_console_buttons_follow_owner_request() -> None:
    names = [spec.command for spec in COMMANDS]
    assert "whitelist list" not in names
    assert all(not name.startswith("swl ") for name in names)
    assert "/sorrowadmin promo random" in names
