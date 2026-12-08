/**
 * Страница «График» (/) — dashboard.js.
 *
 * Слои:
 *  - candleSeries  — свечи OHLC (цвета как Bybit)
 *  - volumeSeries  — гистограмма объёма внизу того же холста
 *  - #chart-ohlc   — тултип O/H/L/C/Vol при crosshair
 *  - handleScroll/Scale — зум колёсиком, пан перетаскиванием
 *  - ImpulseLiveKline — онлайн-обновление текущего бара с Bybit public WS
 *  - ImpulseLiveOrderbook — стакан справа: REST-снимок + WS orderbook.50.{symbol}
 *
 * История: REST /api/market/candles; live: WS kline.{tf}.{symbol}.
 */
(function () {
  let tickers = [];
  let selected = null;
  let chart = null;
  let candleSeries = null; // свечи
  let volumeSeries = null; // объём под свечами
  let historyCount = 0;
  let lastOhlc = null; // запасной тултип, когда курсор не на свече
  let indLayer = null; // OsEngine + TV SMC overlays (chart-indicators.js)
  let drawnFrom = 0; // индекс в полном кэше, с которого лежит LWC (ленивая история влево)
  let loadingMore = false;
  let viewportSuppress = 0; // setData/viewport с кода — не считать user pan
  /** Список ботов для ручной сделки на главной (ордер идёт через /api/bots/{id}/trades/manual). */
  let tradeBots = [];
  let tradeBot = null; // выбранный бот (settings.risk / trading_mode)
  let priceFmt = { precision: 4, minMove: 0.0001 }; // Bybit tickSize текущей пары
  let dashBarTimes = []; // unix баров на холсте — для зоны SL/TP
  let dashTrades = []; // сделки выбранного бота на оверлей

  const $ = (id) => document.getElementById(id);

  async function apiJson(path, opts) {
    const res = await fetch(path, opts);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  // Live WS: дописывает свечу; onBar — ещё и объём.
  const live = window.ImpulseLiveKline.create({
    getSeries: () => candleSeries,
    onBar: (bar) => {
      // Объём с того же WS-бара (зелёный/красный по направлению свечи).
      if (volumeSeries && bar && Number.isFinite(bar.volume)) {
        try {
          volumeSeries.update({
            time: bar.time,
            value: bar.volume,
            color: bar.close >= bar.open ? "rgba(14, 203, 129, 0.45)" : "rgba(246, 70, 93, 0.45)",
          });
        } catch (_) { /* ignore */ }
      }
      lastOhlc = bar;
      if (selected && window.ImpulseChartHistory) {
        window.ImpulseChartHistory.patchBar(selected, $("tf-select").value, bar);
      }
      // Индикаторы следуют за live-свечой (upsert + throttle / confirm)
      if (
        indLayer &&
        indLayer.getActive &&
        indLayer.getActive().length &&
        (!indLayer.isVisible || indLayer.isVisible())
      ) {
        indLayer.onLiveBar(bar);
      }
    },
    onStatus: (st) => {
      const tf = $("tf-select").value;
      if (!selected) return;
      // Сохраняем хвост «· ind …» от слоя индикаторов, если он уже был
      const prev = $("chart-meta").textContent || "";
      const indTail = prev.includes(" · ind ") ? prev.slice(prev.indexOf(" · ind ")) : "";
      $("chart-meta").textContent = `${historyCount} bars · ${tf}m · ${st}${indTail}`;
    },
  });

  // Стакан: НЕ create при выкл. — иначе REST snapshot + Bybit WS всё равно жрут сеть/CPU.
  let liveBook = null;

  function orderbookWanted() {
    if (typeof window.__impulseIsOrderbookEnabled === "function") {
      return window.__impulseIsOrderbookEnabled();
    }
    try {
      return localStorage.getItem("impulse_ui_show_orderbook") !== "0";
    } catch (_) {
      return true;
    }
  }

  function ensureLiveBook() {
    if (!orderbookWanted()) return null;
    if (!liveBook && window.ImpulseLiveOrderbook) {
      liveBook = window.ImpulseLiveOrderbook.create({
        host: $("dash-book"),
        getPriceFormat: () => priceFmt,
      });
    }
    return liveBook;
  }

  /** Скрыть UI + снять WS; create снова только после включения. */
  function forceOrderbookVisibility(show) {
    const on = show !== false;
    document.body.classList.toggle("ui-hide-orderbook", !on);
    document.documentElement.classList.toggle("ui-hide-orderbook-pending", !on);
    const book = $("dash-book");
    if (book) {
      book.hidden = !on;
      if (on) book.style.removeProperty("display");
      else book.style.setProperty("display", "none", "important");
    }
    if (window.ImpulseBookChartVolume && typeof window.ImpulseBookChartVolume.setGlobalGate === "function") {
      window.ImpulseBookChartVolume.setGlobalGate(on);
    }
    if (!on && liveBook) {
      liveBook.unsubscribe();
      liveBook = null;
    }
  }
  try {
    if (localStorage.getItem("impulse_ui_show_orderbook") === "0") {
      forceOrderbookVisibility(false);
    }
  } catch (_) {
    /* ignore */
  }

  async function api(path) {
    const res = await fetch(path);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  function fmtPrice(v) {
    const fmt = window.ImpulsePriceFormat;
    if (fmt) return fmt.format(v, priceFmt);
    if (v == null || !Number.isFinite(v)) return "—";
    return Number(v).toFixed(priceFmt.precision || 4);
  }

  function fmtVol(v) {
    if (v == null || !Number.isFinite(v)) return "—";
    if (v >= 1e6) return (v / 1e6).toFixed(2) + "M";
    if (v >= 1e3) return (v / 1e3).toFixed(2) + "K";
    return v.toFixed(2);
  }

  function fmtTime(ts) {
    // Плашка над графиком — Europe/Kyiv, как ось и история сделок.
    const clock = window.ImpulseChartTime;
    if (clock) return clock.formatOhlc(ts);
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    return d.toLocaleString("ru-RU", {
      timeZone: "Europe/Kyiv",
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  }

  /** Обновляет плашку O H L C Vol как на Bybit. */
  function paintTooltip(bar) {
    const el = $("chart-ohlc");
    if (!el || !bar) return;
    const up = bar.close >= bar.open;
    el.classList.toggle("up", up);
    el.classList.toggle("down", !up);
    let nodes = el._ohlcNodes;
    if (!nodes) {
      el.innerHTML =
        '<span class="ohlc-time"></span><span>O <b data-k="o"></b></span><span>H <b data-k="h"></b></span><span>L <b data-k="l"></b></span><span>C <b data-k="c"></b></span><span>Vol <b data-k="v"></b></span>';
      nodes = {
        time: el.querySelector(".ohlc-time"),
        o: el.querySelector('[data-k="o"]'),
        h: el.querySelector('[data-k="h"]'),
        l: el.querySelector('[data-k="l"]'),
        c: el.querySelector('[data-k="c"]'),
        v: el.querySelector('[data-k="v"]'),
      };
      el._ohlcNodes = nodes;
    }
    nodes.time.textContent = fmtTime(bar.time);
    nodes.o.textContent = fmtPrice(bar.open);
    nodes.h.textContent = fmtPrice(bar.high);
    nodes.l.textContent = fmtPrice(bar.low);
    nodes.c.textContent = fmtPrice(bar.close);
    nodes.v.textContent = fmtVol(bar.volume);
  }

  /** Создаёт холст LWC один раз: оси, сетка, свечи, объём, тултип, зум/пан. */
  function ensureChart() {
    if (chart) return;

    // Визуал ближе к trading.bybit.com: тёмный фон, сетка, magnet-кроссхейр.
    chart = LightweightCharts.createChart($("chart"), {
      autoSize: false,
      layout: {
        background: { color: "#0b0e11" },
        textColor: "#848e9c",
        fontSize: 12,
        fontFamily: "IBM Plex Sans, Segoe UI, system-ui, sans-serif",
        // Скрыть логотип TradingView в углу графика (LWC 4.2+ attributionLogo)
        attributionLogo: false,
      },
      // Сетка по цене и времени
      grid: {
        vertLines: { color: "#1e2329", style: 0 },
        horzLines: { color: "#1e2329", style: 0 },
      },
      // Прилипание к свече + пунктирный crosshair (для тултипа)
      crosshair: {
        mode: LightweightCharts.CrosshairMode.Magnet,
        vertLine: {
          color: "rgba(132, 142, 156, 0.45)",
          width: 1,
          style: LightweightCharts.LineStyle.Dashed,
          labelBackgroundColor: "#2b3139",
        },
        horzLine: {
          color: "rgba(132, 142, 156, 0.45)",
          width: 1,
          style: LightweightCharts.LineStyle.Dashed,
          labelBackgroundColor: "#2b3139",
        },
      },
      rightPriceScale: {
        borderColor: "#2b3139",
        scaleMargins: { top: 0.08, bottom: 0.22 },
        // false: длинные подписи (6–8 знаков) не прячутся
        entireTextOnly: false,
      },
      // Кроссхейр шкалы в Киеве. Метки баров не сдвигаем.
      localization: {
        locale: "ru-RU",
        timeFormatter: window.ImpulseChartTime
          ? window.ImpulseChartTime.timeFormatter
          : undefined,
      },
      timeScale: {
        borderColor: "#2b3139",
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 8,
        barSpacing: 8,
        minBarSpacing: 3,
        tickMarkFormatter: window.ImpulseChartTime
          ? window.ImpulseChartTime.tickMarkFormatter
          : undefined,
      },
      // Пан: колёсико (гориз. сдвиг) + drag; touch-drag
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      // Зум: колёсико, pinch, тяга за оси; dbl-click по оси — сброс
      handleScale: {
        mouseWheel: true,
        pinch: true,
        axisPressedMouseMove: { time: true, price: true },
        axisDoubleClickReset: true,
      },
    });

    // Свечи: зелёный рост / красный падение (палитра Bybit)
    candleSeries = chart.addCandlestickSeries({
      upColor: "#0ecb81",
      downColor: "#f6465d",
      borderUpColor: "#0ecb81",
      borderDownColor: "#f6465d",
      wickUpColor: "#0ecb81",
      wickDownColor: "#f6465d",
      borderVisible: true,
      priceLineVisible: true,
      lastValueVisible: true,
    });

    // Объём: histogram в нижней полосе (scaleMargins.top ≈ 0.82)
    volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "", // отдельная шкала-оверлей
      lastValueVisible: false,
      priceLineVisible: false,
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
    });

    // Как platform: loadMore только при ручном pan влево (from<2), не при смене пары.
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (viewportSuppress > 0 || !range || loadingMore || range.from >= 2 || !selected) return;
      void loadMoreHistory();
    });

    // Тултип: данные свечи/объёма под курсором → #chart-ohlc
    chart.subscribeCrosshairMove((param) => {
      if (!param || !param.time || !param.seriesData) {
        if (lastOhlc) paintTooltip(lastOhlc);
        return;
      }
      const c = param.seriesData.get(candleSeries);
      if (!c) {
        if (lastOhlc) paintTooltip(lastOhlc);
        return;
      }
      const v = param.seriesData.get(volumeSeries);
      paintTooltip({
        time: typeof param.time === "number" ? param.time : c.time,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
        volume: v && v.value != null ? v.value : undefined,
      });
    });

    new ResizeObserver(() => {
      const el = $("chart");
      chart.applyOptions({ width: el.clientWidth, height: el.clientHeight || 480 });
    }).observe($("chart"));

    // Слой сделки + шестерёнка «показ BE» на тулбаре.
    if (window.ImpulseTradeOverlay) {
      window.ImpulseTradeOverlay.bind({
        chart,
        series: candleSeries,
        host: $("chart"),
      });
      if (window.ImpulseTradeOverlay.wireDisplaySettings) {
        window.ImpulseTradeOverlay.wireDisplaySettings();
      }
    }
    // Вертикальные объёмы стакана у прайс-оси + viewport → привязка середины стакана
    if (window.ImpulseBookChartVolume) {
      window.ImpulseBookChartVolume.bind({
        chart,
        series: candleSeries,
        host: $("chart"),
        getLastPrice: () => (lastOhlc && Number(lastOhlc.close)) || 0,
      });
    }

    if (window.ImpulseChartIndicators && !indLayer) {
      indLayer = window.ImpulseChartIndicators.create({
        chart,
        getCandleSeries: () => candleSeries,
        getChartEl: () => $("chart"),
        storageKey: "impulse_dash_indicators",
        onStatus: (st) => {
          const meta = $("chart-meta");
          if (meta && selected) meta.textContent = `${meta.textContent.split(" · ind")[0]} · ${st}`;
        },
      });
    }
  }

  /** Цена как в Tiger: запятая, адаптивные знаки после запятой. */
  function fmtQuotePx(n) {
    const v = Number(n);
    if (!Number.isFinite(v) || v <= 0) return "—";
    let d = 2;
    const a = Math.abs(v);
    if (a < 0.0001) d = 8;
    else if (a < 0.01) d = 6;
    else if (a < 1) d = 5;
    else if (a < 100) d = 3;
    else if (a < 1000) d = 2;
    return v.toFixed(d).replace(".", ",");
  }

  /** Объём bid1Size → 1,6K / 20K / 1,08M (европейский формат Tiger). */
  function fmtQuoteVol(n) {
    const v = Number(n);
    if (!Number.isFinite(v) || v <= 0) return "—";
    if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e7 ? 1 : 2).replace(".", ",")}M`;
    if (v >= 1e3) return `${(v / 1e3).toFixed(v >= 1e4 ? 0 : 1).replace(".", ",")}K`;
    return String(Math.round(v * 100) / 100).replace(".", ",");
  }

  /** Маркер слева: зелёный ↑ / красный ↓ / жёлтый ≈0 — имитация цветных меток Tiger. */
  function quoteMarkClass(pcnt) {
    const p = Number(pcnt) || 0;
    if (p > 0.002) return "q-up";
    if (p < -0.002) return "q-down";
    return "q-flat";
  }

  /** Патч ячеек существующей строки (без замены DOM — F12 inline живёт). */
  function patchDashQuoteRow(el, t, active) {
    const bid = t.bid > 0 ? t.bid : t.last_price;
    const ask = t.ask > 0 ? t.ask : t.last_price;
    const vol = t.bid_size > 0 ? t.bid_size : 0;
    const pcnt = Number(t.price24h_pcnt || 0);
    const bidTxt = fmtQuotePx(bid);
    const askTxt = fmtQuotePx(ask);
    const volTxt = fmtQuoteVol(vol);
    const mark = el.querySelector(".q-mark");
    const bidEl = el.querySelector(".q-bid");
    const volEl = el.querySelector(".q-vol");
    const askEl = el.querySelector(".q-ask");
    if (mark) mark.className = `q-mark ${quoteMarkClass(pcnt)}`;
    if (bidEl && bidEl.textContent !== bidTxt) bidEl.textContent = bidTxt;
    if (volEl && volEl.textContent !== volTxt) volEl.textContent = volTxt;
    if (askEl && askEl.textContent !== askTxt) askEl.textContent = askTxt;
    el.title = `${t.symbol}  bid ${bid}  ask ${ask}  ${pcnt >= 0 ? "+" : ""}${(pcnt * 100).toFixed(2)}%`;
    el.classList.toggle("active", !!active);
    el.setAttribute("aria-selected", active ? "true" : "false");
  }

  /** Объём для сортировки: bid→bid_size, ask→ask_size. */
  function quoteSortValue(t, col) {
    if (col === "bid") return Number(t && t.bid_size) || 0;
    if (col === "ask") return Number(t && t.ask_size) || 0;
    return 0;
  }

  function sortedTickers(list) {
    const sort =
      (typeof window.__impulseGetQuotesSort === "function" && window.__impulseGetQuotesSort()) ||
      { column: "", direction: "desc" };
    if (!sort.column) return list;
    const mul = sort.direction === "asc" ? 1 : -1;
    return list.slice().sort((a, b) => {
      const d = quoteSortValue(a, sort.column) - quoteSortValue(b, sort.column);
      if (d !== 0) return d * mul;
      return String(a.symbol).localeCompare(String(b.symbol));
    });
  }

  function paintQuotesSortHeaders() {
    if (typeof window.__impulseApplyQuotesSort === "function") {
      const s =
        (typeof window.__impulseGetQuotesSort === "function" && window.__impulseGetQuotesSort()) ||
        {};
      window.__impulseApplyQuotesSort(s.column || "", s.direction || "desc");
    }
  }

  function onQuotesSortClick(col) {
    const cur =
      (typeof window.__impulseGetQuotesSort === "function" && window.__impulseGetQuotesSort()) ||
      { column: "", direction: "desc" };
    let nextCol = col;
    let nextDir = "desc";
    if (cur.column === col) {
      if (cur.direction === "desc") nextDir = "asc";
      else {
        nextCol = "";
        nextDir = "desc";
      }
    }
    if (typeof window.__impulseApplyQuotesSort === "function") {
      window.__impulseApplyQuotesSort(nextCol, nextDir);
    }
    if (typeof window.__impulsePersistQuotesPrefs === "function") {
      window.__impulsePersistQuotesPrefs({
        quotes_sort_column: nextCol,
        quotes_sort_direction: nextDir,
      }).catch(() => {});
    }
    // Состав порядка меняется — сброс sig, полный rebuild.
    const root = $("symbols");
    if (root) root.dataset.listSig = "";
    renderList();
  }

  function wireQuotesSortHeaders() {
    const cols = document.querySelector(".quotes-cols");
    if (!cols || cols.dataset.sortWired) return;
    cols.dataset.sortWired = "1";
    cols.removeAttribute("aria-hidden");
    const bid = cols.querySelector(".qh-bid");
    const ask = cols.querySelector(".qh-ask");
    if (bid) {
      bid.title = "Сортировка по объёму спроса (bid_size)";
      bid.addEventListener("click", () => onQuotesSortClick("bid"));
    }
    if (ask) {
      ask.title = "Сортировка по объёму предложения (ask_size)";
      ask.addEventListener("click", () => onQuotesSortClick("ask"));
    }
    paintQuotesSortHeaders();
  }

  /** Сайдбар котировок: Тикер | Спрос | Объём | Предл. (как Tiger.com). */
  function renderList() {
    const root = $("symbols");
    const q = ($("sym-filter").value || "").trim().toUpperCase();
    const rows = sortedTickers(tickers.filter((t) => !q || t.symbol.includes(q)));
    const sort =
      (typeof window.__impulseGetQuotesSort === "function" && window.__impulseGetQuotesSort()) ||
      {};
    const listSig =
      (sort.column || "") +
      "|" +
      (sort.direction || "") +
      "|" +
      rows.map((t) => t.symbol).join("\0");
    const existing = root.querySelectorAll(".quotes-row");
    const canPatch =
      root.dataset.listSig === listSig &&
      existing.length === rows.length &&
      Array.prototype.every.call(existing, (el, i) => el.dataset.sym === rows[i].symbol);

    if (canPatch) {
      rows.forEach((t, i) => patchDashQuoteRow(existing[i], t, t.symbol === selected));
      return;
    }

    root.dataset.listSig = listSig;
    root.innerHTML = rows
      .map((t) => {
        const active = t.symbol === selected ? "active" : "";
        const bid = t.bid > 0 ? t.bid : t.last_price;
        const ask = t.ask > 0 ? t.ask : t.last_price;
        const vol = t.bid_size > 0 ? t.bid_size : 0;
        const pcnt = Number(t.price24h_pcnt || 0);
        const pcntTxt = `${pcnt >= 0 ? "+" : ""}${(pcnt * 100).toFixed(2)}%`;
        const title = `${t.symbol}  bid ${bid}  ask ${ask}  ${pcntTxt}`;
        return `<div class="sym quotes-row ${active}" data-sym="${t.symbol}" title="${title}" role="option" aria-selected="${active ? "true" : "false"}">
          <span class="q-mark ${quoteMarkClass(pcnt)}" aria-hidden="true"></span>
          <span class="q-sym">${t.symbol}</span>
          <span class="q-bid">${fmtQuotePx(bid)}</span>
          <span class="q-vol">${fmtQuoteVol(vol)}</span>
          <span class="q-ask">${fmtQuotePx(ask)}</span>
        </div>`;
      })
      .join("");
    root.querySelectorAll(".sym").forEach((el) => {
      el.onclick = () => loadSymbol(el.dataset.sym);
      el.onmouseenter = () => prefetchSymbol(el.dataset.sym);
    });
    paintQuotesSortHeaders();
  }

  function markSymbolActive(symbol) {
    selected = symbol;
    const root = $("symbols");
    if (!root) return;
    root.querySelectorAll(".sym").forEach((el) => {
      el.classList.toggle("active", el.dataset.sym === symbol);
    });
  }

  /** Подставить символ графика и плейсхолдеры риска выбранного бота в форму. */
  function syncManualTradeForm() {
    const symEl = $("mt-symbol");
    if (symEl && selected) symEl.value = selected;
    const risk = (tradeBot && tradeBot.settings && tradeBot.settings.risk) || {};
    const stake = $("mt-stake");
    const sl = $("mt-sl");
    const tp = $("mt-tp");
    const mode = $("mt-mode");
    if (stake && !stake.value) stake.placeholder = String(risk.stake_usdt ?? "");
    if (sl && !sl.value) sl.placeholder = String(risk.sl_percent ?? "");
    if (tp && !tp.value) tp.placeholder = String(risk.tp_percent ?? "");
    if (mode) {
      mode.textContent =
        (tradeBot && tradeBot.settings && tradeBot.settings.trading_mode) || "—";
    }
  }

  /** Загрузить ботов и заполнить select; восстановить выбор из localStorage. */
  async function loadTradeBots() {
    const sel = $("mt-bot");
    if (!sel) return;
    try {
      tradeBots = await apiJson("/api/bots");
    } catch (e) {
      sel.innerHTML = `<option value="">Нет ботов</option>`;
      tradeBot = null;
      syncManualTradeForm();
      return;
    }
    if (!tradeBots.length) {
      sel.innerHTML = `<option value="">Создайте бота</option>`;
      tradeBot = null;
      syncManualTradeForm();
      return;
    }
    let saved = null;
    try {
      saved = localStorage.getItem("impulse_dash_trade_bot");
    } catch (_) { /* ignore */ }
    const pick =
      (saved && tradeBots.find((b) => b.id === saved)) || tradeBots[0];
    sel.innerHTML = tradeBots
      .map((b) => {
        const name = (b.settings && b.settings.name) || b.id;
        const mode = (b.settings && b.settings.trading_mode) || "?";
        return `<option value="${b.id}">${name} · ${mode}</option>`;
      })
      .join("");
    sel.value = pick.id;
    tradeBot = pick;
    syncManualTradeForm();
    void fetchDashTrades();
  }

  function onTradeBotChange() {
    const sel = $("mt-bot");
    if (!sel) return;
    tradeBot = tradeBots.find((b) => b.id === sel.value) || null;
    try {
      if (tradeBot) localStorage.setItem("impulse_dash_trade_bot", tradeBot.id);
    } catch (_) { /* ignore */ }
    // Сбросить плейсхолдеры под риск нового бота
    ["mt-stake", "mt-sl", "mt-tp"].forEach((id) => {
      const el = $(id);
      if (el) el.placeholder = "из риска";
    });
    syncManualTradeForm();
    void fetchDashTrades();
  }

  /** POST /api/bots/{id}/trades/manual — тот же API, что на странице бота. */
  async function manualTrade(side) {
    const msg = $("mt-msg");
    if (!tradeBot || !tradeBot.id) {
      alert("Выберите бота для ручной сделки");
      return;
    }
    const symbol = (($("mt-symbol") && $("mt-symbol").value) || selected || "")
      .trim()
      .toUpperCase();
    if (!symbol) {
      alert("Укажите символ");
      return;
    }
    const body = { side, symbol };
    const stake = $("mt-stake") && $("mt-stake").value;
    const sl = $("mt-sl") && $("mt-sl").value;
    const tp = $("mt-tp") && $("mt-tp").value;
    if (stake) body.stake_usdt = Number(stake);
    if (sl !== "" && sl != null) body.sl_percent = Number(sl);
    if (tp !== "" && tp != null) body.tp_percent = Number(tp);
    try {
      if (msg) msg.textContent = `${side === "buy" ? "Buy" : "Sell"} ${symbol}…`;
      const res = await apiJson(`/api/bots/${tradeBot.id}/trades/manual`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const t = res.trade || {};
      if (msg) {
        msg.textContent = `Открыто ${t.side} @ ${t.entry_price} · qty ${t.qty}`;
        void fetchDashTrades();
      }
    } catch (e) {
      if (msg) msg.textContent = "";
      alert(e.message);
    }
  }

  /** Показать/скрыть панель «Ручная сделка» кнопкой рядом с «Индикаторы». */
  function bindManualTradeToggle() {
    const btn = $("btn-toggle-mt");
    const section = $("dash-trade");
    if (!btn || !section) return;
    const apply = (open) => {
      if (open) section.removeAttribute("hidden");
      else section.setAttribute("hidden", "");
      btn.setAttribute("aria-expanded", open ? "true" : "false");
      btn.classList.toggle("is-on", open);
    };
    apply(false);
    btn.onclick = () => apply(section.hasAttribute("hidden"));
  }

  /** Как dashboard-chart.js loadMoreCandles: before=oldest, 1440 баров, стоп у historyFloor. */
  async function loadMoreHistory() {
    const H = window.ImpulseChartHistory;
    const tf = $("tf-select").value;
    const symbol = selected;
    if (!symbol || loadingMore || !candleSeries) return;
    let pack = H.get(symbol, tf);
    if (!pack || !pack.candles.length) return;
    if (pack.candles[0].time <= H.historyFloor() && drawnFrom <= 0) return;
    loadingMore = true;
    const inst = symbol;
    try {
      if (drawnFrom <= 0) {
        const oldest = pack.candles[0].time;
        if (oldest <= H.historyFloor()) {
          loadingMore = false;
          return;
        }
        const beforeCount = pack.count;
        pack = await H.fetchBars(symbol, tf, {
          limit: H.LOAD_MORE,
          before: oldest,
          refresh: true,
        });
        if (selected !== inst) {
          loadingMore = false;
          return;
        }
        if (!pack || pack.count <= beforeCount) {
          loadingMore = false;
          return;
        }
        drawnFrom = pack.count - beforeCount;
      }
      const range = chart.timeScale().getVisibleLogicalRange();
      const add = Math.min(H.LOAD_MORE, drawnFrom);
      const nextFrom = drawnFrom - add;
      viewportSuppress += 1;
      candleSeries.setData(pack.candles.slice(nextFrom));
      volumeSeries.setData(pack.volumes.slice(nextFrom));
      if (range) {
        const width = Math.max(1, range.to - range.from);
        const baseFrom = Math.max(0, range.from) + add;
        chart.timeScale().setVisibleLogicalRange({ from: baseFrom, to: baseFrom + width });
      }
      drawnFrom = nextFrom;
      historyCount = pack.count;
      dashBarTimes = pack.candles.slice(nextFrom).map((c) => c.time);
      syncTradeOverlay();
      const meta = $("chart-meta");
      if (meta) meta.textContent = meta.textContent.replace(/^\d+ bars/, `${pack.count} bars`);
      requestAnimationFrame(() => {
        viewportSuppress = Math.max(0, viewportSuppress - 1);
        loadingMore = false;
      });
    } catch (_) {
      loadingMore = false;
    }
  }

  // Дыра в видимом срезе. Шаг берём из селектора ТФ, не из первой дельты:
  // первая дельта сама может быть тем пропуском.
  function candlesHaveGap(candles) {
    const step = (Number($("tf-select").value) || 1) * 60;
    if (!(step > 0) || !candles || candles.length < 2) return false;
    for (let i = 1; i < candles.length; i++) {
      if (candles[i].time - candles[i - 1].time !== step) return true;
    }
    return false;
  }

  function paintViewport(pack, src, t0) {
    const H = window.ImpulseChartHistory;
    const w = H.viewWindow(pack);
    const slice = pack.candles.slice(w.from, w.to);
    // Дырявый ряд не рисуем: иначе первый кадр рваный, а цельный Bybit подменяет его через секунду.
    if (candlesHaveGap(slice)) {
      viewportSuppress += 1;
      candleSeries.setData([]);
      volumeSeries.setData([]);
      dashBarTimes = [];
      requestAnimationFrame(() => {
        viewportSuppress = Math.max(0, viewportSuppress - 1);
      });
      $("chart-meta").textContent = `${$("tf-select").value}m · добор`;
      return false;
    }
    drawnFrom = w.from;
    historyCount = pack.count;
    viewportSuppress += 1;
    loadingMore = true;
    candleSeries.setData(slice);
    volumeSeries.setData(pack.volumes.slice(w.from, w.to));
    const vis = w.to - w.from;
    try {
      chart.timeScale().setVisibleLogicalRange({ from: 0, to: Math.max(0, vis - 1) });
    } catch (_) { /* ignore */ }
    loadingMore = false;
    requestAnimationFrame(() => {
      viewportSuppress = Math.max(0, viewportSuppress - 1);
    });
    lastOhlc = pack.last;
    if (lastOhlc) paintTooltip(lastOhlc);
    const tf = $("tf-select").value;
    const ms = Math.round(performance.now() - t0);
    $("chart-meta").textContent = `${historyCount} bars · ${tf}m · ${src} ${ms}ms`;
    dashBarTimes = slice.map((c) => c.time);
    syncTradeOverlay();
    applyDashEntryMarkers();
    // После setData — отдать стакану цену/масштаб графика
    if (
      orderbookWanted() &&
      window.ImpulseBookChartVolume &&
      window.ImpulseBookChartVolume.publishViewport
    ) {
      requestAnimationFrame(() => window.ImpulseBookChartVolume.publishViewport());
    }
    return true;
  }

  /** Фон-догон: полный setData только если ряд сменился или есть дыра. Иначе update хвоста. */
  function paintTailOrFull(pack, src, t0) {
    const H = window.ImpulseChartHistory;
    const w = H.viewWindow(pack);
    const vis = pack.candles.slice(w.from, w.to);
    if (!candleSeries || vis.length < 2 || dashBarTimes.length !== vis.length || vis[0].time !== dashBarTimes[0]) {
      return paintViewport(pack, src, t0) !== false;
    }
    const step = vis[1].time - vis[0].time;
    if (step > 0) {
      for (let i = 1; i < vis.length; i++) {
        if (vis[i].time - vis[i - 1].time !== step) {
          return paintViewport(pack, src, t0) !== false;
        }
      }
    }
    const tail = vis.slice(-2);
    tail.forEach((c, i) => {
      try {
        // Формирующаяся свеча догоняет цену кадром, REST её не прибивает.
        if (i === tail.length - 1 && live && typeof live.toward === "function") live.toward(c);
        else candleSeries.update(c);
      } catch (_) { /* ignore */ }
    });
    pack.volumes.slice(Math.max(w.from, w.to - 2), w.to).forEach((v) => {
      try { volumeSeries.update(v); } catch (_) { /* ignore */ }
    });
    lastOhlc = pack.last;
    if (lastOhlc) paintTooltip(lastOhlc);
    syncTradeOverlay();
    requestAnimationFrame(syncTradeOverlay);
    $("chart-meta").textContent = `${pack.count} bars · ${$("tf-select").value}m · ${src}`;
    return true;
  }

  function syncTradeOverlay() {
    const O = window.ImpulseTradeOverlay;
    if (!O || !chart || !candleSeries) return;
    O.bind({ chart, series: candleSeries, host: $("chart") });
    O.setState({
      trades: dashTrades,
      symbol: selected,
      times: dashBarTimes,
      risk: tradeBot && tradeBot.settings && tradeBot.settings.risk,
    });
  }

  function applyDashEntryMarkers() {
    const O = window.ImpulseTradeOverlay;
    if (!O || !candleSeries) return;
    if (indLayer && indLayer.getActive && indLayer.getActive().length) return;
    try {
      candleSeries.setMarkers(O.markers());
    } catch (_) { /* ignore */ }
  }

  async function fetchDashTrades() {
    if (!tradeBot || !tradeBot.id) {
      dashTrades = [];
      syncTradeOverlay();
      applyDashEntryMarkers();
      return;
    }
    try {
      const data = await apiJson(`/api/bots/${tradeBot.id}/trades?limit=40`);
      dashTrades = data.trades || [];
    } catch (_) {
      dashTrades = [];
    }
    syncTradeOverlay();
    applyDashEntryMarkers();
  }

  function scheduleIndicators(symbol, tf) {
    if (!indLayer) return;
    const run = () => indLayer.reload(symbol, tf).catch(() => {});
    if (window.requestIdleCallback) window.requestIdleCallback(run, { timeout: 800 });
    else setTimeout(run, 0);
  }

  /** Соседей по списку — узкий ряд в RAM, чтобы клик был без сети. */
  function prefetchSymbol(symbol) {
    const H = window.ImpulseChartHistory;
    if (H) H.prefetch(symbol, $("tf-select").value);
  }

  /** Viewport в LWC (как platform 130 баров / Bybit хвост); полная история в RAM. */
  async function loadSymbol(symbol) {
    markSymbolActive(symbol);
    ensureChart();
    syncManualTradeForm();
    $("chart-title").textContent = symbol;
    // Стакан: create+subscribe только если включён в /settings.
    const book = ensureLiveBook();
    if (book) book.subscribe(symbol);
    else if (liveBook) liveBook.unsubscribe();

    const H = window.ImpulseChartHistory;
    const gen = H.nextGen();
    const tf = $("tf-select").value;
    const t0 = performance.now();

    if (window.ImpulsePriceFormat) {
      // Сразу peek — иначе стакан/оверлей первый кадр с minMove=0.0001 (XAU пустой)
      const known =
        typeof window.ImpulsePriceFormat.peek === "function"
          ? window.ImpulsePriceFormat.peek(symbol)
          : null;
      if (known) {
        priceFmt = known;
        window.ImpulsePriceFormat.apply(candleSeries, known);
        if (liveBook && typeof liveBook.reprice === "function") liveBook.reprice();
      }
      window.ImpulsePriceFormat.load(symbol).then((fmt) => {
        priceFmt = fmt;
        window.ImpulsePriceFormat.apply(candleSeries, fmt);
        if (lastOhlc) paintTooltip(lastOhlc);
        // После tickSize (XAU 0.01) — пересобрать стакан и вертикальные объёмы
        if (liveBook && typeof liveBook.reprice === "function") liveBook.reprice();
        if (
          orderbookWanted() &&
          window.ImpulseBookChartVolume &&
          window.ImpulseBookChartVolume.publishViewport
        ) {
          window.ImpulseBookChartVolume.publishViewport();
        }
      });
    }

    // liveBook.subscribe уже вызван выше — повторные вызовы только жгли REST/WS
    const hit = H.get(symbol, tf);
    if (hit) {
      if (paintViewport(hit, "cache", t0)) {
        live.subscribe(symbol, tf);
        scheduleIndicators(symbol, tf);
      }
    } else {
      $("chart-meta").textContent = "loading…";
    }

    // Сразу диск/кэш (refresh=false); Bybit — фон, если хвоста мало.
    try {
      let pack = hit;
      if (!pack) {
        pack = await H.fetchBars(symbol, tf, { limit: H.FAST_LIMIT, refresh: false });
        if (!H.isCurrent(gen)) return;
        if (pack && pack.count && paintViewport(pack, "disk", t0)) {
          live.subscribe(symbol, tf);
          scheduleIndicators(symbol, tf);
        }
      }
      // Всегда Bybit-догон в фоне: полный count ≠ без дыр (после WS reconnect).
      const pullLive = async () => {
        const p = await H.fetchBars(symbol, tf, { limit: H.FAST_LIMIT, refresh: true });
        if (!H.isCurrent(gen) || !p || !p.count) return;
        if (paintTailOrFull(p, "bybit", t0)) {
          live.subscribe(symbol, tf);
          scheduleIndicators(symbol, tf);
        }
      };
      if (!pack || !pack.count) await pullLive();
      else void pullLive();
    } catch (e) {
      if (!hit) throw e;
    }

    const idx = tickers.findIndex((t) => t.symbol === symbol);
    [tickers[idx - 1], tickers[idx + 1], tickers[idx + 2]].forEach((t) => t && prefetchSymbol(t.symbol));

    try {
      localStorage.setItem("impulse_dash_symbol", symbol);
      localStorage.setItem("impulse_dash_tf", tf);
    } catch (_) { /* ignore */ }
    void fetchDashTrades();
  }

  /** Снимок тикеров (REST из RAM-кэша или WS). Первый вызов ещё выбирает пару. */
  let dashTickersBootstrapped = false;
  let liveTickers = null;

  function applyDashTickerRows(rows) {
    tickers = Array.isArray(rows) ? rows : [];
    renderList();
    if (dashTickersBootstrapped) return;
    dashTickersBootstrapped = true;
    const saved = localStorage.getItem("impulse_dash_symbol");
    const tf = localStorage.getItem("impulse_dash_tf");
    if (tf) $("tf-select").value = tf;
    const pick = saved && tickers.some((t) => t.symbol === saved) ? saved : tickers[0]?.symbol;
    if (pick) {
      loadSymbol(pick).catch((e) => {
        $("chart-meta").textContent = e.message || "ошибка";
      });
    } else {
      $("chart-meta").textContent = "нет данных";
    }
  }

  async function refreshTickers() {
    $("chart-meta").textContent = "tickers…";
    const rows = await api("/api/market/tickers?top=80");
    applyDashTickerRows(rows);
  }

  function ensureLiveTickers() {
    if (liveTickers || !window.ImpulseLiveTickers) return liveTickers;
    liveTickers = window.ImpulseLiveTickers.create({
      top: 80,
      onTickers: applyDashTickerRows,
    });
    return liveTickers;
  }

  $("btn-refresh-tickers").onclick = () => refreshTickers().catch((e) => alert(e.message));
  $("sym-filter").oninput = renderList;
  $("tf-select").onchange = () => {
    if (selected) loadSymbol(selected).catch((e) => alert(e.message));
  };
  // Модалка «Добавить индикатор» (как OsEngine IndicatorCreateUi)
  const btnInd = $("btn-ind");
  if (btnInd) {
    btnInd.onclick = () => {
      ensureChart();
      if (indLayer) indLayer.openModal();
    };
  }

  // Ручная сделка: toggle + бот + Buy/Sell
  bindManualTradeToggle();
  if ($("mt-bot")) $("mt-bot").onchange = onTradeBotChange;
  if ($("btn-mt-buy")) $("btn-mt-buy").onclick = () => manualTrade("buy");
  if ($("btn-mt-sell")) $("btn-mt-sell").onclick = () => manualTrade("sell");

  window.addEventListener("impulse-orderbook-prefs", (ev) => {
    const show = !(ev && ev.detail && ev.detail.show === false);
    forceOrderbookVisibility(show);
    if (!show) return;
    const book = ensureLiveBook();
    if (book && selected) book.subscribe(selected);
  });

  window.addEventListener("beforeunload", () => {
    live.unsubscribe();
    if (liveBook) liveBook.unsubscribe();
    if (liveTickers) liveTickers.stop();
  });

  loadTradeBots().catch(() => {});
  wireQuotesSortHeaders();
  window.addEventListener("impulse-quotes-prefs", () => {
    paintQuotesSortHeaders();
    const root = $("symbols");
    if (root) root.dataset.listSig = "";
    renderList();
  });
  // Живые цены с нашего WS; один REST — fallback/быстрый первый кадр из RAM.
  ensureLiveTickers();
  if (liveTickers) liveTickers.start();
  refreshTickers().catch((e) => {
    $("symbols").innerHTML = `<p class="muted">${e.message}</p>`;
  });
})();
