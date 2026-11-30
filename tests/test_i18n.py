"""Language selection with fallback to English (SPEC 4.4)."""

from __future__ import annotations

from sensorbus_bridge.i18n import localize

NAME = {"en": "Dew point", "pl": "Punkt rosy", "pt-BR": "Ponto de orvalho"}


def test_plain_text_is_returned_as_is():
    assert localize("DIY", "pl") == "DIY"


def test_exact_language():
    assert localize(NAME, "pl") == "Punkt rosy"


def test_fallback_to_english():
    assert localize(NAME, "de") == "Dew point"
    assert localize(NAME, None) == "Dew point"


def test_regional_variants():
    assert localize(NAME, "pt-BR") == "Ponto de orvalho"
    assert localize(NAME, "pt_BR") == "Ponto de orvalho"
    assert localize({"en": "x", "pl": "y"}, "pl-PL") == "y"
    assert localize({"en": "x", "zh-Hans": "z"}, "zh-hans") == "z"
