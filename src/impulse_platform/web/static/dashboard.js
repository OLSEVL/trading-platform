/**
 * Страница «График» (/) — dashboard.js.
 *
 * Слои:
 *  - candleSeries  — свечи OHLC (цвета как Bybit)
 *  - volumeSeries  — гистограмма объёма внизу того же холста
 *  - #chart-ohlc   — тултип O/H/L/C/Vol при crosshair
 *  - handleScroll/Scale — зум колёсиком, пан перетаскиванием
 *  - ImpulseLiveKline — онлайн-обновление текущего бара с Bybit public WS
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

  const $ = (id) => document.getElementById(id);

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

  async function api(path) {
    const res = await fetch(path);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  function fmtPrice(v) {
    if (v == null || !Number.isFinite(v)) return "—";
    const abs = Math.abs(v);
    if (abs >= 1000) return v.toLocaleString("en-US", { maximumFractionDigits: 2 });
    if (abs >= 1) return v.toLocaleString("en-US", { maximumFractionDigits: 4 });
    return v.toLocaleString("en-US", { maximumFractionDigits: 6 });
  }

  function fmtVol(v) {
    if (v == null || !Number.isFinite(v)) return "—";
    if (v >= 1e6) return (v / 1e6).toFixed(2) + "M";
    if (v >= 1e3) return (v / 1e3).toFixed(2) + "K";
    return v.toFixed(2);
  }

  function fmtTime(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    return d.toLocaleString("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  /** Обновляет плашку O H L C Vol как на Bybit. */
  function paintTooltip(bar) {
    const el = $("chart-ohlc");
    if (!el || !bar) return;
    const up = bar.close >= bar.open;
    el.classList.toggle("up", up);
    el.classList.toggle("down", !up);
    el.innerHTML = `
      <span class="ohlc-time">${fmtTime(bar.time)}</span>
      <span>O <b>${fmtPrice(bar.open)}</b></span>
      <span>H <b>${fmtPrice(bar.high)}</b></span>
      <span>L <b>${fmtPrice(bar.low)}</b></span>
      <span>C <b>${fmtPrice(bar.close)}</b></span>
      <span>Vol <b>${fmtVol(bar.volume)}</b></span>
    `;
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
        entireTextOnly: true,
      },
      timeScale: {
        borderColor: "#2b3139",
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 8,
        barSpacing: 8,
        minBarSpacing: 3,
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

    // Слой индикаторов: модалка OsEngine-style + REST /api/market/indicators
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

  function renderList() {
    const q = ($("sym-filter").value || "").trim().toUpperCase();
    const rows = tickers.filter((t) => !q || t.symbol.includes(q));
    $("symbols").innerHTML = rows
      .map((t) => {
        const active = t.symbol === selected ? "active" : "";
        const turn = (t.turnover24h / 1e6).toFixed(1);
        const pcnt = Number(t.price24h_pcnt || 0) * 100;
        const pcntCls = pcnt >= 0 ? "pcnt-up" : "pcnt-down";
        const pcntTxt = `${pcnt >= 0 ? "+" : ""}${pcnt.toFixed(2)}%`;
        // Одна строка: SYMBOL (оборот, цена, %)
        return `<div class="sym ${active}" data-sym="${t.symbol}" title="${t.symbol}">
          <span class="sym-name">${t.symbol}</span>
          <span class="sym-meta">(${turn}M, ${t.last_price}, <span class="${pcntCls}">${pcntTxt}</span>)</span>
        </div>`;
      })
      .join("");
    $("symbols").querySelectorAll(".sym").forEach((el) => {
      el.onclick = () => loadSymbol(el.dataset.sym);
    });
  }

  /** История REST → setData, затем live.subscribe на ту же пару/ТФ. */
  async function loadSymbol(symbol) {
    selected = symbol;
    renderList();
    ensureChart();
    $("chart-title").textContent = symbol;
    $("chart-meta").textContent = "loading…";
    live.unsubscribe(); // смена пары — сначала отписка от старого topic

    const tf = $("tf-select").value;
    const t0 = performance.now();
    // История свечей с сервера (Bybit REST через наш API)
    const rows = await api(
      `/api/market/candles/${encodeURIComponent(symbol)}?interval=${tf}&limit=300&refresh=true`
    );
    const loadMs = Math.round(performance.now() - t0);
    historyCount = rows.length;

    const candles = rows.map((c) => ({
      time: c.time,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    }));
    const volumes = rows.map((c) => ({
      time: c.time,
      value: c.volume || 0,
      color: c.close >= c.open ? "rgba(14, 203, 129, 0.45)" : "rgba(246, 70, 93, 0.45)",
    }));

    candleSeries.setData(candles);
    volumeSeries.setData(volumes);
    chart.timeScale().fitContent();

    const last = rows[rows.length - 1];
    lastOhlc = last
      ? {
          time: last.time,
          open: last.open,
          high: last.high,
          low: last.low,
          close: last.close,
          volume: last.volume,
        }
      : null;
    if (lastOhlc) paintTooltip(lastOhlc);

    $("chart-meta").textContent = `${historyCount} bars · ${tf}m · REST ${loadMs}ms`;
    // Онлайн: public Bybit WS дописывает текущий бар
    live.subscribe(symbol, tf);
    // Пересчёт выбранных индикаторов по той же истории
    if (indLayer) indLayer.reload(symbol, tf).catch(() => {});

    try {
      localStorage.setItem("impulse_dash_symbol", symbol);
      localStorage.setItem("impulse_dash_tf", tf);
    } catch (_) { /* ignore */ }
  }

  async function refreshTickers() {
    $("chart-meta").textContent = "tickers…";
    tickers = await api("/api/market/tickers?top=80");
    renderList();
    const saved = localStorage.getItem("impulse_dash_symbol");
    const tf = localStorage.getItem("impulse_dash_tf");
    if (tf) $("tf-select").value = tf;
    const pick = saved && tickers.some((t) => t.symbol === saved) ? saved : tickers[0]?.symbol;
    if (pick) await loadSymbol(pick);
    else $("chart-meta").textContent = "нет данных";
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

  window.addEventListener("beforeunload", () => live.unsubscribe());

  refreshTickers().catch((e) => {
    $("symbols").innerHTML = `<p class="muted">${e.message}</p>`;
  });
})();
