/**
 * Вертикальные объёмы стакана на графике (как Volume Data / DOM у прайс-оси в MetaScalp).
 *
 * Рисует горизонтальные бары, выровненные по цене через priceToCoordinate:
 *  — слева от оси: серые/оранжевые бары footprint-кластеров (если есть);
 *  — справа от оси: ask (красный) / bid (зелёный) из live order book;
 *  — плотности (tier) подсвечивают сильные уровни оранжевым.
 *
 * Данные приходят событием `impulse-orderbook-chart` из live-orderbook.js.
 * Рисование — в том же кадре LWC, что свечи (ImpulseChartFrame.onFrame).
 */
(function (global) {
  "use strict";

  const SHOW_KEY = "impulse_book_chart_vol";
  /* Более плотные цвета — на XAU/тёмном фоне alpha 0.38 почти не видно */
  const COL_ASK = "rgba(246, 70, 93, 0.88)";
  const COL_BID = "rgba(14, 203, 129, 0.88)";
  const COL_ASK_SOFT = "rgba(246, 70, 93, 0.55)";
  const COL_BID_SOFT = "rgba(14, 203, 129, 0.55)";
  const COL_CLUSTER = "rgba(148, 163, 184, 0.55)";
  const COL_DENSITY = [
    "rgba(226, 184, 60, 0.55)",
    "rgba(232, 128, 48, 0.65)",
    "rgba(220, 64, 140, 0.72)",
    "rgba(168, 96, 255, 0.78)",
  ];
  const COL_AXIS = "rgba(132, 142, 156, 0.35)";
  const COL_LABEL = "rgba(132, 142, 156, 0.85)";

  let chart = null;
  let series = null;
  let host = null;
  let getLastPrice = null; // () => number — last close с dashboard/bot
  let payload = null;
  let enabled = true;
  /** Глобальный /settings ui_show_orderbook: false гасит DOM на графике, не трогая чекбокс стакана. */
  let globalGate = true;
  let hooked = false;
  let listening = false;
  let viewportBound = false;
  let viewportTimer = 0;
  /** setInterval id — гасим при globalGate=false, чтобы не пульсировать зря. */
  let viewportPulseId = 0;
  let lastViewportKey = "";
  /** Последний viewport (для Y, если priceToCoordinate → null, бывает на XAU) */
  let lastViewport = null;

  function loadEnabled() {
    try {
      const v = localStorage.getItem(SHOW_KEY);
      if (v === "0" || v === "false") return false;
    } catch (_) {
      /* ignore */
    }
    return true;
  }

  /**
   * Шаг агрегации под видимый диапазон: на широком зуме tick 0.1 → бары 1px.
   * Берём цену на ~4px высоты, чтобы профиль читался как в MetaScalp.
   */
  function paintBucketStep(rawStep) {
    const base = Number(rawStep) > 0 ? Number(rawStep) : 0.1;
    try {
      const mid = payload && payload.mid > 0 ? payload.mid : null;
      if (!mid) {
        if (lastViewport && lastViewport.pxPerPrice > 0) {
          const want = 4 / lastViewport.pxPerPrice;
          return base * Math.max(1, Math.ceil(want / base));
        }
        return base;
      }
      const y0 = priceToY(mid);
      const y1 = priceToY(mid * 1.001);
      if (y0 == null || y1 == null) {
        if (lastViewport && lastViewport.pxPerPrice > 0) {
          const want = 4 / lastViewport.pxPerPrice;
          return base * Math.max(1, Math.ceil(want / base));
        }
        return base;
      }
      const pxPerPct = Math.abs(y1 - y0) / 0.001;
      if (!(pxPerPct > 0)) return base;
      // Хотим ~4px на бар → цена на 4px
      const pricePerPx = mid / pxPerPct;
      const want = pricePerPx * 4;
      // Округляем вверх к кратному tick
      const n = Math.max(1, Math.ceil(want / base));
      return base * n;
    } catch (_) {
      return base;
    }
  }

  /**
   * Цена → Y в media-координатах панели.
   * Сначала LWC priceToCoordinate; если null (XAU/смена пары) — линейно по viewport.
   */
  function priceToY(price) {
    if (!(price > 0)) return null;
    if (series) {
      try {
        const y = series.priceToCoordinate(price);
        if (y != null && Number.isFinite(y)) return y;
      } catch (_) {
        /* fall through */
      }
    }
    const vp = lastViewport;
    if (!vp || !(vp.top > vp.bottom)) return null;
    if (vp.yTop == null || vp.yBot == null) return null;
    const t = (vp.top - price) / (vp.top - vp.bottom);
    return vp.yTop + t * (vp.yBot - vp.yTop);
  }

  /** Суммируем уровни в бакеты (один бар ≈ несколько тиков на широком зуме). */
  function bucketLevels(rows, step) {
    const acc = new Map();
    (rows || []).forEach((r) => {
      if (!r || !(r.price > 0)) return;
      const px = Math.round(r.price / step) * step;
      let cur = acc.get(px);
      if (!cur) {
        cur = { price: px, shown: 0, cluster: 0, tier: -1 };
        acc.set(px, cur);
      }
      cur.shown += Number(r.shown) || 0;
      cur.cluster += Number(r.cluster) || 0;
      const t = typeof r.tier === "number" ? r.tier : -1;
      if (t > cur.tier) cur.tier = t;
    });
    return Array.from(acc.values());
  }

  function paintIntoFrame(ctx, w, h) {
    if (!globalGate || !enabled || !payload || !payload.enabled) return;
    if (!series || !chart) return;
    const rawAsks = payload.asks || [];
    const rawBids = payload.bids || [];
    if (!rawAsks.length && !rawBids.length) return;

    // Мало уровней (XAU после группировки) — не укрупняем дальше, рисуем как есть
    const rawStep = Number(payload.step) || Number(payload.tick) || 0.1;
    const few = rawAsks.length + rawBids.length < 16;
    const step = few ? rawStep : paintBucketStep(rawStep);
    const asks = few ? rawAsks.slice() : bucketLevels(rawAsks, step);
    const bids = few ? rawBids.slice() : bucketLevels(rawBids, step);

    let maxShown = 0;
    let maxCluster = 0;
    asks.concat(bids).forEach((r) => {
      if (r.shown > maxShown) maxShown = r.shown;
      if (r.cluster > maxCluster) maxCluster = r.cluster;
    });
    if (!(maxShown > 0)) maxShown = 1;

    // Полоса справа у прайс-оси шире — на XAU бары иначе теряются
    const bandW = Math.max(110, Math.min(280, w * 0.26));
    const rightPad = 2;
    const axisX = w - rightPad - bandW * 0.4;
    const bookMaxW = bandW * 0.42;
    const clusterMaxW = bandW * 0.55;
    // Высота бара: минимум 4px; при редких уровнях — толще
    let barH = few ? 8 : 6;
    const midPx = payload.mid || (asks[0] && asks[0].price) || (bids[0] && bids[0].price);
    if (midPx > 0) {
      const y0 = priceToY(midPx);
      const y1 = priceToY(midPx + step);
      if (y0 != null && y1 != null) {
        barH = Math.max(few ? 5 : 3, Math.min(18, Math.abs(y1 - y0) * 0.95));
      } else if (lastViewport && lastViewport.pxPerPrice > 0) {
        barH = Math.max(4, Math.min(18, lastViewport.pxPerPrice * step * 0.95));
      }
    }
    const half = barH / 2;

    ctx.save();
    // Вертикальная ось профиля
    ctx.strokeStyle = COL_AXIS;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(axisX + 0.5, 8);
    ctx.lineTo(axisX + 0.5, h - 22);
    ctx.stroke();

    function drawLevel(lvl, side) {
      if (!lvl || !(lvl.price > 0)) return;
      const y = priceToY(lvl.price);
      if (y == null || y < -20 || y > h + 20) return;
      const shown = Number(lvl.shown) || 0;
      const ratio = Math.min(1, shown / maxShown);
      // Минимум ширины 4px — иначе на XAU тонкие уровни пропадают
      const bookW = Math.max(ratio > 0 ? 4 : 0, bookMaxW * Math.pow(ratio, 0.45));
      const tier = typeof lvl.tier === "number" ? lvl.tier : -1;

      // Левое крыло: footprint-кластера, иначе зеркало объёма стакана (как VP в MS)
      const cl = Number(lvl.cluster) || 0;
      let leftW = 0;
      let leftFill = COL_CLUSTER;
      if (cl > 0 && maxCluster > 0) {
        leftW = Math.max(4, clusterMaxW * Math.pow(Math.min(1, cl / maxCluster), 0.45));
        if (tier >= 0 && payload.densityOn) leftFill = COL_DENSITY[Math.min(3, tier)];
      } else if (ratio > 0) {
        leftW = Math.max(3, clusterMaxW * 0.9 * Math.pow(ratio, 0.45));
        if (tier >= 0 && payload.densityOn) leftFill = COL_DENSITY[Math.min(3, tier)];
      }
      if (leftW > 0) {
        ctx.fillStyle = leftFill;
        ctx.fillRect(axisX - leftW, y - half, leftW, barH);
      }

      // Правое крыло: ask (красный) / bid (зелёный); плотности перекрывают цветом tier
      if (bookW > 0) {
        let fill;
        if (tier >= 0 && payload.densityOn) {
          fill = COL_DENSITY[Math.min(3, tier)];
        } else if (side === "ask") {
          fill = ratio > 0.2 ? COL_ASK : COL_ASK_SOFT;
        } else {
          fill = ratio > 0.2 ? COL_BID : COL_BID_SOFT;
        }
        ctx.fillStyle = fill;
        ctx.fillRect(axisX + 1, y - half, bookW, barH);
      }
    }

    asks.forEach((l) => drawLevel(l, "ask"));
    bids.forEach((l) => drawLevel(l, "bid"));

    // Подпись как на скрине MetaScalp: «Volume Data · Nс»
    const tf = payload.clusterTfSec || 0;
    const label = tf > 0 ? "Volume Data · " + tf + "с" : "Volume Data · DOM";
    ctx.font = "11px IBM Plex Sans, Segoe UI, system-ui, sans-serif";
    ctx.fillStyle = COL_LABEL;
    ctx.textAlign = "right";
    ctx.textBaseline = "bottom";
    ctx.fillText(label, w - 8, h - 8);

    ctx.restore();
  }

  function requestPaint() {
    const frame = global.ImpulseChartFrame;
    if (frame && typeof frame.requestUpdate === "function") {
      try {
        frame.requestUpdate();
      } catch (_) {
        /* ignore */
      }
    }
  }

  function onBookEvent(ev) {
    if (!globalGate) return;
    const d = ev && ev.detail;
    if (!d) return;
    // Чекбокс «объёмы на графике» выкл — игнорируем кадры (кроме clear).
    if (!loadEnabled() && d.enabled) return;
    // Пустой кадр той же пары не затирает последний хороший снимок (гонка seed/WS)
    if (
      d.enabled &&
      payload &&
      payload.symbol &&
      d.symbol === payload.symbol &&
      !(d.asks && d.asks.length) &&
      !(d.bids && d.bids.length) &&
      ((payload.asks && payload.asks.length) || (payload.bids && payload.bids.length))
    ) {
      requestPaint();
      return;
    }
    payload = d;
    // Чекбокс в настройках стакана пишет тот же ключ — синхронизируем флаг
    enabled = !!d.enabled && loadEnabled();
    // На главной ImpulseChartFrame может появиться чуть позже bind — дотягиваем хук
    ensureHook();
    requestPaint();
  }

  function ensureHook() {
    if (hooked) return;
    const frame = global.ImpulseChartFrame;
    if (!frame || typeof frame.onFrame !== "function") return;
    frame.onFrame(paintIntoFrame);
    hooked = true;
  }

  /**
   * Читаем видимый ценовой диапазон свечей + last price.
   * Стакан слушает `impulse-chart-viewport` и ставит середину/шаг.
   */
  function readViewport() {
    if (!series || !host) return null;
    const h = host.clientHeight || 0;
    if (h < 40) return null;
    // Ниже ~78% — зона объёма; для масштаба стакана берём только ценовую часть
    const yTop = 8;
    const yBot = Math.max(yTop + 20, h * 0.78);
    let top;
    let bottom;
    try {
      top = series.coordinateToPrice(yTop);
      bottom = series.coordinateToPrice(yBot);
    } catch (_) {
      return null;
    }
    if (top == null || bottom == null) return null;
    if (!(top > 0) || !(bottom > 0)) return null;
    let last = 0;
    if (typeof getLastPrice === "function") {
      try {
        last = Number(getLastPrice()) || 0;
      } catch (_) {
        last = 0;
      }
    }
    // Fallback: last bar через LWC dataByIndex (v4)
    if (!(last > 0) && typeof series.dataByIndex === "function") {
      try {
        const bar = series.dataByIndex(1000000, -1);
        if (bar && Number(bar.close) > 0) last = Number(bar.close);
      } catch (_) {
        /* ignore */
      }
    }
    if (!(last > 0) && payload && payload.mid > 0) last = payload.mid;
    const hi = Math.max(top, bottom);
    const lo = Math.min(top, bottom);
    // Экранные Y (viewport) — чтобы стакан выровнял строки по тем же пикселям, что график
    const hostRect = host.getBoundingClientRect();
    let yLastLocal = null;
    if (last > 0) {
      try {
        yLastLocal = series.priceToCoordinate(last);
      } catch (_) {
        yLastLocal = null;
      }
    }
    const span = Math.abs(hi - lo) || 1;
    const pxSpan = Math.abs(yBot - yTop) || 1;
    // XAU и смена пары: priceToCoordinate часто null — линейный fallback по viewport
    let yLastResolved = yLastLocal;
    if (yLastResolved == null && last > 0 && span > 0) {
      const t = (hi - last) / span;
      yLastResolved = yTop + t * (yBot - yTop);
    }
    const vp = {
      top: hi,
      bottom: lo,
      last: last,
      mid: last > 0 ? last : (hi + lo) / 2,
      // локальные Y внутри #chart (media) — для fallback оверлея
      yTop: yTop,
      yBot: yBot,
      yLast: yLastResolved,
      // абсолютные screen Y (всегда с fallback, чтобы стакан мог выровнять mid)
      screenTop: hostRect.top + yTop,
      screenBot: hostRect.top + yBot,
      screenLast:
        yLastResolved != null && Number.isFinite(yLastResolved)
          ? hostRect.top + yLastResolved
          : null,
      pxPerPrice: pxSpan / span,
      ts: Date.now(),
    };
    lastViewport = vp;
    return vp;
  }

  function publishViewport(force) {
    // Стакан выключен в /settings — нет liveBook → не шлём CustomEvent и не читаем DOM зря.
    if (!globalGate) return;
    const vp = readViewport();
    if (!vp) return;
    const key =
      vp.top.toFixed(6) +
      "|" +
      vp.bottom.toFixed(6) +
      "|" +
      (vp.last ? vp.last.toFixed(6) : "0") +
      "|" +
      (vp.screenLast != null ? vp.screenLast.toFixed(1) : "x") +
      "|" +
      (vp.pxPerPrice ? vp.pxPerPrice.toFixed(4) : "0");
    if (!force && key === lastViewportKey) return;
    lastViewportKey = key;
    try {
      window.dispatchEvent(new CustomEvent("impulse-chart-viewport", { detail: vp }));
    } catch (_) {
      /* ignore */
    }
  }

  function scheduleViewport() {
    if (!globalGate) return;
    if (viewportTimer) return;
    viewportTimer = requestAnimationFrame(() => {
      viewportTimer = 0;
      publishViewport(false);
    });
  }

  function startViewportPulse() {
    if (viewportPulseId || !globalGate) return;
    // Периодический пульс: live-цена меняется без зума (нужен chart-sync стакана).
    viewportPulseId = setInterval(() => {
      if (!globalGate) return;
      publishViewport(false);
    }, 400);
  }

  function stopViewportPulse() {
    if (!viewportPulseId) return;
    clearInterval(viewportPulseId);
    viewportPulseId = 0;
  }

  function ensureViewportBridge() {
    if (viewportBound || !chart) return;
    viewportBound = true;
    try {
      chart.timeScale().subscribeVisibleLogicalRangeChange(() => scheduleViewport());
    } catch (_) {
      /* ignore */
    }
    if (host) {
      try {
        new ResizeObserver(() => scheduleViewport()).observe(host);
      } catch (_) {
        /* ignore */
      }
    }
    startViewportPulse();
    // Первый кадр после layout
    setTimeout(() => publishViewport(true), 80);
  }

  function bind(opts) {
    chart = opts && opts.chart;
    series = opts && opts.series;
    host = opts && opts.host;
    getLastPrice = opts && typeof opts.getLastPrice === "function" ? opts.getLastPrice : null;
    enabled = loadEnabled();
    ensureHook();
    ensureViewportBridge();
    if (!listening) {
      listening = true;
      window.addEventListener("impulse-orderbook-chart", onBookEvent);
      // Смена чекбокса в другой вкладке / том же UI
      window.addEventListener("storage", (e) => {
        if (e.key === SHOW_KEY) {
          enabled = loadEnabled();
          requestPaint();
        }
      });
    }
    requestPaint();
    publishViewport(true);
  }

  function setEnabled(on) {
    enabled = !!on;
    try {
      localStorage.setItem(SHOW_KEY, enabled ? "1" : "0");
    } catch (_) {
      /* ignore */
    }
    // Выкл. оверлей — сбрасываем payload, чтобы не держать уровни в RAM и не красить.
    if (!enabled) payload = null;
    requestPaint();
  }

  /** Платформенный выключатель стакана (/settings) — без записи в localStorage чекбокса. */
  function setGlobalGate(on) {
    globalGate = !!on;
    if (!globalGate) {
      payload = null;
      lastViewportKey = "";
      stopViewportPulse();
    } else {
      startViewportPulse();
      publishViewport(true);
    }
    requestPaint();
  }

  global.ImpulseBookChartVolume = {
    bind: bind,
    setEnabled: setEnabled,
    setGlobalGate: setGlobalGate,
    /** Принудительно отдать viewport стакану (после setData / смены пары) */
    publishViewport: () => publishViewport(true),
    /** Синхронный доступ к viewport (стакан не ждёт dedup't CustomEvent) */
    getViewport: () => lastViewport || readViewport(),
    /** Для отладки / тестов */
    snapshot: () => payload,
    /** Сколько уровней имеют валидный Y на текущей шкале свечей */
    debugCoords: () => {
      if (!payload) return { ok: 0, bad: 0 };
      let ok = 0;
      let bad = 0;
      const sample = [];
      (payload.asks || []).concat(payload.bids || []).forEach((l) => {
        if (!l || !(l.price > 0)) return;
        const y = priceToY(l.price);
        if (y == null || !Number.isFinite(y)) bad += 1;
        else {
          ok += 1;
          if (sample.length < 6) sample.push({ price: l.price, y: y, shown: l.shown });
        }
      });
      return {
        ok,
        bad,
        mid: payload.mid,
        enabled: enabled && payload.enabled,
        hasVp: !!lastViewport,
        sample,
      };
    },
  };
})(window);
