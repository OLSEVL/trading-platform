/**
 * Рабочая страница бота — /bots/{id} (bot.html).
 * Start поднимает фоновый scanner; лог тянется polling'ом /api/bots/{id}/log.
 */
(function () {
  const parts = location.pathname.split("/").filter(Boolean);
  const botId = parts[0] === "bots" ? parts[1] : null;
  if (!botId) {
    alert("Некорректный URL бота");
    return;
  }

  let bot = null;
  let chart = null;
  let candleSeries = null;
  let volumeSeries = null; // как на главной: histogram внизу
  let historyCount = 0;
  let candleTimes = []; // unix-sec открытий баров текущего графика (для клипа маркеров)
  let lastOhlc = null; // запасной OHLC-тултип
  let logCursor = 0; // последний seq из /log (лёгкий poll статуса на странице бота)
  let logTimer = null;
  let chartFocusTs = null; // последний focus при смене ТФ / клике сигнала
  /** Тикеры Bybit: symbol → {last_price, turnover24h, price24h_pcnt} — вторая строка сайдбара */
  let tickerBySym = {};
  let indLayer = null; // OsEngine + TV SMC (chart-indicators.js)

  // Палитра как на главной / Bybit
  const COL_UP = "#0ecb81";
  const COL_DOWN = "#f6465d";

  const $ = (id) => document.getElementById(id);
  $("link-settings").href = `/bots/${botId}/settings`;
  if ($("link-log")) $("link-log").href = `/bots/${botId}/log`;

  /** Текущий interval графика из селектора (#chart-tf). */
  function chartInterval() {
    const el = $("chart-tf");
    const v = el && el.value ? String(el.value) : "1";
    // Секундные ТФ убраны: WS их не отдаёт, REST-poll запрещён
    if (/^\d+s$/i.test(v)) return "1";
    return v;
  }

  /** Bybit interval → секунды бара: "5"→300, "D"→86400. */
  function intervalToSeconds(iv) {
    const s = String(iv || "1");
    if (s === "D") return 86400;
    if (s === "W") return 604800;
    if (s === "M") return 2592000; // ~30d, достаточно для snap маркера
    const n = parseInt(s, 10);
    return (Number.isFinite(n) && n > 0 ? n : 1) * 60;
  }

  function intervalLabel(iv) {
    const s = String(iv || "1");
    if (s === "D") return "1D";
    if (s === "W") return "1W";
    if (s === "M") return "1M";
    const n = parseInt(s, 10);
    if (!Number.isFinite(n)) return s;
    if (n < 60) return `${n}m`;
    if (n % 60 === 0) return `${n / 60}h`;
    return `${n}m`;
  }

  const live = window.ImpulseLiveKline.create({
    getSeries: () => candleSeries,
    onBar: (bar) => {
      // Формирующаяся свеча должна быть в шкале — иначе маркер по signal_timestamp
      // не находит бар и LWC «прибивает» его к правому краю / отбрасывает.
      if (!bar || bar.time == null) return;
      const t = Number(bar.time);
      if (!candleTimes.includes(t)) {
        candleTimes.push(t);
        candleTimes.sort((a, b) => a - b);
        historyCount = candleTimes.length;
      }
      if (volumeSeries && Number.isFinite(bar.volume)) {
        try {
          volumeSeries.update({
            time: bar.time,
            value: bar.volume,
            color: bar.close >= bar.open ? "rgba(14, 203, 129, 0.45)" : "rgba(246, 70, 93, 0.45)",
          });
        } catch (_) { /* ignore */ }
      }
      lastOhlc = bar;
      // Переставить маркеры, когда live догнал открытую свечу сделки
      if (bot && bot.selected_symbol && candleSeries) {
        const markers = buildTradeMarkers(bot.selected_symbol);
        candleSeries.setMarkers(markers);
      }
    },
    onStatus: (st) => {
      if (!bot || !bot.selected_symbol) return;
      $("chart-meta").textContent = `${historyCount} bars · ${intervalLabel(chartInterval())} · ${st}`;
    },
  });

  async function api(path, opts) {
    const res = await fetch(path, opts);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  function fillHeader(b) {
    $("bot-name").textContent = b.settings.name;
    document.title = `${b.settings.name} · Impulse`;
    $("bot-mode").textContent = b.settings.trading_mode;
    $("bot-status").textContent = b.status;
    $("bot-status").className = "pill " + b.status;
  }

  /** Подтянуть тикеры для второй строки метрик (как /api/market/tickers на главной). */
  async function refreshTickers() {
    try {
      // top=0 → все linear USDT (universe бота может быть ~800 пар)
      const rows = await api("/api/market/tickers?top=0");
      const map = {};
      for (const t of rows || []) {
        if (t && t.symbol) map[String(t.symbol).toUpperCase()] = t;
      }
      tickerBySym = map;
    } catch (_) {
      /* сеть — список пар всё равно рисуем без метрик */
    }
    if (bot) renderSymbols(bot);
  }

  /**
   * Сайдбар пар — как на главной: две строки.
   * 1) имя пары  2) (оборотM, цена, %) меньшим шрифтом (CSS .bot-side-panel).
   */
  function renderSymbols(b) {
    const root = $("symbols");
    const filterEl = $("sym-filter");
    const q = ((filterEl && filterEl.value) || "").trim().toUpperCase();
    let list = b.scanned_symbols || [];
    if (q) list = list.filter((sym) => String(sym).toUpperCase().includes(q));
    if (!(b.scanned_symbols || []).length) {
      root.innerHTML = '<p class="muted">Нажмите «Обновить universe»</p>';
      return;
    }
    if (!list.length) {
      root.innerHTML = '<p class="muted">Нет пар по фильтру</p>';
      return;
    }
    root.innerHTML = list
      .map((sym) => {
        const active = sym === b.selected_symbol ? "active" : "";
        const t = tickerBySym[String(sym).toUpperCase()];
        let meta = "";
        if (t) {
          // Оборот в миллионах USDT; % за сутки всегда (0 → +0.00%)
          const turn = ((t.turnover24h || 0) / 1e6).toFixed(1);
          const price = t.last_price != null ? t.last_price : "—";
          const pcnt = Number(t.price24h_pcnt || 0) * 100;
          const pcntCls = pcnt >= 0 ? "pcnt-up" : "pcnt-down";
          const pcntTxt = `${pcnt >= 0 ? "+" : ""}${pcnt.toFixed(2)}%`;
          meta = `<span class="sym-meta">(${turn}M, ${price}, <span class="${pcntCls}">${pcntTxt}</span>)</span>`;
        }
        return `<div class="sym ${active}" data-sym="${sym}" title="${sym}"><span class="sym-name">${sym}</span>${meta}</div>`;
      })
      .join("");
    root.querySelectorAll(".sym").forEach((el) => {
      el.onclick = () => selectSymbol(el.dataset.sym);
    });
  }

  /** Секунды бара ТЕКУЩЕГО ТФ графика (селектор), не сигнального ТФ бота. */
  function barSeconds() {
    return intervalToSeconds(chartInterval());
  }

  /** Снап unix-time к открытию бара графика — LWC маркер обязан совпасть с time свечи. */
  function snapBarTime(ts) {
    const sec = barSeconds();
    const t = Number(ts);
    if (!Number.isFinite(t) || t <= 0) return null;
    return Math.floor(t / sec) * sec;
  }

  function renderSignals(b) {
    const root = $("signals");
    const items = (b.recent_signals || []).slice().reverse();
    if (!items.length) {
      root.innerHTML = '<p class="muted">Пока нет сигналов</p>';
      return;
    }
    root.innerHTML = items
      .map((s) => {
        const prev = s.is_prev ? ' <span class="pill">prev</span>' : "";
        const conf =
          s.confidence != null ? ` · conf=${Number(s.confidence).toFixed(2)}` : "";
        return `
      <div class="signal ${s.side}" data-sym="${s.symbol}" data-ts="${s.signal_timestamp}">
        <div><strong>${s.symbol}</strong> · ${s.side.toUpperCase()} · ${s.label || s.strategy_id}${prev}</div>
        <div class="muted">${s.color}${conf} · LVL: ${(s.lvl_labels || []).join(" ") || "—"} · ${new Date(
          s.signal_timestamp * 1000
        ).toLocaleString()}</div>
      </div>`;
      })
      .join("");
    root.querySelectorAll(".signal").forEach((el) => {
      el.onclick = () => selectSymbol(el.dataset.sym, Number(el.dataset.ts) || null);
    });
  }

  async function refreshPositions() {
    const root = $("positions");
    const meta = $("positions-meta");
    if (!root) return;
    try {
      const data = await api(`/api/bots/${botId}/trades?limit=40`);
      const trades = data.trades || [];
      if (meta) {
        meta.textContent = `open ${data.open_count || 0} · daily PnL ${Number(
          data.daily_pnl || 0
        ).toFixed(2)} USDT`;
      }
      if (!trades.length) {
        root.innerHTML = '<p class="muted">Нет сделок</p>';
        return;
      }
      root.innerHTML = trades
        .map((t) => {
          const pnl =
            t.pnl_usdt != null
              ? ` · pnl ${Number(t.pnl_usdt).toFixed(2)}`
              : t.status === "open"
                ? ` · sl ${t.sl ?? "—"} tp ${t.tp ?? "—"}`
                : "";
          return `<div class="signal ${t.side}" data-sym="${t.symbol}">
            <div><strong>${t.symbol}</strong> · ${t.side.toUpperCase()} · ${t.status}${pnl}</div>
            <div class="muted">${t.mode} · entry ${t.entry_price} · ${t.signal_label || t.strategy_id || ""}${
              t.exit_reason ? " · " + t.exit_reason : ""
            }</div>
          </div>`;
        })
        .join("");
      root.querySelectorAll(".signal").forEach((el) => {
        el.onclick = () => selectSymbol(el.dataset.sym);
      });
    } catch (e) {
      root.innerHTML = `<p class="muted">${e.message}</p>`;
    }
  }

  let eventsAfter = 0;
  async function pollEvents() {
    try {
      const data = await api(`/api/bots/${botId}/events?after=${eventsAfter}&limit=50`);
      const items = data.items || [];
      if (items.length) {
        eventsAfter = data.next || eventsAfter;
        // Обновить bot/signals/positions при новых событиях
        bot = await api(`/api/bots/${botId}`);
        renderSignals(bot);
        renderSymbols(bot);
        if (bot.selected_symbol) applyMarkers(bot.selected_symbol);
        await refreshPositions();
      }
    } catch (_) {
      /* ignore */
    }
  }

  /**
   * Привязка маркера строго к signal_timestamp сделки (время бара сигнала),
   * а не к «последней свече графика» и не к правому краю viewport.
   */
  function resolveMarkerTime(signalTs) {
    const raw = Number(signalTs);
    if (!Number.isFinite(raw) || raw <= 0) return null;
    const timeSet = new Set(candleTimes);
    // 1) точный snap к открытию бара выбранного ТФ
    const snapped = snapBarTime(raw);
    if (snapped != null && timeSet.has(snapped)) return snapped;
    // 2) бар, который СОДЕРЖИТ timestamp сделки (важно на 5m/1h: сделка на 1m внутри бара)
    const sec = barSeconds();
    for (let i = candleTimes.length - 1; i >= 0; i--) {
      const bt = candleTimes[i];
      if (raw >= bt && raw < bt + sec) return bt;
    }
    // 3) ближайший бар слева от сделки
    let best = null;
    for (let i = 0; i < candleTimes.length; i++) {
      if (candleTimes[i] <= raw) best = candleTimes[i];
      else break;
    }
    return best;
  }

  /** Если у маркеров time ещё нет в series — добавляем whitespace/заглушку нельзя;
   *  для open-бара достаточно, что REST/WS уже отдали last. Ничего. */
  function buildTradeMarkers(symbol) {
    const markers = (bot.recent_signals || [])
      .filter((s) => s.symbol === symbol)
      .map((s) => {
        const t = resolveMarkerTime(s.signal_timestamp);
        if (t == null) return null;
        const prev = s.is_prev ? " prev" : "";
        return {
          time: t,
          position: s.side === "long" ? "belowBar" : "aboveBar",
          color: s.side === "long" ? COL_UP : COL_DOWN,
          shape: s.side === "long" ? "arrowUp" : "arrowDown",
          text: `${s.label || s.strategy_id}${prev}`,
        };
      })
      .filter(Boolean);
    // Только маркеры, для которых бар реально есть в данных LWC
    const timeSet = new Set(candleTimes);
    const placed = markers.filter((m) => timeSet.has(m.time));
    placed.sort((a, b) => a.time - b.time || String(a.text).localeCompare(String(b.text)));
    return placed;
  }

  /** LVL-зоны последнего сигнала по символу — горизонтальные price lines. */
  let lvlPriceLines = [];
  function clearLvlZones() {
    if (!candleSeries) return;
    lvlPriceLines.forEach((pl) => {
      try {
        candleSeries.removePriceLine(pl);
      } catch (_) {
        /* ignore */
      }
    });
    lvlPriceLines = [];
  }
  function applyLvlZones(symbol) {
    clearLvlZones();
    if (!candleSeries || !bot) return;
    const sig = [...(bot.recent_signals || [])]
      .reverse()
      .find((s) => s.symbol === symbol && (s.lvl_zones || []).length);
    if (!sig) return;
    (sig.lvl_zones || []).forEach((z) => {
      const zmin = Number(z.zone_min ?? z.min);
      const zmax = Number(z.zone_max ?? z.max);
      const label = (z.label || z.tf || "LVL").toString();
      if (!Number.isFinite(zmin) || !Number.isFinite(zmax)) return;
      const color = "#3d9cf0";
      lvlPriceLines.push(
        candleSeries.createPriceLine({
          price: zmin,
          color,
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: `${label} lo`,
        })
      );
      lvlPriceLines.push(
        candleSeries.createPriceLine({
          price: zmax,
          color,
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: `${label} hi`,
        })
      );
    });
  }

  /**
   * Показать свечу сделки.
   * Live (маркер на forming/last): scrollToRealTime + rightOffset — бар не у правого края.
   * Исторический сигнал: окно вокруг signal_timestamp.
   * Не вызываем fitContent() на всю историю — он прижимает last bar к краю.
   */
  function revealAroundTime(focusTs, markers) {
    if (!chart) return;
    const sec = barSeconds();
    const last = candleTimes.length ? candleTimes[candleTimes.length - 1] : null;
    let center = focusTs != null ? snapBarTime(focusTs) : null;
    if (center == null && markers && markers.length) {
      center = markers[markers.length - 1].time;
    }
    const onLiveBar =
      last != null && center != null && Math.abs(center - last) <= sec;

    try {
      if (center == null || onLiveBar) {
        // Открытая свеча видна; rightOffset даёт воздух справа под маркер
        chart.timeScale().scrollToRealTime();
        return;
      }
      const padLeft = sec * 50;
      const padRight = sec * 12;
      chart.timeScale().setVisibleRange({
        from: center - padLeft,
        to: center + padRight,
      });
    } catch (_) {
      try {
        chart.timeScale().scrollToRealTime();
      } catch (__) {
        /* ignore */
      }
    }
  }

  function applyMarkers(symbol, focusTs) {
    if (!candleSeries || !bot) return [];
    const markers = buildTradeMarkers(symbol);
    // Не затираем маркеры индикаторов: мержим через слой
    if (indLayer && indLayer.getActive().length) {
      indLayer.applyHostMarkers();
    } else {
      candleSeries.setMarkers(markers);
    }
    applyLvlZones(symbol);
    revealAroundTime(focusTs, markers);
    return markers;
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

  function fmtOhlcTime(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    return d.toLocaleString("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  /** Плашка O/H/L/C/Vol как на главной. */
  function paintTooltip(bar) {
    const el = $("chart-ohlc");
    if (!el || !bar) return;
    const up = bar.close >= bar.open;
    el.classList.toggle("up", up);
    el.classList.toggle("down", !up);
    el.innerHTML = `
      <span class="ohlc-time">${fmtOhlcTime(bar.time)}</span>
      <span>O <b>${fmtPrice(bar.open)}</b></span>
      <span>H <b>${fmtPrice(bar.high)}</b></span>
      <span>L <b>${fmtPrice(bar.low)}</b></span>
      <span>C <b>${fmtPrice(bar.close)}</b></span>
      <span>Vol <b>${fmtVol(bar.volume)}</b></span>
    `;
  }

  /** Визуал как dashboard.js: Bybit-палитра, magnet-crosshair, объём. */
  function ensureChart() {
    if (chart) return;
    chart = LightweightCharts.createChart($("chart"), {
      autoSize: false,
      layout: {
        background: { color: "#0b0e11" },
        textColor: "#848e9c",
        fontSize: 12,
        fontFamily: "IBM Plex Sans, Segoe UI, system-ui, sans-serif",
      },
      grid: {
        vertLines: { color: "#1e2329", style: 0 },
        horzLines: { color: "#1e2329", style: 0 },
      },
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
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      handleScale: {
        mouseWheel: true,
        pinch: true,
        axisPressedMouseMove: { time: true, price: true },
        axisDoubleClickReset: true,
      },
    });
    candleSeries = chart.addCandlestickSeries({
      upColor: COL_UP,
      downColor: COL_DOWN,
      borderUpColor: COL_UP,
      borderDownColor: COL_DOWN,
      wickUpColor: COL_UP,
      wickDownColor: COL_DOWN,
      borderVisible: true,
      priceLineVisible: true,
      lastValueVisible: true,
    });
    volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
    });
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
      chart.applyOptions({
        width: el.clientWidth,
        height: el.clientHeight || 480,
      });
    }).observe($("chart"));

    // OsEngine-модалка + TV SMC поверх свечей бота
    if (window.ImpulseChartIndicators && !indLayer) {
      indLayer = window.ImpulseChartIndicators.create({
        chart,
        getCandleSeries: () => candleSeries,
        getChartEl: () => $("chart"),
        storageKey: `impulse_bot_indicators_${botId}`,
        getExtraMarkers: () => {
          const sym = bot && bot.selected_symbol;
          return sym ? buildTradeMarkers(sym) : [];
        },
        onStatus: (st) => {
          const meta = $("chart-meta");
          if (meta) meta.textContent = `${meta.textContent.split(" · ind")[0]} · ${st}`;
        },
      });
    }
  }

  async function loadChart(symbol, focusTs) {
    ensureChart();
    chartFocusTs = focusTs != null ? focusTs : chartFocusTs;
    $("chart-title").textContent = symbol;
    $("chart-meta").textContent = "loading…";
    live.unsubscribe();

    const iv = chartInterval();
    const t0 = performance.now();
    // История один раз через REST; дальше только Bybit public WS (ImpulseLiveKline)
    const rows = await api(
      `/api/market/candles/${encodeURIComponent(symbol)}?interval=${encodeURIComponent(
        iv
      )}&limit=300&refresh=true`
    );
    const loadMs = Math.round(performance.now() - t0);
    historyCount = rows.length;
    candleTimes = rows.map((c) => c.time);
    candleSeries.setData(
      rows.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close }))
    );
    if (volumeSeries) {
      volumeSeries.setData(
        rows.map((c) => ({
          time: c.time,
          value: c.volume || 0,
          color: c.close >= c.open ? "rgba(14, 203, 129, 0.45)" : "rgba(246, 70, 93, 0.45)",
        }))
      );
    }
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
    // Маркеры по signal_timestamp сделки, snap к бару выбранного ТФ
    const markers = applyMarkers(symbol, focusTs != null ? focusTs : chartFocusTs);
    $("chart-meta").textContent = `${historyCount} bars · ${intervalLabel(iv)} · REST ${loadMs}ms · markers ${
      markers ? markers.length : 0
    }`;
    live.subscribe(symbol, iv);
    if (indLayer) indLayer.reload(symbol, iv).catch(() => {});
    // После flex-layout высота холста уже не 480 — подогнать LWC под clientHeight
    requestAnimationFrame(() => {
      const el = $("chart");
      if (chart && el) {
        chart.applyOptions({
          width: el.clientWidth,
          height: el.clientHeight || 480,
        });
      }
    });

    try {
      localStorage.setItem(`impulse_bot_chart_tf_${botId}`, iv);
    } catch (_) {
      /* ignore */
    }
  }

  async function selectSymbol(symbol, focusTs) {
    bot = await api(`/api/bots/${botId}/select-symbol`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ symbol }),
    });
    fillHeader(bot);
    renderSymbols(bot);
    renderSignals(bot);
    await loadChart(symbol, focusTs);
  }

  // Лог скана вынесен на /bots/{id}/log — здесь только события/позиции и лёгкий poll статуса.
  async function pollStatus() {
    try {
      const data = await api(`/api/bots/${botId}/log?after=${logCursor}&limit=1`);
      if (typeof data.next === "number") logCursor = Math.max(logCursor, data.next);
      // HIT в хвосте → обновить сигналы/маркеры
      if (data.items && data.items.some((x) => x.level === "hit")) {
        bot = await api(`/api/bots/${botId}`);
        fillHeader(bot);
        renderSignals(bot);
        if (bot.selected_symbol && candleSeries) {
          applyMarkers(bot.selected_symbol, null);
        }
      } else if (data.status && bot && data.status !== bot.status) {
        bot = await api(`/api/bots/${botId}`);
        fillHeader(bot);
      }
    } catch (_) {
      /* ignore */
    }
  }

  function startLogPolling() {
    if (logTimer) return;
    pollStatus();
    logTimer = setInterval(pollStatus, 1500);
    refreshPositions();
    setInterval(refreshPositions, 5000);
    setInterval(pollEvents, 1200);
  }

  async function refreshBot() {
    bot = await api(`/api/bots/${botId}`);
    fillHeader(bot);
    renderSignals(bot);
    // Тикеры параллельно с графиком — сайдбар с метриками как на главной
    const chartP =
      bot.selected_symbol != null
        ? loadChart(bot.selected_symbol)
        : Promise.resolve();
    await Promise.all([refreshTickers(), chartP]);
  }

  $("btn-universe").onclick = async () => {
    try {
      bot = await api(`/api/bots/${botId}/refresh-universe`, { method: "POST" });
      fillHeader(bot);
      renderSymbols(bot);
      await refreshTickers();
      if (bot.selected_symbol) await loadChart(bot.selected_symbol);
    } catch (e) {
      alert(e.message);
    }
  };

  // Фильтр + Обновить — как на главной (/)
  $("sym-filter").oninput = () => {
    if (bot) renderSymbols(bot);
  };
  $("btn-refresh-tickers").onclick = () => {
    refreshTickers().catch((e) => alert(e.message));
  };

  $("btn-scan").onclick = async () => {
    try {
      const out = await api(`/api/bots/${botId}/scan-once`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      bot = out.bot;
      fillHeader(bot);
      renderSignals(bot);
      if (bot.selected_symbol) await loadChart(bot.selected_symbol);
      await pollStatus();
    } catch (e) {
      alert(e.message);
    }
  };

  // Start: поднимает фоновый scanner (раньше только status=running).
  $("btn-start").onclick = async () => {
    try {
      bot = await api(`/api/bots/${botId}/start`, { method: "POST" });
      fillHeader(bot);
      renderSymbols(bot);
      await pollStatus();
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-stop").onclick = async () => {
    try {
      bot = await api(`/api/bots/${botId}/stop`, { method: "POST" });
      fillHeader(bot);
      await pollStatus();
    } catch (e) {
      alert(e.message);
    }
  };

  // Смена ТФ графика → перезагрузка свечей + маркеры (скан бота не трогаем)
  $("chart-tf").onchange = () => {
    const sym = bot && bot.selected_symbol;
    if (!sym) return;
    loadChart(sym, chartFocusTs).catch((e) => alert(e.message));
  };

  const btnInd = $("btn-ind");
  if (btnInd) {
    btnInd.onclick = () => {
      ensureChart();
      if (indLayer) indLayer.openModal();
    };
  }

  window.addEventListener("beforeunload", () => {
    live.unsubscribe();
    if (logTimer) clearInterval(logTimer);
  });

  // Восстановить последний ТФ графика для этого бота (только WS-совместимые)
  try {
    const savedTf = localStorage.getItem(`impulse_bot_chart_tf_${botId}`);
    if (savedTf && !/^\d+s$/i.test(savedTf)) {
      const opt = [...$("chart-tf").options].find((o) => o.value === savedTf);
      if (opt) $("chart-tf").value = savedTf;
    } else if (savedTf && /^\d+s$/i.test(savedTf)) {
      localStorage.setItem(`impulse_bot_chart_tf_${botId}`, "1");
      $("chart-tf").value = "1";
    }
  } catch (_) {
    /* ignore */
  }

  refreshBot()
    .then(() => startLogPolling())
    .catch((err) => alert(err.message));
})();
