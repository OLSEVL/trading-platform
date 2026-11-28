"""Нормализация общих настроек платформы."""

from impulse_platform.prefs import normalize_platform_settings


def test_default_thirty_days():
    p = normalize_platform_settings(None)
    assert p["history_days"] == 30
    assert p["archive_maxlen"] == 30 * 1440


def test_clamp_history_days():
    assert normalize_platform_settings({"history_days": 0})["history_days"] == 1
    assert normalize_platform_settings({"history_days": 999})["history_days"] == 90
    assert normalize_platform_settings({"history_days": "7"})["history_days"] == 7
