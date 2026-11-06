/**
 * Подсказки к полям настроек (аналог SettingsFieldHints из platform).
 * Текст показывается под каждым контролом на странице бота.
 */
window.IMPULSE_FIELD_HINTS = {
  name: "Отображаемое имя бота в списке. На торговлю не влияет.",
  trading_mode:
    "dry_run — ордера только в локальном симуляторе, ключи Bybit не нужны. " +
    "demo — Bybit Demo Trading (ключ создаётся в режиме Demo, endpoint api-demo.bybit.com), цены как на mainnet, деньги виртуальные. " +
    "live — реальный счёт и реальные ордера. Ключи demo и live разные и не взаимозаменяемы.",
  entry_side_mode:
    "continuation (по умолчанию) — торговать в сторону импульса: зелёная свеча → long, красная → short. " +
    "bounce — отбой от LVL против импульса: зелёная у сопротивления → short, красная у поддержки → long. " +
    "Сам LVL-фильтр от режима не меняется.",
  lvl_filter:
    "Требовать касание swing-зоны LVL (high импульса ↔ сопротивление, low ↔ поддержка) на M1/M5/M15/M30. " +
    "Выкл. — сигналы только по импульсу/MAX/профилям, без проверки уровня (как structure_no_lvl).",
  max_enabled:
    "Включить блок MAX: сумма тел одноцветной серии сравнивается с историческим максимумом таких блоков. " +
    "Пороги по умолчанию: длина 1 → 110%, длина 2 → 130%, иначе 120%. Обычно берётся только самая длинная серия.",
  universe_mode:
    "all_linear — все Bybit USDT perpetual (linear), минус blacklist. " +
    "top_n — N самых оборотных после фильтров. " +
    "manual — только whitelist. manual_plus_filters — whitelist с учётом оборота.",
  top_n:
    "Лимит пар только для режима top_n. 0 = без лимита после фильтров. Для all_linear не используется.",
  min_turnover24h:
    "Минимальный 24h turnover (USDT). 0 = без фильтра. На all_linear/top_n отсекает тонкие пары.",
  whitelist:
    "Список символов через запятую (BTCUSDT, ETHUSDT). В top_n они принудительно включаются первыми. В manual — это весь universe.",
  blacklist:
    "Символы, которые никогда не сканировать (стейблы, мусорные пары). Например USDCUSDT.",
  stake_usdt:
    "Номинал одной сделки в USDT (до плеча). Итоговый notional ≈ stake × leverage. Начните с малого на demo.",
  max_open_trades:
    "Максимум одновременно открытых позиций у этого бота. Новый сигнал при полном слоте игнорируется (occupancy по инструменту).",
  daily_loss_usdt:
    "Дневной стоп: при суммарном убытке за день ≥ значения бот останавливает новые входы (kill-switch).",
  leverage:
    "Плечо isolated на Bybit. Выше плечо = больше риск ликвидации. Для Impulse-скальпа обычно 3–10.",
  sl_percent:
    "Stop-loss в % от цены входа. Ставится на бирже после входа (когда live/demo executor готов).",
  tp_percent:
    "Take-profit в % от цены входа. Вместе с SL задаёт R:R сделки.",
  max_hold_bars:
    "Принудительный выход через N баров сигнального ТФ (на 1m это N минут). Аналог «экспирации» с Pocket Options, чтобы скальп не зависал.",
  scan_workers:
    "Сколько параллельных воркеров обходят пары внутри круга скана (как SSID/шарды в platform). 1 = по очереди, 4–6 — быстрее на большом universe.",
  import_platform:
    "Список Impulse-ботов из /home/o/platform (MySQL). Обычно #47 Impulse LVL 1min, #49 S15.",
  import_json:
    "Вставьте config бота platform целиком или объект {config, name}. Telegram/OTC/expiry не переносятся.",
  count: "Сколько M1-баров тянуть с Bybit на пару за один скан (как count в platform).",
  history_period: "Окно для trim-mean тел свечей (lookback). Обычно 100.",
  trim_low_count: "Сколько самых маленьких тел отбросить перед средней (низ).",
  trim_high_count: "Сколько самых больших тел отбросить перед средней (верх).",
  max_percent_default: "Порог MAX % для серий длины ≠1 и ≠2 (обычно 120).",
  max_percent_series: "Отдельные пороги MAX для длины серии 1 и 2 свечи.",
  max_only_longest: "Брать только самую длинную одноцветную серию для MAX (как на platform).",
  overlay_forming_htf:
    "Достраивать формирующиеся HTF-бары из M1 для LVL (M5/M15/M30), как overlay_forming_htf.",
  m5_take: "Сколько баров M5 учитывать при LVL/агрегации.",
  m15_take: "Сколько баров M15 учитывать при LVL.",
  m30_take: "Сколько баров M30 учитывать при LVL.",
  profiles:
    "Профили импульса: On — участвует в скане; LVL — требовать уровень для профиля; ×1…×4 — множители тела к trim-mean по длине серии.",
};

window.impulseHint = function impulseHint(key) {
  return window.IMPULSE_FIELD_HINTS[key] || "";
};
