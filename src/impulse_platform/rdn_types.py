"""RdnScalp: типизированные настройки и сигналы по системам автора.

Каждый сценарий — отдельная Settings-модель + Signal с discriminator `signal_type`.
Общий каркас исполнения (side / close / sl / tp) — в BotSignalBase (domain.py).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


# ---- Общие фильтры INP (монеты в игре) ----


class RdnCommonSettings(BaseModel):
    """Фильтр вселенной для всех Rdn-сценариев."""

    model_config = {"extra": "ignore"}

    # Минимальный 24h turnover USDT (0 = не резать)
    min_turnover24h: float = 5_000_000.0
    # Мин. |изменение| 24h % для «в игре»
    min_change24h_pct: float = 3.0
    # Только USDT-linear perpetual
    linear_usdt_only: bool = True
    # Пауза, если «пробои умерли» (ручной/авто флаг фазы)
    phase_pause_breakouts: bool = False


# ---- Настройки по системам (ANALYSIS.md §9 + ножи) ----


class RdnPullSettings(BaseModel):
    """1. Пробой «на потянуть» — вход чуть до сильного хая/лоя."""

    model_config = {"extra": "ignore"}

    # ТФ уровня (минуты Bybit)
    level_tf: str = "15"
    # Отступ входа до уровня, % цены
    pre_break_pct: float = 0.05
    # Фиксация двумя волнами
    two_wave_exit: bool = True
    # Доля объёма на 1-й волне (0..1)
    wave1_fraction: float = 0.5
    # Стоп: откат за образующий уровень, %
    cancel_retrace_pct: float = 0.25
    prefer_majors: bool = True  # BTC/ETH/BNB/XRP…


class RdnSweepSettings(BaseModel):
    """2. Набор через заколы — прокол → откуп → закрепление."""

    model_config = {"extra": "ignore"}

    sweep_tf: str = "1"
    # Мин. глубина прокола за локальный экстремум, %
    pierce_pct: float = 0.08
    # Секунды на откуп после прокола
    reclaim_timeout_sec: int = 90
    # Требовать закрытие за зоной (позитивное закрепление)
    require_close_beyond: bool = True
    stop_beyond_extreme_pct: float = 0.05


class RdnStructureSettings(BaseModel):
    """3. Набор через слом структуры коррекции."""

    model_config = {"extra": "ignore"}

    structure_tf: str = "5"
    # Минимум свечей коррекции до слома
    min_correction_bars: int = 3
    stop_beyond_impulse_pct: float = 0.1
    # Фиксировать у сопротивления, хвост %
    leave_runner_pct: float = 0.2


class RdnRetestSettings(BaseModel):
    """4. Ретест сильной инициативы (зеркалка зоны вылета)."""

    model_config = {"extra": "ignore"}

    zone_tf: str = "15"
    # Мин. сила импульса, создавшего зону (тело / ATR)
    min_impulse_body_atr: float = 1.5
    # Макс. возраст зоны, часов
    max_zone_age_hours: float = 72.0
    touch_tolerance_pct: float = 0.08


class RdnSpoofSettings(BaseModel):
    """5. Спуферы / алгоритм — переставляемые плотности в стакане."""

    model_config = {"extra": "ignore"}

    # Мин. размер плотности vs медиана топ-N, множитель
    wall_vs_median_mult: float = 8.0
    # Сколько перестановок считать подтверждением
    min_reposts: int = 2
    confirm_window_ms: int = 1500
    # Не входить в момент появления — ждать confirm
    enter_on_confirm_only: bool = True
    book_depth: int = 50


class RdnDensitySettings(BaseModel):
    """6. Отскок от плотности / завал в стакане."""

    model_config = {"extra": "ignore"}

    wall_vs_median_mult: float = 10.0
    # Дисконт от стены, % (не впритык)
    discount_pct: float = 0.04
    stop_beyond_wall_pct: float = 0.06
    # Выход, если стену агрессивно разъедают (доля size)
    eat_exit_ratio: float = 0.45
    book_depth: int = 50


class RdnImpulseBreakSettings(BaseModel):
    """7. Пробой на импульс — снос локального уровня за 2–3 сек."""

    model_config = {"extra": "ignore"}

    level_tf: str = "1"
    pre_break_pct: float = 0.03
    # Окно удержания импульса, сек
    burst_window_sec: float = 3.0
    # Выход на затухании ленты
    exit_on_tape_fade: bool = True
    min_turnover24h: float = 200_000_000.0


class RdnTrendlineSettings(BaseModel):
    """8. Наклонки — каскад касаний по тренду."""

    model_config = {"extra": "ignore"}

    tf: str = "5"
    min_touches: int = 3
    # Торговать только по тренду наклонки
    with_trend_only: bool = True
    stop_beyond_impulse_pct: float = 0.12


class RdnVolHarvestSettings(BaseModel):
    """9. Сбор волатильности — те же паттерны на 5с–15с."""

    model_config = {"extra": "ignore"}

    # Секунды бара (не Bybit minute interval)
    micro_tf_sec: int = 15
    # Какие под-сценарии включены
    enable_break: bool = True
    enable_retest: bool = True
    enable_trendline: bool = True
    enable_structure: bool = True
    # Меньший stake vs базового risk.stake_usdt
    stake_scale: float = 0.35
    max_trades_per_hour: int = 30


class RdnKnifeSettings(BaseModel):
    """Ловля ножей — контртренд после пампа/дампа (высокий риск)."""

    model_config = {"extra": "ignore"}

    min_move24h_pct: float = 25.0
    # Точка остановки должна быть видна в стакане
    require_book_stall: bool = True
    wall_vs_median_mult: float = 12.0
    leverage_cap: int = 3
    stake_scale: float = 0.25
    # Не догонять памп вслепую
    no_chase: bool = True


# ---- Сигналы (discriminator = signal_type) ----


class RdnPullSignal(BaseModel):
    signal_type: Literal["rdn_pull"] = "rdn_pull"
    symbol: str
    strategy_id: str = "rdn_pull"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "🎯"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "pull_break"
    sl: float | None = None
    tp: float | None = None
    level_price: float = 0.0
    pre_break_pct: float = 0.0
    wave: Literal["1", "2", ""] = ""


class RdnSweepSignal(BaseModel):
    signal_type: Literal["rdn_sweep"] = "rdn_sweep"
    symbol: str
    strategy_id: str = "rdn_sweep"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "🧹"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "sweep"
    sl: float | None = None
    tp: float | None = None
    pierce_price: float = 0.0
    reclaim_ts: int = 0
    extreme_price: float = 0.0


class RdnStructureSignal(BaseModel):
    signal_type: Literal["rdn_structure"] = "rdn_structure"
    symbol: str
    strategy_id: str = "rdn_structure"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "📐"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "structure_break"
    sl: float | None = None
    tp: float | None = None
    broken_level: float = 0.0
    impulse_bar_time: int = 0


class RdnRetestSignal(BaseModel):
    signal_type: Literal["rdn_retest"] = "rdn_retest"
    symbol: str
    strategy_id: str = "rdn_retest"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "🔁"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "retest"
    sl: float | None = None
    tp: float | None = None
    zone_low: float = 0.0
    zone_high: float = 0.0
    zone_age_hours: float = 0.0


class RdnSpoofSignal(BaseModel):
    signal_type: Literal["rdn_spoof"] = "rdn_spoof"
    symbol: str
    strategy_id: str = "rdn_spoof"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "👻"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "spoof"
    sl: float | None = None
    tp: float | None = None
    wall_price: float = 0.0
    wall_size: float = 0.0
    book_side: Literal["bid", "ask", ""] = ""
    repost_count: int = 0
    confirm_ms: int = 0


class RdnDensitySignal(BaseModel):
    signal_type: Literal["rdn_density"] = "rdn_density"
    symbol: str
    strategy_id: str = "rdn_density"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "🧱"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "density"
    sl: float | None = None
    tp: float | None = None
    wall_price: float = 0.0
    wall_size: float = 0.0
    discount_pct: float = 0.0
    book_side: Literal["bid", "ask", ""] = ""


class RdnImpulseBreakSignal(BaseModel):
    signal_type: Literal["rdn_impulse_break"] = "rdn_impulse_break"
    symbol: str
    strategy_id: str = "rdn_impulse_break"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "⚡"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "impulse_break"
    sl: float | None = None
    tp: float | None = None
    level_price: float = 0.0
    burst_sec: float = 0.0


class RdnTrendlineSignal(BaseModel):
    signal_type: Literal["rdn_trendline"] = "rdn_trendline"
    symbol: str
    strategy_id: str = "rdn_trendline"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "📈"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "trendline"
    sl: float | None = None
    tp: float | None = None
    touch_count: int = 0
    line_slope: float = 0.0
    target_price: float = 0.0


class RdnVolHarvestSignal(BaseModel):
    signal_type: Literal["rdn_vol_harvest"] = "rdn_vol_harvest"
    symbol: str
    strategy_id: str = "rdn_vol_harvest"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "🌪"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "vol_harvest"
    sl: float | None = None
    tp: float | None = None
    micro_tf_sec: int = 15
    # Какой под-паттерн сработал
    sub_pattern: Literal["break", "retest", "trendline", "structure", ""] = ""


class RdnKnifeSignal(BaseModel):
    signal_type: Literal["rdn_knife"] = "rdn_knife"
    symbol: str
    strategy_id: str = "rdn_knife"
    side: Literal["long", "short"]
    close: float
    signal_timestamp: int
    label: str = ""
    emoji: str = "🔪"
    confidence: float = 0.0
    depth: float = 0.0
    is_prev: bool = False
    entry_regime: str = "knife"
    sl: float | None = None
    tp: float | None = None
    move24h_pct: float = 0.0
    stall_price: float = 0.0
    wall_size: float = 0.0


# Имена strategy Literal (для BotSettings и UI)
RDN_STRATEGY_IDS: tuple[str, ...] = (
    "rdn_pull",
    "rdn_sweep",
    "rdn_structure",
    "rdn_retest",
    "rdn_spoof",
    "rdn_density",
    "rdn_impulse_break",
    "rdn_trendline",
    "rdn_vol_harvest",
    "rdn_knife",
)

RDN_SIGNAL_MODELS: tuple[type[BaseModel], ...] = (
    RdnPullSignal,
    RdnSweepSignal,
    RdnStructureSignal,
    RdnRetestSignal,
    RdnSpoofSignal,
    RdnDensitySignal,
    RdnImpulseBreakSignal,
    RdnTrendlineSignal,
    RdnVolHarvestSignal,
    RdnKnifeSignal,
)
