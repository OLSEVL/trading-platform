"""Доменные типы платформы: бот, режимы исполнения, сигналы, свечи.

Не привязаны к PHP/Laravel platform и не к Pocket Options CALL/PUT —
для Bybit side мапится в long/short.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field, TypeAdapter, field_validator

from impulse_platform.rdn_types import (
    RdnCommonSettings,
    RdnDensitySettings,
    RdnDensitySignal,
    RdnImpulseBreakSettings,
    RdnImpulseBreakSignal,
    RdnKnifeSettings,
    RdnKnifeSignal,
    RdnPullSettings,
    RdnPullSignal,
    RdnRetestSettings,
    RdnRetestSignal,
    RdnSpoofSettings,
    RdnSpoofSignal,
    RdnStructureSettings,
    RdnStructureSignal,
    RdnSweepSettings,
    RdnSweepSignal,
    RdnTrendlineSettings,
    RdnTrendlineSignal,
    RdnVolHarvestSettings,
    RdnVolHarvestSignal,
)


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


# Все strategy-id бота (сканер / UI / settings_json)
BotStrategyId = Literal[
    "impulse",
    "strong_level",
    "strong_trend_telegram",
    # Гибридный / ручной LLM-аналитик (OpenRouter). Не сканирует пары сам —
    # анализ по запросу API / Telegram-кнопке / сигналу source-бота.
    "llm_analyst",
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
]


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

    # Discriminator для BotSignal union (старые JSON без поля → impulse)
    signal_type: Literal["impulse"] = "impulse"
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
    # Опционально для executor (Rdn/новые стратегии пишут явно)
    sl: float | None = None
    tp: float | None = None


# Расширенный тип сигнала: Impulse + все RdnScalp-сценарии
BotSignal = Annotated[
    Union[
        ImpulseSignal,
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
    ],
    Field(discriminator="signal_type"),
]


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
    # pnl_usdt — НЕТТО (за вычетом комиссии за круг). gross_pnl_usdt / fee_usdt
    # хранят разложение. У исторических строк fee_usdt=NULL, pnl_usdt=gross.
    pnl_usdt: float | None = None
    gross_pnl_usdt: float | None = None
    fee_usdt: float | None = None
    # Ставка комиссии на сторону входа (maker/taker), фактически применённая.
    entry_fee_rate: float | None = None
    entry_ts: int = 0
    # exit_ts — wall-clock время закрытия (та же ось, что entry_ts). exit_bar_time —
    # время бара, на котором сработал выход (для графика/оверлея). Раньше exit_ts
    # хранил время бара и был < entry_ts у части сделок.
    exit_ts: int | None = None
    exit_bar_time: int | None = None
    entry_bar_time: int = 0
    exit_reason: str | None = None  # sl | tp | manual (legacy max_hold в старых рядах игнорируем)
    strategy_id: str = ""
    signal_label: str = ""
    exchange_order_id: str | None = None
    # Защита SL: 0=нет, 1=на entry, 2=на BE(+буфер) / финальный lock.
    sl_be_step: int = 0
    # True когда финальный lock (breakeven/entry) или оба шага two_step готовы.
    sl_be_moved: bool = False
    sl_be_moved_ts: int | None = None
    # Начальный SL при открытии — для порога в R (не меняем при переносе).
    initial_sl: float | None = None
    # Экстремум для трейла после lock (high long / low short).
    sl_trail_extreme: float | None = None


class BotRiskSettings(BaseModel):
    """Риск: только SL/TP по цене. Принудительного max_hold больше нет."""

    # Старые settings_json могли содержать max_hold_bars — молча отбрасываем.
    model_config = {"extra": "ignore"}

    # Дефолты под RDN-скальп: маленький стейк, плечо 10, без лимита open/daily loss.
    stake_usdt: float = 1.0
    # Эмулируемый депозит бота (paper/demo): equity = start + ∑closed PnL (+ open MTM).
    starting_balance_usdt: float = 100.0
    # 0 = без лимита на число одновременных позиций (см. PaperEngine / backtest).
    max_open_trades: int = 0
    # 0 = без дневного лимита убытка.
    daily_loss_usdt: float = 0.0
    leverage: int = 10
    sl_percent: float = 0.2
    tp_percent: float = 0.55
    # Перенос SL: off | entry | breakeven | two_step (entry→BE).
    sl_to_be_mode: Literal["off", "entry", "breakeven", "two_step"] = "breakeven"
    # wick = high/low; close = только закрытие бара за уровнем.
    sl_to_be_trigger: Literal["wick", "close"] = "close"
    # Буфер % в прибыльную сторону от entry/BE (анти-шум).
    sl_to_be_buffer_percent: float = 0.03
    # Мин. %% пути к TP для активации (0 = не требовать).
    sl_to_be_activate_pct: float = 30.0
    # Мин. R от начального SL (0 = не требовать). Срабатывает OR с activate_pct.
    sl_to_be_activate_r: float = 0.0
    # После lock — трейлить SL за ценой.
    sl_trail_after_be: bool = False
    # Дистанция трейла % от благоприятного экстремума.
    sl_trail_percent: float = 0.2
    # Taker fee для расчёта BE (Bybit non-VIP 0.055%).
    taker_fee_rate: float = 0.00055
    # Maker fee для лимитных (post-only) входов/выходов (Bybit non-VIP 0.02%).
    maker_fee_rate: float = 0.0002
    # Вход лимиткой post-only (maker). Не залилось за таймаут → фолбэк в market.
    maker_entry: bool = False
    # TP выходит лимиткой (maker) вместо market.
    maker_exit_tp: bool = False


class BotUniverseSettings(BaseModel):
    # По умолчанию — весь linear USDT; top_n используется только в mode=top_n.
    # RDN-боты обычно работают в top_n=300 (см. apply при сохранении / миграции).
    mode: UniverseMode = UniverseMode.ALL_LINEAR
    top_n: int = 300  # только для mode=top_n; 0 = без лимита после фильтров
    min_turnover24h: float = 0.0  # 0 = без фильтра оборота
    whitelist: list[str] = Field(default_factory=list)
    blacklist: list[str] = Field(default_factory=lambda: ["USDCUSDT", "USDEUSDT"])


class LlmAnalystSettings(BaseModel):
    """Настройки гибридного LLM-аналитика (strategy=llm_analyst).

    Адаптация Chart Analyst со старой platform под Bybit long/short.
    analyst_smc_flow_enabled намеренно нет: индикаторы подмешиваются списком
    indicator_ids (tv:smc_flow и любые из каталога).
    """

    model_config = {"extra": "ignore"}

    # OpenRouter model id (как на старом #15: openai/gpt-5.4-nano)
    model: str = "openai/gpt-5.4-nano"
    temperature: float = 0.2
    max_tokens: int = 1600
    # Таймаут HTTP chat/completions (сек)
    timeout_sec: int = 120
    # Пусто → дефолтный промпт из llm_analyst.prompts
    system_prompt: str = ""
    # Краткий вердикт (4 строки) vs развёрнутый разбор
    short_prompt_mode: bool = True
    # Просить блок ```chart_levels``` (PNG + оверлей UI). В кратком режиме
    # дописывается секция к промпту; в полном — входит в default_system_prompt.
    include_chart_levels: bool = True
    # PNG-свечи в Telegram-ответе (как на старой platform)
    telegram_send_chart: bool = True
    mtf_enabled: bool = True
    # Сколько закрытых баров уходит в LLM по каждому ТФ
    m1_take: int = 120
    m5_take: int = 96
    m15_take: int = 64
    h1_take: int = 48
    # ids из /api/market/indicators/catalog (tv:smc_flow, include:rsi, …)
    indicator_ids: list[str] = Field(default_factory=list)
    # Вопрос по умолчанию для кнопки Telegram / API
    user_question_default: str = (
        "напиши ответ кратко, посчитай процент вероятности успеха анализа"
    )
    # --- Гибрид: сигнал другого бота → этот аналитик ---
    hybrid_enabled: bool = False
    # id source-бота (8-символьный uuid префикс). Пусто = гибрид ждёт явный id.
    hybrid_source_bot_id: str = ""
    hybrid_trigger: Literal["on_signal"] = "on_signal"
    # always | agree_source | long_short_only — фильтр публикации ответа
    hybrid_publish: Literal["always", "agree_source", "long_short_only"] = "always"
    # Inline-кнопка «Доп. анализ» под ответом аналитика / гибрида
    telegram_llm_button_enabled: bool = True
    # После выбора пары в Telegram сразу анализ (без шага «ваш вопрос?»)
    telegram_skip_user_question: bool = False
    # Сколько пар показывать в inline-меню (/start, /menu). all_linear режется до этого.
    # При непустом universe.whitelist меню = whitelist (menu_top_n только как потолок).
    menu_top_n: int = 60
    # Писать строки в bot_llm_logs (история запросов OpenRouter)
    llm_logs_enabled: bool = True


class BotCredentials(BaseModel):
    """Ключи Bybit. Demo и live — разные пары (api-demo vs api.bybit.com).

    api_key/api_secret — legacy fallback, если demo_/live_ не заданы.
    """

    api_key: str = ""
    api_secret: str = ""
    demo_api_key: str = ""
    demo_api_secret: str = ""
    live_api_key: str = ""
    live_api_secret: str = ""

    def for_mode(self, mode: "TradingMode") -> tuple[str, str]:
        """Пара (key, secret) под выбранный режим исполнения."""
        if mode == TradingMode.DEMO:
            return (
                (self.demo_api_key or self.api_key or "").strip(),
                (self.demo_api_secret or self.api_secret or "").strip(),
            )
        if mode == TradingMode.LIVE:
            return (
                (self.live_api_key or self.api_key or "").strip(),
                (self.live_api_secret or self.api_secret or "").strip(),
            )
        return ("", "")


class BotSettings(BaseModel):
    """Полные настройки бота (хранятся в MySQL bots.settings_json)."""

    name: str = "Impulse Bybit"
    trading_mode: TradingMode = TradingMode.DRY_RUN
    entry_side_mode: EntrySideMode = EntrySideMode.CONTINUATION
    # impulse | strong_level | strong_trend_telegram | rdn_* (см. BotStrategyId / rdn_types)
    strategy: BotStrategyId = "impulse"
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
    # Параметры Strong Level (entry_mode, min_level_strength, …)
    strong_level: dict[str, Any] = Field(default_factory=dict)
    # Параметры Strong Trend Telegram (streak_len, body ratio, pullback, …)
    strong_trend_telegram: dict[str, Any] = Field(default_factory=dict)
    # LLM-аналитик (OpenRouter): самостоятельный / гибрид / Telegram-кнопка
    llm_analyst: LlmAnalystSettings = Field(default_factory=LlmAnalystSettings)
    # ---- RdnScalp: общий INP-фильтр + настройки каждого сценария ----
    rdn_common: RdnCommonSettings = Field(default_factory=RdnCommonSettings)
    rdn_pull: RdnPullSettings = Field(default_factory=RdnPullSettings)
    rdn_sweep: RdnSweepSettings = Field(default_factory=RdnSweepSettings)
    rdn_structure: RdnStructureSettings = Field(default_factory=RdnStructureSettings)
    rdn_retest: RdnRetestSettings = Field(default_factory=RdnRetestSettings)
    rdn_spoof: RdnSpoofSettings = Field(default_factory=RdnSpoofSettings)
    rdn_density: RdnDensitySettings = Field(default_factory=RdnDensitySettings)
    rdn_impulse_break: RdnImpulseBreakSettings = Field(default_factory=RdnImpulseBreakSettings)
    rdn_trendline: RdnTrendlineSettings = Field(default_factory=RdnTrendlineSettings)
    rdn_vol_harvest: RdnVolHarvestSettings = Field(default_factory=RdnVolHarvestSettings)
    rdn_knife: RdnKnifeSettings = Field(default_factory=RdnKnifeSettings)


class BotRecord(BaseModel):
    id: str
    settings: BotSettings
    status: Literal["stopped", "running", "error"] = "stopped"
    selected_symbol: str | None = None
    last_error: str | None = None
    scanned_symbols: list[str] = Field(default_factory=list)
    # Impulse + RdnScalp (discriminator signal_type)
    recent_signals: list[BotSignal] = Field(default_factory=list)

    @field_validator("recent_signals", mode="before")
    @classmethod
    def _legacy_impulse_signal_type(cls, value: Any) -> Any:
        """Старые payload без signal_type считаем Impulse."""
        if not isinstance(value, list):
            return value
        fixed: list[Any] = []
        for item in value:
            if isinstance(item, dict) and "signal_type" not in item:
                item = {**item, "signal_type": "impulse"}
            fixed.append(item)
        return fixed


# Парсер одного сигнала из JSON/dict (signals table, WS, тесты)
bot_signal_adapter: TypeAdapter[Any] = TypeAdapter(BotSignal)


def parse_bot_signal(data: dict[str, Any] | str | bytes) -> Any:
    """Валидировать Impulse или Rdn-сигнал; без signal_type → impulse."""
    if isinstance(data, (str, bytes)):
        return bot_signal_adapter.validate_json(data)
    if isinstance(data, dict) and "signal_type" not in data:
        data = {**data, "signal_type": "impulse"}
    return bot_signal_adapter.validate_python(data)
