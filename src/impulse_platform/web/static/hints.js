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
  strategy:
    "impulse — вход по Impulse LVL / профилям (как #1). " +
    "strong_level — вход у конфлюенса уровней Price Action DGT + SMC Flow (отскок/пробой). " +
    "Без Impulse-профилей / LVL / MAX. Риск — отдельные SL/TP. " +
    "strong_trend_telegram — N закрытых M1 одного цвета (бот #16); фильтры body ratio / wait_opposite / pullback to MA. " +
    "llm_analyst — OpenRouter LLM: ручной анализ / гибрид по HIT другого бота / кнопка в Telegram. Пары не сканирует. " +
    "rdn_* — сценарии RdnScalp: pull / sweep / structure / retest / spoof / density / " +
    "impulse_break / trendline / vol_harvest / knife (настройки в rdn_* полях settings).",
  llm_model:
    "Каталог OpenRouter: название, id и цена USD за 1M токенов (in = prompt, out = completion). " +
    "Нужен IMPULSE_OPENROUTER_API_KEY в .env для анализа; сам список /models доступен без ключа.",
  llm_indicator_ids:
    "Галочками отметьте индикаторы из каталога (tv:smc_flow, RSI, ATR…). " +
    "В LLM уходит компактный снимок, без полных series. Поиск сужает список.",
  llm_hybrid_enabled:
    "Когда вкл и бот Start — при HIT указанного source-бота запускается гибридный LLM-анализ.",
  llm_hybrid_source:
    "Бот первичного анализа: его HIT запускают гибридный LLM. " +
    "Список — все боты платформы, кроме текущего. Пусто = гибрид не к кому привязан.",
  telegram_analyst_llm_enabled:
    "На HIT-алерте этого бота показать inline-кнопку «Доп. анализ нейросетью» (нужен running llm_analyst).",
  telegram_analyst_bot_id:
    "Какой бот со стратегией llm_analyst вызывать с кнопки HIT. " +
    "Список = все llm_analyst в платформе. Пусто = авто (первый running).",
  api_key:
    "Bybit API Key для demo или live. Хранится в MySQL (bots.settings_json → credentials), не в .env. " +
    "Для dry_run можно оставить пустым. Demo-ключ создаётся в режиме Demo Trading; live — на реальном счёте.",
  api_secret:
    "Bybit API Secret (показывается один раз при создании на сайте). Нужен вместе с API Key для подписи private API. " +
    "Не коммитьте и не публикуйте. После смены ключей перезапустите скан бота.",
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
    "Лимит пар только для режима top_n. По умолчанию 300 (RDN). 0 = без лимита после фильтров. Для all_linear не используется.",
  min_turnover24h:
    "Минимальный 24h turnover (USDT). 0 = без фильтра. На all_linear/top_n отсекает тонкие пары.",
  whitelist:
    "Список символов через запятую (BTCUSDT, ETHUSDT). В top_n они принудительно включаются первыми. В manual — это весь universe.",
  blacklist:
    "Символы, которые никогда не сканировать (стейблы, мусорные пары). Например USDCUSDT.",
  stake_usdt:
    "Номинал одной сделки в USDT (до плеча). Итоговый notional ≈ stake × leverage. Начните с малого на demo.",
  starting_balance_usdt:
    "Текущий эмулируемый баланс = старт + ∑PnL закрытых (без MTM открытых; можно минус). " +
    "При сохранении значение воспринимается как желаемый баланс: стартовый депозит " +
    "пересчитывается так, чтобы equity стал введённым числом. Не списывается с Bybit.",
  max_open_trades:
    "Максимум одновременно открытых позиций у этого бота. 0 = без лимита (по умолчанию). " +
    "При значении > 0 новый сигнал на полном слоте игнорируется (см. также occupancy).",
  daily_loss_usdt:
    "Дневной стоп по реализованному PnL за текущие UTC-сутки: при убытке ≥ значения бот " +
    "перестаёт открывать новые входы (kill-switch). 0 = без лимита. " +
    "Для новых ботов разумный старт — 100 USDT.",
  leverage:
    "Плечо isolated на Bybit. Выше плечо = больше риск ликвидации. Для Impulse-скальпа обычно 3–10.",
  sl_percent:
    "Stop-loss в % от цены входа. Ставится на бирже после входа (когда live/demo executor готов).",
  tp_percent:
    "Take-profit в % от цены входа. Вместе с SL задаёт R:R сделки. Выход только по SL/TP (без max hold).",
  taker_fee_rate:
    "Комиссия taker за одну сторону, в процентах. 0.055 = 0.055% (Bybit non-VIP). " +
    "Круг market-вход + market-выход = две стороны. Этой ставкой считаются PnL, безубыток и аналитика.",
  maker_fee_rate:
    "Комиссия maker за одну сторону, в процентах. 0.02 = 0.02%. " +
    "Берётся для post-only входа и для тейка лимиткой, если эти режимы включены.",
  sl_to_be_mode:
    "Политика переноса SL после движения к TP: off / entry / BE / two_step (сначала вход, потом BE+буфер).",
  sl_to_be_trigger:
    "close — перенос только если бар закрылся за BE (меньше ложных теней). wick — достаточно high/low.",
  sl_to_be_buffer_percent:
    "Сдвиг SL в прибыльную сторону от entry/BE на N% (анти-шум/спред). 0.03 ≈ 3 б.п.",
  sl_to_be_activate_pct:
    "Порог активации переноса SL — сколько пути от входа до TP должна пройти цена, прежде чем стоп разрешено двигать в BE/entry.\n" +
    "• Считается по «благоприятному» ценовому экстремуму (wick — high/low) или по close бара, в зависимости от «Триггера переноса»: прогресс = (экстремум − entry) / (TP − entry) × 100%.\n" +
    "• Это дополнительное условие, а не замена пересечения BE: перенос произойдёт только когда цена пересекла уровень BE И прогресс достиг порога.\n" +
    "• Работает по OR с «Активация: мин. R» — достаточно одного из двух порогов; срабатывает тот, что наступит раньше.\n" +
    "• 0 = по этому критерию не ограничивать. Если и «мин. R» = 0, стоп переедет в BE сразу после пересечения BE.\n" +
    "• Больше % — безубыток фиксируется позже: больше места на шум, но и больше риск до лока. Меньше % — защита раньше, но чаще срезаются почти-победители.\n" +
    "• Пример: TP +0.55%, порог 70% → стоп в BE после хода ≈ +0.385%. Для скальпа обычно 50–70.",
  sl_to_be_activate_r:
    "Мин. прогресс в R (1R = |entry−initial SL|). 0 = не требовать. Срабатывает OR с % пути к TP.",
  sl_trail_after_be:
    "После lock SL на entry/BE — вести стоп за ценой (trail).",
  sl_trail_percent:
    "Дистанция трейла % от благоприятного экстремума (high long / low short).",
  scan_workers:
    "Сколько параллельных воркеров обходят пары внутри круга скана (как SSID/шарды в platform). " +
    "1 = по очереди; 8–16 — быстрее на all_linear. HTTP-пул Bybit + feather/WS снижают стоимость круга 2+.",
  config_json:
    "Полный JSON настроек бота (как на platform). При «Сохранить» парсится как база; поля формы выше перекрывают name, mode, keys, risk, universe и Impulse-поля. Невалидный JSON блокирует сохранение.",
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
  scan_interval_sec: "Пауза между кругами скана (секунды).",
  signal_timing: "live — оценка формирующейся свечи; closed — только закрытые бары.",
  eval_prev_candle: "После закрытия бара ещё раз оценить его как prev-хит.",
  live_candle_wick_signals: "Мера импульса по фитилю от open (не по телу close−open).",
  send_all_bar_alerts: "Слать все совпавшие MAX+профили, не только первый paper-хит.",
  occupancy_blocks_paper: "Не открывать новую paper-сделку, пока занят инструмент/бот.",
  occupancy_blocks_alerts: "Не слать алерты при открытой позиции (по scope).",
  occupancy_scope: "instrument — блок только этой пары; bot — любая открытая по боту.",
  min_confidence: "Минимальная confidence 0..1 для алерта/paper (depth→confidence).",
  telegram_enabled: "Отправлять HIT в Telegram всем recipients (основной Chat ID + подписчики).",
  telegram_chat_id:
    "Основной chat id (человек или группа). Алерты также уходят подписчикам из списка / Discover.",
  telegram_auto_subscribe:
    "Вкл (по умолчанию): Discover/новые чаты после /start добавляются в подписчики. Выкл: только уже сохранённые id.",
  telegram_subscribers:
    "Дополнительные получатели рассылки. По одному chat id на строку (или через запятую). Можно править вручную.",
  profiles:
    "Каждый профиль — отдельный порог импульса (как на platform). On включает профиль; LVL требует касание уровня; " +
    "Свечей (N) — длина одноцветной серии 1–8; Множитель — порог суммы тел этой серии к trim-mean.",
  rdn_common_min_turnover:
    "Минимальный 24h turnover USDT для монет «в игре» (INP). 0 = не резать. Типично 5–20M.",
  rdn_common_min_change:
    "Мин. |изменение| 24h % — отсекает «мёртвые» пары без движения.",
  rdn_common_phase_pause:
    "Фаза рынка без пробоев: не торговать breakout-сценарии (pull / impulse_break), пока флаг включён.",
};

window.impulseHint = function impulseHint(key) {
  return window.IMPULSE_FIELD_HINTS[key] || "";
};
