from __future__ import annotations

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


def test_console_buttons_follow_owner_request() -> None:
    names = [spec.command for spec in COMMANDS]
    assert "whitelist list" not in names
    assert all(not name.startswith("swl ") for name in names)
    assert "/sorrowadmin promo random" in names
