"""Нормализация общих настроек платформы."""

from impulse_platform.prefs import normalize_platform_settings


def test_default_thirty_days():
    p = normalize_platform_settings(None)
    assert p["history_days"] == 30
    assert p["archive_maxlen"] == 30 * 1440
    assert p["ui_font_size_px"] == 16
    assert p["quotes_show_volume_columns"] is True
    assert p["quotes_sort_column"] == ""
    assert p["quotes_sort_direction"] == "desc"
    assert p["ui_show_orderbook"] is True


def test_clamp_history_days():
    assert normalize_platform_settings({"history_days": 0})["history_days"] == 1
    assert normalize_platform_settings({"history_days": 999})["history_days"] == 90
    assert normalize_platform_settings({"history_days": "7"})["history_days"] == 7


def test_clamp_ui_font_size():
    assert normalize_platform_settings({"ui_font_size_px": 10})["ui_font_size_px"] == 12
    assert normalize_platform_settings({"ui_font_size_px": 99})["ui_font_size_px"] == 22
    assert normalize_platform_settings({"ui_font_size_px": "18"})["ui_font_size_px"] == 18


def test_quotes_prefs():
    assert normalize_platform_settings({"quotes_show_volume_columns": "0"})[
        "quotes_show_volume_columns"
    ] is False
    assert normalize_platform_settings({"quotes_sort_column": "BID"})["quotes_sort_column"] == "bid"
    assert normalize_platform_settings({"quotes_sort_column": "nope"})["quotes_sort_column"] == ""
    assert normalize_platform_settings({"quotes_sort_direction": "ASC"})[
        "quotes_sort_direction"
    ] == "asc"


def test_ui_show_orderbook():
    assert normalize_platform_settings({"ui_show_orderbook": False})["ui_show_orderbook"] is False
    assert normalize_platform_settings({"ui_show_orderbook": "off"})["ui_show_orderbook"] is False
    assert normalize_platform_settings({"ui_show_orderbook": "1"})["ui_show_orderbook"] is True
