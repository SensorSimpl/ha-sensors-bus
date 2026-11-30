"""Consistency of the add-on files (config, translations, version)."""

from __future__ import annotations

from pathlib import Path

from ruamel.yaml import YAML

import sensorbus_bridge

ADDON = Path(__file__).resolve().parent.parent / "sensorbus"


def load(path: Path):
    return YAML(typ="safe").load(path.read_text(encoding="utf-8"))


def test_version_matches_package():
    assert load(ADDON / "config.yaml")["version"] == sensorbus_bridge.__version__


def test_every_option_is_translated():
    schema = load(ADDON / "config.yaml")["schema"]
    for language in ("en", "pl"):
        translated = load(ADDON / "translations" / f"{language}.yaml")["configuration"]
        assert set(translated) == set(schema), language
        for key, entry in translated.items():
            assert entry["name"] and entry["description"], (language, key)


def test_defaults_match_agreed_values():
    options = load(ADDON / "config.yaml")["options"]
    assert options["report_interval"] == 10
    assert options["missed_reports"] == 3
    assert options["publish_mode"] == "on_change"
    assert options["publish_max_interval"] == 300
    assert options["baudrate"] == 115200
    assert (options["data_bits"], options["parity"], options["stop_bits"]) == (8, "none", 1)


def test_changelog_has_current_version():
    changelog = (ADDON / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{sensorbus_bridge.__version__}]" in changelog
