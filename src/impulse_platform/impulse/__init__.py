"""Impulse LVL signal core — порт логики из platform (PHP + docs_need_release/1min)."""

from impulse_platform.impulse.config import default_impulse_config, merge_impulse_config
from impulse_platform.impulse.evaluator import find_all_signals, trimmed_mean_from_bodies
from impulse_platform.impulse.strategy import analyze_bar, analyze_symbol, side_from_impulse_color

__all__ = [
    "analyze_bar",
    "analyze_symbol",
    "default_impulse_config",
    "find_all_signals",
    "merge_impulse_config",
    "side_from_impulse_color",
    "trimmed_mean_from_bodies",
]
