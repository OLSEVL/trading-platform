"""Импорт конфига Impulse-бота из старого Laravel platform.

Читает MySQL platform через `php` + Eloquent (уже настроен .env),
мапит общие поля в BotSettings / settings.impulse.
PO-специфику (expiry, payout, telegram, OTC) пропускаем.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from impulse_platform.domain import BotSettings, EntrySideMode
from impulse_platform.impulse.config import merge_impulse_config

PLATFORM_ROOT = Path("/home/o/platform")

# Ключи Impulse, которые переносим в settings.impulse (алгоритм / LVL / MAX / профили).
IMPULSE_KEYS = {
    "count",
    "timeframe_sec",
    "history_period",
    "trim_low_count",
    "trim_high_count",
    "max_percent_default",
    "max_percent_series",
    "max_only_longest",
    "overlay_forming_htf",
    "eval_prev_candle",
    "signal_timing",
    "live_candle_wick_signals",
    "send_all_bar_alerts",
    "occupancy_blocks_alerts",
    "occupancy_blocks_paper",
    "occupancy_scope",
    "paper_prefer_live",
    "scan_interval_sec",
    "min_confidence",
    "level_settings",
    "m1_take",
    "m5_take",
    "m15_take",
    "m30_take",
    "profiles",
    "version",
    "lvl_filter",
    "max_enabled",
    "entry_side_mode",
    # Telegram multi-recipients (как на platform)
    "telegram_enabled",
    "telegram_bot_token",
    "telegram_chat_id",
    "telegram_subscribers",
    "telegram_auto_subscribe",
    "telegram_send_chart",
    "telegram_chart_candles",
}


def _run_platform_php(code: str) -> Any:
    """Выполнить PHP в контексте Laravel platform, вернуть JSON-результат."""
    if not (PLATFORM_ROOT / "artisan").is_file():
        raise RuntimeError(f"platform не найден: {PLATFORM_ROOT}")
    script = f"""
require "vendor/autoload.php";
$app = require "bootstrap/app.php";
$app->make(Illuminate\\Contracts\\Console\\Kernel::class)->bootstrap();
{code}
"""
    proc = subprocess.run(
        ["php", "-r", script],
        cwd=str(PLATFORM_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
        raise RuntimeError(f"platform php failed: {err[:500]}")
    out = (proc.stdout or "").strip()
    if not out:
        raise RuntimeError("platform php: пустой ответ")
    return json.loads(out)


def list_platform_impulse_bots() -> list[dict[str, Any]]:
    """Список Impulse-ботов platform (id, name, type, краткие флаги)."""
    code = r"""
$rows = Illuminate\Support\Facades\DB::table('bots')
    ->select('id','name','type','config')
    ->whereIn('type', ['impulse_lvl_1min','impulse_lvl_s15'])
    ->orderBy('id')
    ->get();
$out = [];
foreach ($rows as $r) {
    $cfg = json_decode($r->config ?? '{}', true) ?: [];
    $out[] = [
        'id' => (int)$r->id,
        'name' => (string)$r->name,
        'type' => (string)$r->type,
        'entry_side_mode' => (string)($cfg['entry_side_mode'] ?? 'continuation'),
        'lvl_filter' => (bool)($cfg['lvl_filter'] ?? true),
        'max_enabled' => (bool)($cfg['max_enabled'] ?? true),
        'scan_workers' => (int)($cfg['scan_workers'] ?? 4),
        'profiles' => count($cfg['profiles'] ?? []),
    ];
}
echo json_encode($out, JSON_UNESCAPED_UNICODE);
"""
    data = _run_platform_php(code)
    if not isinstance(data, list):
        raise RuntimeError("unexpected list response")
    return data


def fetch_platform_bot_config(platform_bot_id: int) -> dict[str, Any]:
    """Полный config JSON бота platform по id."""
    code = f"""
$r = Illuminate\\Support\\Facades\\DB::table('bots')->where('id', {int(platform_bot_id)})->first();
if (!$r) {{ echo json_encode(['error'=>'not_found']); exit; }}
$cfg = json_decode($r->config ?? '{{}}', true) ?: [];
echo json_encode([
  'id' => (int)$r->id,
  'name' => (string)$r->name,
  'type' => (string)$r->type,
  'config' => $cfg,
], JSON_UNESCAPED_UNICODE);
"""
    data = _run_platform_php(code)
    if isinstance(data, dict) and data.get("error") == "not_found":
        raise KeyError(f"platform bot {platform_bot_id} not found")
    return data


def extract_impulse_dict(platform_config: dict[str, Any]) -> dict[str, Any]:
    """Вырезать алгоритм Impulse; нормализовать через merge_impulse_config."""
    raw = {k: platform_config[k] for k in IMPULSE_KEYS if k in platform_config}
    # Профили: candle_count+multiplier или candle_multipliers — оба читает profile_multipliers().
    return merge_impulse_config(raw)


def apply_platform_config_to_settings(
    current: BotSettings,
    platform_config: dict[str, Any],
    *,
    name: str | None = None,
) -> BotSettings:
    """
    Слить platform config в текущие BotSettings.
    Обновляет entry/lvl/max/workers + settings.impulse; риск/universe не трогает.
    """
    data = current.model_dump()
    if name:
        data["name"] = name

    if "entry_side_mode" in platform_config:
        try:
            data["entry_side_mode"] = EntrySideMode(str(platform_config["entry_side_mode"]))
        except ValueError:
            pass
    if "lvl_filter" in platform_config:
        data["lvl_filter"] = bool(platform_config["lvl_filter"])
    if "max_enabled" in platform_config:
        data["max_enabled"] = bool(platform_config["max_enabled"])
    if "scan_workers" in platform_config:
        data["scan_workers"] = max(1, min(12, int(platform_config["scan_workers"])))
    if "continuous_scan" in platform_config:
        data["continuous_scan"] = bool(platform_config["continuous_scan"])

    # timeframe_sec → Bybit interval string
    tf_sec = int(platform_config.get("timeframe_sec") or 60)
    if tf_sec == 15:
        data["timeframe"] = "1"  # на Bybit нет S15 public kline как у PO; сигнал на 1m
    elif tf_sec >= 60:
        minutes = max(1, tf_sec // 60)
        data["timeframe"] = str(minutes)

    data["impulse"] = extract_impulse_dict(platform_config)
    return BotSettings.model_validate(data)


def apply_raw_impulse_json(
    current: BotSettings,
    payload: dict[str, Any],
) -> BotSettings:
    """
    Импорт из произвольного JSON:
    - либо {config: {...}} как у platform dump,
    - либо сразу объект конфига Impulse.
    """
    if "config" in payload and isinstance(payload["config"], dict):
        cfg = payload["config"]
        name = str(payload.get("name") or "") or None
    else:
        cfg = payload
        name = None
    return apply_platform_config_to_settings(current, cfg, name=name)
