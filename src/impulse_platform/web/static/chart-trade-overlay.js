/**
 * Зона сделки на графике (как на PO/Bybit): заливка вход→TP зелёная, вход→SL красная.
 * Линии: «Вход», «BE — безубыток» (комиссии), «SL», «TP».
 * Координаты из LWC timeToCoordinate / priceToCoordinate — привязка к бару входа и ценам.
 */
(function (global) {
  "use strict";

  const COL_ENTRY = "#f0b90b";
  const COL_BE = "#c084fc"; // фиолетовая линия BE, как акцент Bybit break-even
  const COL_SL = "#f6465d";
  const COL_TP = "#0ecb81";
  const FILL_SL = "rgba(246, 70, 93, 0.18)";
  const FILL_TP = "rgba(14, 203, 129, 0.18)";
  const LABEL_BG = "rgba(11, 14, 17, 0.82)";
  /** Non-VIP Bybit USDT-perp taker (open+close), если в risk не задано иное. */
  const DEFAULT_TAKER_FEE = 0.00055;
  /** Общий ключ: график бота / главная / карточки читают один флаг. */
  const SHOW_BE_KEY = "impulse_show_be";

  let chart = null;
  let series = null;
  let host = null;
  let trades = [];
  let symbol = "";
  let barTimes = [];
  /** id сделки с клика по позиции. Иначе берём открытую или самую свежую. */
  let focusTradeId = "";
  let risk = { sl_percent: 0.35, tp_percent: 0.55, taker_fee_rate: DEFAULT_TAKER_FEE };
  let raf = 0;
  let bound = false;
  /** Повтор, пока LWC ещё не отдал timeToCoordinate / priceToCoordinate (пустой холст на ?focus=). */
  let coordRetries = 0;
  let showBe = loadShowBe();
  let settingsWired = false;
  /**
   * Примитив LWC: draw() вызывается в том же кадре, что и свечи.
   * Отдельный DOM-canvas обновлялся только на subscribeVisibleLogicalRangeChange
   * и на зуме отставал — линии выглядели чужим слоем поверх графика.
   */
  let usingPrimitive = false;
  let requestFrame = null;
  const framePainters = [];
  let drawCount = 0;
  let lastDrawMs = 0;
  /** Hit-box лейбла/линии «Вход» для клика → история сделок (DOM-canvas fallback). */
  let entryHits = [];
  let chartClickWired = false;

  const frameRenderer = {
    draw(target) {
      if (!target || typeof target.useMediaCoordinateSpace !== "function") return;
      // media = CSS-пиксели панели. priceToCoordinate / timeToCoordinate в этих же единицах.
      target.useMediaCoordinateSpace((scope) => {
        const t0 = performance.now();
        const ctx = scope.context;
        const w = scope.mediaSize.width;
        const h = scope.mediaSize.height;
        // Сначала зоны индикаторов, сверху — SL/TP. Холст кадра LWC уже очищен.
        for (let i = 0; i < framePainters.length; i++) {
          try {
            framePainters[i](ctx, w, h);
          } catch (_) {
            /* один слой не должен ронять SL/TP */
          }
        }
        paintTrades(ctx, w, h);
        lastDrawMs = performance.now() - t0;
        drawCount += 1;
      });
    },
  };
  const framePaneView = {
    // Поверх свечей и объёма, внутри той же панели.
    zOrder() {
      return "top";
    },
    renderer() {
      return frameRenderer;
    },
  };
  const framePrimitive = {
    attached(param) {
      requestFrame = param && param.requestUpdate;
    },
    detached() {
      requestFrame = null;
    },
    updateAllViews() {},
    // Один и тот же массив: LWC кэширует paneViews по ссылке.
    paneViews() {
      return [framePaneView];
    },
  };

  global.ImpulseChartFrame = {
    /** Доп. рисование в том же кадре (SMC и т.п.). */
    onFrame(fn) {
      if (typeof fn === "function" && framePainters.indexOf(fn) < 0) framePainters.push(fn);
    },
    requestUpdate() {
      if (requestFrame) {
        try {
          requestFrame();
        } catch (_) {
          /* chart already disposed */
        }
      }
    },
    stats() {
      return { drawCount, lastDrawMs, usingPrimitive };
    },
  };

  function loadShowBe() {
    try {
      const v = localStorage.getItem(SHOW_BE_KEY);
      if (v === "0" || v === "false" || v === "off") return false;
    } catch (_) {
      /* private mode */
    }
    return true; // по умолчанию линия BE включена
  }

  function getShowBe() {
    return !!showBe;
  }

  function setShowBe(on) {
    showBe = !!on;
    try {
      localStorage.setItem(SHOW_BE_KEY, showBe ? "1" : "0");
    } catch (_) {
      /* ignore */
    }
    // Карточки и другие вкладки подхватывают тот же флаг.
    try {
      window.dispatchEvent(new CustomEvent("impulse-show-be", { detail: { showBe } }));
    } catch (_) {
      /* ignore */
    }
    schedulePaint();
  }

  function ensureCanvas() {
    if (!host) return null;
    let canvas = host.querySelector('canvas[data-trade-overlay="1"]');
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvas.dataset.tradeOverlay = "1";
      canvas.style.cssText =
        "position:absolute;inset:0;width:100%;height:100%;pointer-events:none;display:block;z-index:5;";
      host.appendChild(canvas);
    }
    return canvas;
  }

  function fitCanvas(canvas, cssW, cssH) {
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.max(1, Math.floor(cssW * dpr));
    const h = Math.max(1, Math.floor(cssH * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return ctx;
  }

  /** Snap unix к бару, который лежит в данных серии (иначе LWC даёт null). */
  function snapTime(ts) {
    const raw = Number(ts);
    if (!Number.isFinite(raw) || raw <= 0) return null;
    if (!barTimes.length) return raw;
    if (barTimes.indexOf(raw) >= 0) return raw;
    let best = null;
    for (let i = 0; i < barTimes.length; i++) {
      if (barTimes[i] <= raw) best = barTimes[i];
      else break;
    }
    return best != null ? best : barTimes[0];
  }

  /**
   * Визуальный якорь зоны/маркера: wall-clock entry_ts → open минутной свечи.
   * entry_bar_time в БД не трогаем — это бар сигнала; на графике зона должна
   * совпадать с «активна ~N мин», а не с сигналом на 15–20 свечей раньше.
   */
  function zoneEntryTime(trade) {
    const ts = Number(trade && trade.entry_ts);
    if (Number.isFinite(ts) && ts > 0) return Math.floor(ts / 60) * 60;
    const bar = Number(trade && trade.entry_bar_time);
    return Number.isFinite(bar) && bar > 0 ? bar : null;
  }

  /** Лейбл линии входа: «Вход (a8722958-425)» — id из сделки, без удлинения UUID. */
  function entryLineLabel(trade) {
    const s = String((trade && trade.id) || "").trim();
    if (!s) return "Вход";
    const sid = s.length > 14 ? s.slice(0, 8) : s;
    return `Вход (${sid})`;
  }

  function fmtSignedPct(n, digits) {
    if (!Number.isFinite(n)) return "";
    const d = digits != null ? digits : 2;
    const m = Math.pow(10, d);
    const v = Math.round(n * m) / m;
    if (v === 0) return "0%";
    return (v > 0 ? "+" : "") + String(v) + "%";
  }

  /** Доля SL/TP от входа: сначала цены сделки, иначе risk.sl_percent / tp_percent. */
  function pctFromEntry(entry, level, fallbackAbs, towardDown) {
    if (Number.isFinite(entry) && entry > 0 && Number.isFinite(level) && level > 0) {
      return ((level - entry) / entry) * 100;
    }
    const abs = Math.abs(Number(fallbackAbs));
    if (!Number.isFinite(abs) || abs <= 0) return NaN;
    return towardDown ? -abs : abs;
  }

  function slLabel(trade, entry, sl) {
    const long = String(trade.side) !== "short";
    const pct = pctFromEntry(entry, sl, risk.sl_percent, long);
    const tail = fmtSignedPct(pct);
    // Если SL уже перенесён на BE/вход — помечаем как на Bybit после lock.
    let lock = "";
    if (trade.sl_be_moved || Number(trade.sl_be_step) >= 1) {
      const step = Number(trade.sl_be_step) || 0;
      lock = step >= 2 ? " · SL→BE" : " · SL→вход";
    }
    return tail ? `SL — стоп-лосс ${tail}${lock}` : `SL — стоп-лосс${lock}`;
  }

  function tpLabel(trade, entry, tp) {
    const long = String(trade.side) !== "short";
    const pct = pctFromEntry(entry, tp, risk.tp_percent, !long);
    const tail = fmtSignedPct(pct);
    return tail ? `TP — тейк-профит ${tail}` : "TP — тейк-профит";
  }

  function feeRate() {
    const n = Number(risk && risk.taker_fee_rate);
    return Number.isFinite(n) && n >= 0 ? n : DEFAULT_TAKER_FEE;
  }

  /**
   * Цена безубыточности Bybit-style (USDT perp): учитываем open+close taker.
   * Long:  entry × (1+f)/(1−f)   Short: entry × (1−f)/(1+f)
   * Если у сделки уже есть break_even / breakeven_price — берём её.
   */
  function breakEvenPrice(trade, entry) {
    const raw = trade.break_even ?? trade.breakeven_price ?? trade.breakEvenPrice;
    const fromTrade = Number(raw);
    if (Number.isFinite(fromTrade) && fromTrade > 0) return fromTrade;
    if (!Number.isFinite(entry) || entry <= 0) return NaN;
    const f = feeRate();
    if (!(f > 0) || f >= 1) return entry;
    const long = String(trade.side) !== "short";
    return long ? (entry * (1 + f)) / (1 - f) : (entry * (1 - f)) / (1 + f);
  }

  function beLabel(trade, entry, be) {
    // 3 знака: сдвиг BE ~0.11% при fee 0.055%×2, иначе округляется в «0%».
    const pct = pctFromEntry(entry, be, NaN, String(trade.side) === "short");
    const feePct = Math.round(feeRate() * 100000) / 1000; // 0.055
    const feeTail = feePct ? ` · fee ${feePct}%×2` : "";
    const move = fmtSignedPct(pct, 3);
    return move ? `BE — безубыток ${move}${feeTail}` : `BE — безубыток${feeTail}`;
  }

  /** Рисует лейбл; возвращает box {x,y,w,h} для hit-test клика. */
  function drawLabel(ctx, text, x, y, color) {
    const t = String(text || "");
    if (!t || ![x, y].every(Number.isFinite)) return null;
    ctx.font = "700 11px IBM Plex Sans, Segoe UI, system-ui, sans-serif";
    ctx.textBaseline = "middle";
    ctx.textAlign = "left";
    const tw = ctx.measureText(t).width;
    const th = 16;
    const padX = 5;
    const w = tw + padX * 2;
    ctx.fillStyle = LABEL_BG;
    if (typeof ctx.roundRect === "function") {
      ctx.beginPath();
      ctx.roundRect(x, y - th / 2, w, th, 3);
      ctx.fill();
    } else {
      ctx.fillRect(x, y - th / 2, w, th);
    }
    ctx.fillStyle = color;
    ctx.fillText(t, x + padX, y);
    return { x, y, w, h: th };
  }

  /** URL истории с подсветкой сделки: /bots/trades?bot_id=&trade_id=. */
  function historyUrl(trade) {
    const tid = String((trade && trade.id) || "").trim();
    if (!tid) return null;
    const q = new URLSearchParams();
    const bid = String((trade && trade.bot_id) || "").trim();
    if (bid) q.set("bot_id", bid);
    q.set("trade_id", tid);
    return `/bots/trades?${q}`;
  }

  function goTradeHistory(trade) {
    const url = historyUrl(trade);
    if (url) location.href = url;
  }

  /** Клик по маркеру/бару входа или лейблу «Вход (id)» → история этой сделки. */
  function wireClicks() {
    if (!chart || chartClickWired) return;
    chartClickWired = true;
    chart.subscribeClick((param) => {
      if (!param || param.time == null) return;
      // Unix-sec (наш 1m); business-day объекты LWC не используем.
      if (typeof param.time === "object") return;
      const tSec = Number(param.time);
      if (!Number.isFinite(tSec) || tSec <= 0) return;
      const step = barTimes.length > 1 ? Number(barTimes[1]) - Number(barTimes[0]) : 60;
      const rows = tradesForSymbol();
      for (let i = 0; i < rows.length; i++) {
        const t = rows[i];
        const tm = snapTime(zoneEntryTime(t));
        if (tm == null) continue;
        if (Math.abs(Number(tm) - tSec) <= Math.max(1, step)) {
          goTradeHistory(t);
          return;
        }
      }
    });
    if (host) {
      host.addEventListener("click", (ev) => {
        // Primitive рисует внутри LWC — hit DOM-canvas не нужен (subscribeClick выше).
        if (usingPrimitive) return;
        const rect = host.getBoundingClientRect();
        const x = ev.clientX - rect.left;
        const y = ev.clientY - rect.top;
        for (let i = entryHits.length - 1; i >= 0; i--) {
          const h = entryHits[i];
          const onLabel =
            x >= h.x0 && x <= h.x1 && y >= h.y0 && y <= h.y1;
          const onLine =
            Number.isFinite(h.lineY) &&
            Math.abs(y - h.lineY) <= 7 &&
            x >= h.lineX0 &&
            x <= h.lineX1;
          if (onLabel || onLine) {
            ev.preventDefault();
            ev.stopPropagation();
            goTradeHistory(h.trade);
            return;
          }
        }
      });
    }
  }

  function drawHLine(ctx, x1, x2, y, color) {
    if (![x1, x2, y].every(Number.isFinite)) return;
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    // Вход — сплошная; BE — чаще штрих; SL/TP — пунктир.
    if (color === COL_ENTRY) ctx.setLineDash([]);
    else if (color === COL_BE) ctx.setLineDash([3, 3]);
    else ctx.setLineDash([6, 4]);
    ctx.beginPath();
    ctx.moveTo(Math.min(x1, x2), y);
    ctx.lineTo(Math.max(x1, x2), y);
    ctx.stroke();
    ctx.setLineDash([]);
  }

  function tradesForSymbol() {
    const s = String(symbol || "").toUpperCase();
    const all = (trades || []).filter((t) => String(t.symbol || "").toUpperCase() === s);
    // Deep-link / клик по карточке: только эта сделка.
    if (focusTradeId) {
      const picked = all.filter((t) => String(t.id) === String(focusTradeId));
      if (picked.length) return picked;
    }
    const open = all.filter((t) => t.status === "open");
    if (open.length) {
      // Без явного focus — одна самая свежая open, не все позиции на символе.
      open.sort((a, b) => Number(b.entry_ts || 0) - Number(a.entry_ts || 0));
      return open.slice(0, 1);
    }
    return all.slice(0, 1);
  }

  /** Зона сделки в уже подготовленный context (кадр LWC или запасной canvas). */
  function paintTrades(ctx, cssW, cssH) {
    if (!chart || !series || !ctx) return;
    const ts = chart.timeScale();
    const t2x = (t) => ts.timeToCoordinate(t);
    const p2y = (p) => series.priceToCoordinate(p);
    const lastT = barTimes.length ? barTimes[barTimes.length - 1] : null;
    const rows = tradesForSymbol();
    entryHits = [];
    let drew = 0;

    for (let i = 0; i < rows.length; i++) {
      const t = rows[i];
      // Цена линии — только trade.entry_price (для dry_run = signal.close в БД).
      // Не берём OHLC бара якоря: иначе time=entry_ts и price=close бара сигнала разъедутся.
      const entry = Number(t.entry_price);
      // После SL→BE на closed short/long текущий sl может быть «не с той стороны»;
      // для зоны предпочитаем initial_sl, если он есть и валиден к стороне.
      let sl = t.sl != null ? Number(t.sl) : NaN;
      const initialSl = t.initial_sl != null ? Number(t.initial_sl) : NaN;
      const tp = t.tp != null ? Number(t.tp) : NaN;
      if (!Number.isFinite(entry) || entry <= 0) continue;
      if (Number.isFinite(initialSl) && initialSl > 0) {
        const long = String(t.side) !== "short";
        const initOk = long ? initialSl < entry : initialSl > entry;
        const curOk =
          Number.isFinite(sl) && sl > 0 && (long ? sl < entry : sl > entry);
        if (initOk && !curOk) sl = initialSl;
      }
      // Якорь заливки/линий = entry_ts→1m, не entry_bar_time сигнала.
      const t0 = snapTime(zoneEntryTime(t));
      if (t0 == null) continue;
      let t1 = lastT;
      if (t.status === "closed" && (t.exit_ts || t.exit_bar_time)) {
        t1 = snapTime(t.exit_bar_time || t.exit_ts) || t1;
      }
      if (t1 == null) t1 = t0;
      // Выход часто пишется временем открытия того же бара, что и вход.
      // Зона схлопывается в точку, SL/TP не читаются. Держим минимум ~15 баров.
      if (!(t1 > t0) && barTimes.length > 1) {
        const step = barTimes[1] - barTimes[0];
        const minEnd = t0 + step * 15;
        t1 = lastT != null ? Math.min(lastT, minEnd) : minEnd;
      }
      let x1 = t2x(t0);
      let x2 = t2x(t1);
      const yE = p2y(entry);
      if (![yE].every(Number.isFinite)) continue;
      // Вход левее загруженного окна — не рисуем обрубок у края «давней» сделки.
      if (!Number.isFinite(x1)) continue;
      if (!Number.isFinite(x2)) x2 = cssW;
      if (x2 < x1) {
        const tmp = x1;
        x1 = x2;
        x2 = tmp;
      }
      const w = Math.max(8, x2 - x1 + 6);

      if (Number.isFinite(tp)) {
        const yT = p2y(tp);
        if (Number.isFinite(yT)) {
          const top = Math.min(yE, yT);
          const h = Math.max(2, Math.abs(yT - yE));
          ctx.fillStyle = FILL_TP;
          ctx.fillRect(x1, top, w, h);
          drawHLine(ctx, x1, x1 + w, yT, COL_TP);
          drawLabel(ctx, tpLabel(t, entry, tp), x1 + 6, yT, COL_TP);
        }
      }
      if (Number.isFinite(sl)) {
        const yS = p2y(sl);
        if (Number.isFinite(yS)) {
          const top = Math.min(yE, yS);
          const h = Math.max(2, Math.abs(yS - yE));
          ctx.fillStyle = FILL_SL;
          ctx.fillRect(x1, top, w, h);
          drawHLine(ctx, x1, x1 + w, yS, COL_SL);
          drawLabel(ctx, slLabel(t, entry, sl), x1 + 6, yS, COL_SL);
        }
      }
      drawHLine(ctx, x1, x1 + w, yE, COL_ENTRY);
      const entryBox = drawLabel(ctx, entryLineLabel(t), x1 + 6, yE, COL_ENTRY);
      // Hit-zone для клика «Вход (id)» / линии входа → /bots/trades?trade_id=.
      if (t && t.id) {
        const hit = {
          trade: t,
          lineY: yE,
          lineX0: x1,
          lineX1: x1 + w,
          x0: x1,
          y0: yE - 8,
          x1: x1 + w,
          y1: yE + 8,
        };
        if (entryBox) {
          hit.x0 = entryBox.x;
          hit.y0 = entryBox.y - entryBox.h / 2;
          hit.x1 = entryBox.x + entryBox.w;
          hit.y1 = entryBox.y + entryBox.h / 2;
        }
        entryHits.push(hit);
      }

      // Безубыток — опционально (шестерёнка на тулбаре графика → impulse_show_be).
      if (showBe) {
        const be = breakEvenPrice(t, entry);
        if (Number.isFinite(be) && Math.abs(be - entry) / entry > 1e-8) {
          const yB = p2y(be);
          if (Number.isFinite(yB)) {
            drawHLine(ctx, x1, x1 + w, yB, COL_BE);
            // Чуть смещаем лейбл, если BE почти на входе по пикселям.
            const labelY = Math.abs(yB - yE) < 10 ? yB + (yB >= yE ? 12 : -12) : yB;
            drawLabel(ctx, beLabel(t, entry, be), x1 + 6, labelY, COL_BE);
          }
        }
      }
      drew += 1;
    }
    // Первый кадр после setData часто без координат — повторяем, иначе зона «пропала».
    if (rows.length && !drew && coordRetries < 12) {
      coordRetries += 1;
      setTimeout(schedulePaint, 24 * coordRetries);
    } else if (drew) {
      coordRetries = 0;
    }
  }

  /** Запасной путь, если attachPrimitive недоступен: свой canvas поверх #chart. */
  function paintDom() {
    if (!host || !chart || !series) return;
    const canvas = ensureCanvas();
    if (!canvas) return;
    const cssW = Math.max(1, host.clientWidth || 1);
    const cssH = Math.max(1, host.clientHeight || 1);
    const ctx = fitCanvas(canvas, cssW, cssH);
    ctx.clearRect(0, 0, cssW, cssH);
    for (let i = 0; i < framePainters.length; i++) {
      try {
        framePainters[i](ctx, cssW, cssH);
      } catch (_) {
        /* ignore */
      }
    }
    paintTrades(ctx, cssW, cssH);
  }

  function schedulePaint() {
    // Кадр графика сам вызовет draw(). Отдельный rAF здесь снова отставал бы на жест.
    if (usingPrimitive && requestFrame) {
      try {
        requestFrame();
      } catch (_) {
        /* ignore */
      }
      return;
    }
    if (raf) return;
    raf = requestAnimationFrame(() => {
      raf = 0;
      paintDom();
    });
  }

  function bind(opts) {
    chart = opts && opts.chart;
    series = opts && opts.series;
    host = opts && opts.host;
    if (!chart || !series || !host || bound) {
      schedulePaint();
      return;
    }
    bound = true;
    if (typeof series.attachPrimitive === "function") {
      try {
        series.attachPrimitive(framePrimitive);
        usingPrimitive = true;
        // Старый DOM-canvas оставлял «плавающий» слой при зуме — убираем.
        const stale = host.querySelector('canvas[data-trade-overlay="1"]');
        if (stale) stale.remove();
      } catch (_) {
        usingPrimitive = false;
      }
    }
    if (!usingPrimitive) {
      chart.timeScale().subscribeVisibleLogicalRangeChange(schedulePaint);
      if (typeof ResizeObserver !== "undefined") {
        new ResizeObserver(schedulePaint).observe(host);
      }
    }
    // Клик по входу / маркеру → история сделок с ?trade_id=.
    wireClicks();
    schedulePaint();
  }

  function setState(opts) {
    trades = (opts && opts.trades) || [];
    symbol = (opts && opts.symbol) || "";
    barTimes = (opts && opts.times) || [];
    focusTradeId = (opts && opts.tradeId) || "";
    if (opts && opts.risk) {
      const fee = Number(opts.risk.taker_fee_rate);
      risk = {
        sl_percent: Number(opts.risk.sl_percent),
        tp_percent: Number(opts.risk.tp_percent),
        taker_fee_rate: Number.isFinite(fee) && fee >= 0 ? fee : DEFAULT_TAKER_FEE,
      };
    }
    schedulePaint();
  }

  /** Для autoscale графика: entry/SL/TP/(BE если включён). */
  function levelPrices(trade) {
    if (!trade) return [];
    const entry = Number(trade.entry_price);
    const out = [];
    if (Number.isFinite(entry) && entry > 0) out.push(entry);
    let sl = trade.sl != null ? Number(trade.sl) : NaN;
    const initialSl = trade.initial_sl != null ? Number(trade.initial_sl) : NaN;
    const tp = trade.tp != null ? Number(trade.tp) : NaN;
    if (Number.isFinite(entry) && entry > 0 && Number.isFinite(initialSl) && initialSl > 0) {
      const long = String(trade.side) !== "short";
      const initOk = long ? initialSl < entry : initialSl > entry;
      const curOk = Number.isFinite(sl) && sl > 0 && (long ? sl < entry : sl > entry);
      if (initOk && !curOk) sl = initialSl;
    }
    if (Number.isFinite(sl) && sl > 0) out.push(sl);
    if (Number.isFinite(tp) && tp > 0) out.push(tp);
    if (showBe) {
      const be = breakEvenPrice(trade, entry);
      if (Number.isFinite(be) && be > 0) out.push(be);
    }
    return out;
  }

  /**
   * Шестерёнка на тулбаре графика (главная / бот): панель с чекбоксом BE.
   * HTML: #chart-gear + #chart-display-settings + #chart-show-be.
   */
  function wireDisplaySettings(opts) {
    const gear =
      (opts && opts.gear) || document.getElementById("chart-gear");
    const panel =
      (opts && opts.panel) || document.getElementById("chart-display-settings");
    const cb =
      (opts && opts.checkbox) || document.getElementById("chart-show-be");
    if (!gear || !panel || !cb || settingsWired) {
      // Уже привязано — только синхронизируем чекбокс с актуальной pref.
      if (cb) cb.checked = showBe;
      return;
    }
    settingsWired = true;
    showBe = loadShowBe();
    cb.checked = showBe;

    function setOpen(open) {
      panel.hidden = !open;
      gear.classList.toggle("is-on", open);
      gear.setAttribute("aria-expanded", open ? "true" : "false");
    }

    gear.addEventListener("click", (ev) => {
      ev.stopPropagation();
      setOpen(!!panel.hidden);
    });
    cb.addEventListener("change", () => {
      setShowBe(!!cb.checked);
    });
    // Клик вне панели закрывает попап (как у стакана).
    document.addEventListener("click", (ev) => {
      if (panel.hidden) return;
      const t = ev.target;
      if (panel.contains(t) || gear.contains(t)) return;
      setOpen(false);
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && !panel.hidden) setOpen(false);
    });
    // Синхрон с другой вкладкой / карточками.
    window.addEventListener("storage", (ev) => {
      if (ev.key !== SHOW_BE_KEY) return;
      showBe = loadShowBe();
      cb.checked = showBe;
      schedulePaint();
    });
  }

  /** Маркер стрелки на баре входа — та же сделка, что и заливка (tradesForSymbol). */
  function markers() {
    const out = [];
    const timeSet = new Set(barTimes);
    tradesForSymbol().forEach((t) => {
      // Тот же якорь, что и заливка зоны (entry_ts→1m).
      const tm = snapTime(zoneEntryTime(t));
      if (tm == null || (timeSet.size && !timeSet.has(tm))) return;
      const long = String(t.side) === "long";
      out.push({
        time: tm,
        position: long ? "belowBar" : "aboveBar",
        color: long ? COL_TP : COL_SL,
        shape: long ? "arrowUp" : "arrowDown",
        text: entryLineLabel(t),
      });
    });
    return out;
  }

  function clear() {
    trades = [];
    schedulePaint();
  }

  global.ImpulseTradeOverlay = {
    bind,
    setState,
    markers,
    paint: schedulePaint,
    clear,
    breakEvenPrice,
    levelPrices,
    getShowBe,
    setShowBe,
    wireDisplaySettings,
    historyUrl,
    goTradeHistory,
    SHOW_BE_KEY,
  };
})(window);
