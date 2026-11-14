"""Доменные типы платформы: бот, режимы исполнения, сигналы, свечи.

Не привязаны к PHP/Laravel platform и не к Pocket Options CALL/PUT —
для Bybit side мапится в long/short.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class TradingMode(str, Enum):
    """Режим исполнения бота (выбирается в настройках)."""

    DRY_RUN = "dry_run"  # локальная симуляция, ордера не уходят на Bybit
    DEMO = "demo"  # Bybit Demo Trading (api-demo.bybit.com)
    LIVE = "live"  # реальный mainnet


class EntrySideMode(str, Enum):
    CONTINUATION = "continuation"  # по импульсу: green→long, red→short
    BOUNCE = "bounce"  # отбой: green→short, red→long


class UniverseMode(str, Enum):
    TOP_N = "top_n"
    ALL_LINEAR = "all_linear"  # все USDT-linear с Bybit (минус blacklist / min turnover)
    MANUAL = "manual"
    MANUAL_PLUS_FILTERS = "manual_plus_filters"


class Candle(BaseModel):
    """OHLCV бар. time — unix seconds (открытие бара)."""

    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


class ImpulseSignal(BaseModel):
    """Нормализованный сигнал Impulse для UI / executor."""

    symbol: str
    strategy_id: str
    kind: str  # max | profile
    color: str  # green | red
    side: Literal["long", "short"]
    entry_regime: str
    close: float
    signal_timestamp: int
    value: float = 0.0
    label: str = ""
    emoji: str = ""
    candle_count: int = 0
    lvl_labels: list[str] = Field(default_factory=list)
    lvl_zones: list[dict[str, Any]] = Field(default_factory=list)
    average_body: float = 0.0
    is_prev: bool = False
    depth: float = 0.0
    confidence: float = 0.0


class BotTrade(BaseModel):
    """Сделка (paper / demo / live) — персист в MySQL (таблица trades)."""

    id: str
    bot_id: str
    symbol: str
    side: Literal["long", "short"]
    mode: str = "dry_run"  # dry_run | demo | live
    status: Literal["open", "closed"] = "open"
    qty: float = 0.0
    entry_price: float = 0.0
    exit_price: float | None = None
    sl: float | None = None
    tp: float | None = None
    pnl_usdt: float | None = None
    entry_ts: int = 0
    exit_ts: int | None = None
    entry_bar_time: int = 0
    exit_reason: str | None = None  # sl | tp | max_hold | manual
    strategy_id: str = ""
    signal_label: str = ""
    exchange_order_id: str | None = None


class BotRiskSettings(BaseModel):
    stake_usdt: float = 25.0
    max_open_trades: int = 3
    daily_loss_usdt: float = 100.0
    leverage: int = 5
    sl_percent: float = 0.35
    tp_percent: float = 0.55
    max_hold_bars: int = 5


class BotUniverseSettings(BaseModel):
    # По умолчанию — весь linear USDT (не урезанный top_n=30).
    mode: UniverseMode = UniverseMode.ALL_LINEAR
    top_n: int = 30  # только для mode=top_n; 0 = без лимита после фильтров
    min_turnover24h: float = 0.0  # 0 = без фильтра оборота
    whitelist: list[str] = Field(default_factory=list)
    blacklist: list[str] = Field(default_factory=lambda: ["USDCUSDT", "USDEUSDT"])


class BotCredentials(BaseModel):
    """Ключи Bybit. Для dry_run могут быть пустыми."""

    api_key: str = ""
    api_secret: str = ""


class BotSettings(BaseModel):
    """Полные настройки бота (хранятся в MySQL bots.settings_json)."""

    name: str = "Impulse Bybit"
    trading_mode: TradingMode = TradingMode.DRY_RUN
    entry_side_mode: EntrySideMode = EntrySideMode.CONTINUATION
    timeframe: str = "1"  # Bybit interval minutes for signal TF
    scan_workers: int = 4
    continuous_scan: bool = True
    lvl_filter: bool = True
    max_enabled: bool = True
    credentials: BotCredentials = Field(default_factory=BotCredentials)
    risk: BotRiskSettings = Field(default_factory=BotRiskSettings)
    universe: BotUniverseSettings = Field(default_factory=BotUniverseSettings)
    # Сырой impulse-конфиг (профили, trim, level_settings) — см. impulse.config
    impulse: dict[str, Any] = Field(default_factory=dict)


class BotRecord(BaseModel):
    id: str
    settings: BotSettings
    status: Literal["stopped", "running", "error"] = "stopped"
    selected_symbol: str | None = None
    last_error: str | None = None
    scanned_symbols: list[str] = Field(default_factory=list)
    recent_signals: list[ImpulseSignal] = Field(default_factory=list)
