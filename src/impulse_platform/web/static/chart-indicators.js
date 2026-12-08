/**
 * Индикаторы на LWC + UI как OsEngine / platform / TradingView:
 *   1) IndicatorCreateUi — выбор типа / области / Accept
 *   2) BollingerUi / AIndicatorUi — окно параметров после Accept или редактирования
 *   3) Точки входа в параметры (все работают параллельно):
 *      — чипы #ind-active-bar (имя / ⚙)
 *      — список в модалке + ПКМ «Настроить»
 *      — TV-заголовки поверх графика (#ind-chart-titles): имя / ⚙ / ×
 *
 * Параметры: схема из catalog.params → localStorage → API ?params=JSON
 */
(function (global) {
  "use strict";

  const LINE_COLORS = {
    up: "#0ecb81",
    down: "#f6465d",
    mid: "#f0b90b",
    warn: "#ff6d00",
  };

  const AREA_OPTIONS = [
    { id: "Prime", label: "Prime (на свечах)" },
    { id: "NewArea", label: "NewArea (отдельная шкала)" },
  ];

  function colorFor(indId, lineKey, idx) {
    const k = `${lineKey}`.toLowerCase();
    if (k.includes("up") || k.includes("bull") || k === "plus_di") return LINE_COLORS.up;
    if (k.includes("down") || k.includes("bear") || k === "minus_di") return LINE_COLORS.down;
    if (k.includes("signal") || k.includes("upper")) return LINE_COLORS.warn;
    if (k.includes("lower") || k.includes("mid")) return LINE_COLORS.mid;
    const palette = ["#26a69a", "#2962ff", "#f0b90b", "#9c27b0", "#00bcd4", "#ff6d00"];
    return palette[(idx || 0) % palette.length];
  }

  function defaultsFromSchema(schema) {
    const out = {};
    (schema || []).forEach((p) => {
      out[p.name] = p.default;
    });
    return out;
  }

  function create(opts) {
    const chart = opts.chart;
    const getCandleSeries = opts.getCandleSeries;
    const getChartEl = opts.getChartEl || (() => null);
    const storageKey = opts.storageKey || "impulse_indicators";
    const onStatus = opts.onStatus || (() => {});
    const getExtraMarkers = opts.getExtraMarkers || (() => []);

    const seriesMap = new Map();
    /** @type {{id:string, area:string, params:Object}[]} */
    let active = loadActive();
    let catalog = [];
    let lastSymbol = null;
    let lastInterval = null;
    let lastIndMarkers = [];
    let busy = false;
    // Live: пока reload в полёте — не теряем тик (перезапустим после)
    let pendingReload = false;
    let liveTimer = null;
    let lastLiveBarTime = null;
    let lastUpsertKey = "";
    // ПКМ «Скрыть индикаторы»: series сняты, active в LS сохранён, но без REST/upsert до «Показать».
    let seriesHidden = false;
    // Throttle пересчёта на формирующейся свече (confirm/новый time — сразу)
    const LIVE_THROTTLE_MS = 900;
    // SMC Flow canvas-оверлей: зоны+лейблы, перерисовка на зум/пан
    let lastSmcPayload = null;
    let smcHost = null;
    let smcSubscribed = false;
    /** true — зоны SMC рисуются в кадре LWC, без отдельного DOM-canvas. */
    let smcFrameHooked = false;
    let smcPaintTimer = null;
    let modalEl = null;
    let settingsEl = null;
    let selectedTab = "Include";
    let pendingSelect = new Set();
    let pendingArea = "Prime";
    let settingsQueue = []; // ids для последовательного открытия настроек после Accept

    function loadActive() {
      try {
        const raw = localStorage.getItem(storageKey);
        if (!raw) return [];
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed) && parsed.length && typeof parsed[0] === "string") {
          return parsed.map((id) => ({ id, area: "Prime", params: {} }));
        }
        return (Array.isArray(parsed) ? parsed : []).map((a) => ({
          id: a.id,
          area: a.area || "Prime",
          params: a.params && typeof a.params === "object" ? a.params : {},
        }));
      } catch (_) {
        return [];
      }
    }

    function saveActive() {
      try {
        localStorage.setItem(storageKey, JSON.stringify(active));
      } catch (_) { /* ignore */ }
      renderActiveBar();
    }

    function activeIds() {
      return active.map((a) => a.id);
    }

    function catalogById(id) {
      return catalog.find((m) => m.id === id);
    }

    /** Чипы под тулбаром: клик по имени/⚙ → форма параметров уже размещённого. */
    function renderActiveBar() {
      const bar = document.getElementById("ind-active-bar");
      if (!bar) return;
      if (!active.length) {
        bar.hidden = true;
        bar.innerHTML = "";
        // TV-стиль на графике тоже чистим, если активных нет
        renderChartTitles();
        return;
      }
      bar.hidden = false;
      bar.innerHTML = active
        .map((a) => {
          const meta = catalogById(a.id);
          const title = (meta && meta.title) || a.id;
          const hasParams = !!(meta && meta.params && meta.params.length);
          const gear = hasParams
            ? `<button type="button" class="ind-chip-gear" data-ind-edit="${a.id}" title="Параметры">⚙</button>`
            : "";
          return `<span class="ind-chip" data-ind-id="${a.id}">
            <button type="button" class="ind-chip-name" data-ind-edit="${a.id}" title="Параметры">${title}</button>
            ${gear}
            <button type="button" class="ind-chip-rm" data-ind-rm="${a.id}" title="Убрать">×</button>
          </span>`;
        })
        .join("");
      bindEditButtons(bar);
      bar.querySelectorAll("[data-ind-rm]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          removeActive(btn.getAttribute("data-ind-rm"));
        });
      });
      // Параллельно обновляем TV-заголовки на холсте (не вместо чипов)
      renderChartTitles();
    }

    /**
     * TradingView / platform-style: подписи поверх LWC в левом верхнем углу
     * (Prime — сверху стеком; NewArea — у нижней шкалы ind-sub ~78%).
     * ⚙ → openSettings (та же форма), × → removeActive. Чипы и ПКМ не трогаем.
     */
    function ensureChartTitlesHost() {
      const chartEl = getChartEl();
      if (!chartEl) return null;
      // #chart должен быть position:relative — задаём в CSS
      let host = chartEl.querySelector("#ind-chart-titles");
      if (!host) {
        host = document.createElement("div");
        host.id = "ind-chart-titles";
        host.className = "ind-chart-titles";
        host.setAttribute("aria-hidden", "false");
        chartEl.appendChild(host);
      }
      return host;
    }

    function formatTitleParams(a, meta) {
      // Короткая подпись параметров как на TV: «Bollinger 15, 2.5»
      const schema = (meta && meta.params) || [];
      if (!schema.length) return "";
      const cur = { ...defaultsFromSchema(schema), ...(a.params || {}) };
      const parts = schema
        .slice(0, 4)
        .map((p) => {
          const v = cur[p.name];
          if (v == null || typeof v === "boolean") return null;
          return String(v);
        })
        .filter(Boolean);
      return parts.length ? ` ${parts.join(", ")}` : "";
    }

    function renderChartTitles() {
      const host = ensureChartTitlesHost();
      if (!host) return;
      if (!active.length) {
        host.innerHTML = "";
        host.hidden = true;
        return;
      }
      host.hidden = false;
      const primes = [];
      const subs = [];
      active.forEach((a) => {
        const meta = catalogById(a.id);
        const base = (meta && meta.title) || a.id;
        const label = `${base}${formatTitleParams(a, meta)}`;
        const hasParams = !!(meta && meta.params && meta.params.length);
        const row = { id: a.id, label, hasParams, area: a.area || "Prime" };
        if (row.area === "NewArea") subs.push(row);
        else primes.push(row);
      });

      const mkRow = (row) => {
        const gear = row.hasParams
          ? `<button type="button" class="ind-title-gear" data-ind-edit="${row.id}" title="Параметры">⚙</button>`
          : "";
        return `<div class="ind-title-row" data-ind-id="${row.id}">
          <button type="button" class="ind-title-name" data-ind-edit="${row.id}" title="Параметры">${row.label}</button>
          ${gear}
          <button type="button" class="ind-title-rm" data-ind-rm="${row.id}" title="Убрать">×</button>
        </div>`;
      };

      // Два слоя: main (Prime) сверху слева; sub (NewArea) у нижней области шкалы
      host.innerHTML = `
        <div class="ind-title-stack ind-title-prime">${primes.map(mkRow).join("")}</div>
        <div class="ind-title-stack ind-title-sub">${subs.map(mkRow).join("")}</div>`;
      bindEditButtons(host);
      host.querySelectorAll("[data-ind-rm]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          e.stopPropagation();
          removeActive(btn.getAttribute("data-ind-rm"));
        });
      });
    }

    function bindEditButtons(root) {
      if (!root) return;
      root.querySelectorAll("[data-ind-edit]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          e.stopPropagation();
          const id = btn.getAttribute("data-ind-edit");
          if (id) openSettings(id);
        });
      });
    }

    function removeActive(id) {
      if (!id) return;
      active = active.filter((x) => x.id !== id);
      pendingSelect.delete(id);
      saveActive();
      if (modalEl && !modalEl.hidden) renderList();
      if (lastSymbol) reload(lastSymbol, lastInterval);
    }

    function clearSeries() {
      for (const s of seriesMap.values()) {
        try {
          chart.removeSeries(s);
        } catch (_) { /* ignore */ }
      }
      seriesMap.clear();
      const cs = getCandleSeries();
      if (cs) {
        try {
          cs.setMarkers([]);
        } catch (_) { /* ignore */ }
      }
      lastSmcPayload = null;
      paintSmcOverlay();
    }

    /** Host для canvas SMC: поверх #chart, position:relative. */
    function ensureSmcHost() {
      const el = getChartEl();
      if (!el) return null;
      const st = window.getComputedStyle(el);
      if (st.position === "static") el.style.position = "relative";
      smcHost = el;
      if (!smcSubscribed && chart) {
        smcSubscribed = true;
        const frame = global.ImpulseChartFrame;
        if (frame && typeof frame.onFrame === "function") {
          // Тот же draw(), что и свечи: зум не оставляет зоны отдельным слоем.
          smcFrameHooked = true;
          frame.onFrame(paintSmcIntoFrame);
        } else {
          try {
            chart.timeScale().subscribeVisibleLogicalRangeChange(() => scheduleSmcPaint());
          } catch (_) { /* ignore */ }
          try {
            new ResizeObserver(() => scheduleSmcPaint()).observe(el);
          } catch (_) { /* ignore */ }
        }
      }
      return smcHost;
    }

    function scheduleSmcPaint() {
      if (smcPaintTimer) return;
      smcPaintTimer = requestAnimationFrame(() => {
        smcPaintTimer = null;
        paintSmcOverlay();
      });
    }

    /** px на один бар — для масштаба шрифта лейблов при зуме. */
    function pxPerBar() {
      try {
        const ts = chart.timeScale();
        const range = ts.getVisibleLogicalRange();
        if (!range) return 8;
        const bars = Math.max(1, range.to - range.from);
        const w = (smcHost && smcHost.clientWidth) || 800;
        return w / bars;
      } catch (_) {
        return 8;
      }
    }

    /**
     * SMC в bitmap панели. Координаты берём здесь, в кадре зума,
     * а не из отложенного rAF по событию диапазона.
     */
    function paintSmcIntoFrame(ctx, w, h) {
      const painter = global.ImpulseSmcFlowOverlay;
      if (!painter || typeof painter.paintInto !== "function") return;
      if (!lastSmcPayload || (!lastSmcPayload.areas.length && !lastSmcPayload.labels.length)) return;
      const cs = getCandleSeries();
      if (!cs || !chart) return;
      let bars = 1;
      try {
        const range = chart.timeScale().getVisibleLogicalRange();
        if (range) bars = Math.max(1, range.to - range.from);
      } catch (_) { /* ignore */ }
      painter.paintInto(ctx, w, h, { ...lastSmcPayload, px_per_bar: w / bars }, {
        enabled: true,
        timeToCoordinate: (t) => {
          try { return chart.timeScale().timeToCoordinate(t); } catch (_) { return null; }
        },
        priceToCoordinate: (p) => {
          try { return cs.priceToCoordinate(p); } catch (_) { return null; }
        },
      });
    }

    function paintSmcOverlay() {
      const host = ensureSmcHost();
      const painter = global.ImpulseSmcFlowOverlay;
      if (!host || !painter) return;
      if (smcFrameHooked) {
        // Убрать прежний DOM-canvas, иначе он останется неподвижным слоем при зуме.
        const stale = host.querySelector('canvas[data-smc-flow-canvas="1"]');
        if (stale) stale.remove();
        if (global.ImpulseChartFrame && global.ImpulseChartFrame.requestUpdate) {
          global.ImpulseChartFrame.requestUpdate();
        }
        return;
      }
      if (!lastSmcPayload || !lastSmcPayload.areas.length && !lastSmcPayload.labels.length) {
        painter.clear(host);
        return;
      }
      const cs = getCandleSeries();
      if (!cs) {
        painter.clear(host);
        return;
      }
      const payload = {
        ...lastSmcPayload,
        px_per_bar: pxPerBar(),
      };
      painter.paint(host, payload, {
        enabled: true,
        viewportW: host.clientWidth,
        viewportH: host.clientHeight,
        timeToCoordinate: (t) => {
          try {
            return chart.timeScale().timeToCoordinate(t);
          } catch (_) {
            return null;
          }
        },
        priceToCoordinate: (p) => {
          try {
            return cs.priceToCoordinate(p);
          } catch (_) {
            return null;
          }
        },
      });
    }

    /**
     * Собрать payload оверлея из zones/markers SMC.
     * Зоны → заливка + label типа; маркеры с price → canvas-лейблы (не LWC text справа).
     */
    function buildSmcPayload(zones, markers) {
      const areas = [];
      const labels = [];
      (zones || []).forEach((z) => {
        if (!z || z.time_start == null || z.price_high == null || z.price_low == null) return;
        const bull = !!z.bull;
        const fill =
          z.color ||
          (bull ? "rgba(8, 153, 129, 0.22)" : "rgba(242, 54, 69, 0.22)");
        const kind = z.kind || (z.session ? `session_${z.session}` : bull ? "zone_bull" : "zone_bear");
        const label =
          z.label ||
          (String(kind).startsWith("fvg")
            ? bull
              ? "FVG▲"
              : "FVG▼"
            : String(kind).startsWith("ob")
              ? bull
                ? "OB▲"
                : "OB▼"
              : z.session || "Zone");
        areas.push({
          time_start: z.time_start,
          time_end: z.time_end || z.time_start,
          price_high: z.price_high,
          price_low: z.price_low,
          fill,
          border: z.border || (bull ? "#089981" : "#f23645"),
          kind,
          label,
        });
      });
      (markers || []).forEach((m) => {
        if (!m || m.time == null || m.price == null || !m.text) return;
        labels.push({
          time: m.time,
          price: m.price,
          text: m.text,
          color: m.color || "#fff",
          position: m.position || "aboveBar",
          background: "rgba(15, 23, 42, 0.78)",
        });
      });
      return { areas, labels, label_size: "normal" };
    }

    function addLine(key, data, color, pane) {
      if (!data || !data.length) return;
      const isSub = pane === "sub";
      const s = chart.addLineSeries({
        color,
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: !isSub,
        crosshairMarkerVisible: true,
        priceScaleId: isSub ? "ind-sub" : "right",
      });
      if (isSub) {
        chart.priceScale("ind-sub").applyOptions({
          scaleMargins: { top: 0.78, bottom: 0.02 },
          borderVisible: false,
        });
      }
      s.setData(data);
      seriesMap.set(key, s);
    }

    function addZone(key, zone, idx) {
      // Fallback без canvas-оверлея: две горизонтали (старый путь)
      const t0 = zone.time_start;
      const t1 = zone.time_end || zone.time_start;
      if (!t0 || zone.price_high == null || zone.price_low == null) return;
      const col = zone.border || (zone.bull ? "#089981" : "#f23645");
      const mk = (vals) => {
        const s = chart.addLineSeries({
          color: col,
          lineWidth: 2,
          lineStyle: 2,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        s.setData(vals);
        return s;
      };
      seriesMap.set(
        `${key}_t${idx}`,
        mk([
          { time: t0, value: zone.price_high },
          { time: t1, value: zone.price_high },
        ])
      );
      seriesMap.set(
        `${key}_b${idx}`,
        mk([
          { time: t0, value: zone.price_low },
          { time: t1, value: zone.price_low },
        ])
      );
    }

    function paintItem(item, areaForce) {
      if (!item || item.error) return;
      const id = item.id;
      const pane =
        areaForce === "NewArea" ? "sub" : areaForce === "Prime" ? "main" : item.pane || "main";
      const lines = item.lines || {};
      let i = 0;
      for (const [lk, pts] of Object.entries(lines)) {
        addLine(`${id}:${lk}`, pts, colorFor(id, lk, i++), pane);
      }
      const zones = item.zones || [];
      // SMC Flow / зоны → canvas (масштабируемые подписи типа FVG/OB)
      const useOverlay = !!global.ImpulseSmcFlowOverlay && zones.length > 0;
      if (useOverlay) {
        const built = buildSmcPayload(zones, []);
        if (!lastSmcPayload) {
          lastSmcPayload = { areas: [], labels: [], label_size: "normal" };
        }
        lastSmcPayload.areas.push(...built.areas);
      } else {
        zones.forEach((z, zi) => addZone(id, z, zi));
      }
    }

    function paramsPayload() {
      const out = {};
      active.forEach((a) => {
        if (a.params && Object.keys(a.params).length) out[a.id] = a.params;
      });
      return out;
    }

    async function reload(symbol, interval) {
      lastSymbol = symbol;
      lastInterval = interval;
      if (!symbol || !active.length) {
        clearSeries();
        onStatus("ind off");
        pendingReload = false;
        return;
      }
      // Скрыты через ПКМ — не дергаем /api/market/indicators и не upsert'им бары.
      if (seriesHidden) {
        clearSeries();
        onStatus("ind hidden");
        pendingReload = false;
        return;
      }
      // Уже идёт расчёт — запомним, что нужен ещё один проход после
      if (busy) {
        pendingReload = true;
        return;
      }
      busy = true;
      pendingReload = false;
      const t0 = performance.now();
      try {
        const ids = activeIds();
        const qs = new URLSearchParams({
          interval: String(interval || "5"),
          limit: "300",
          ids: ids.join(","),
          // Store уже прогрет REST-историей + live upsert с UI
          refresh: "false",
          params: JSON.stringify(paramsPayload()),
        });
        const res = await fetch(
          `/api/market/indicators/${encodeURIComponent(symbol)}?${qs}`
        );
        if (!res.ok) throw new Error(await res.text());
        const data = await res.json();
        // Перерисовываем только после успешного ответа — иначе мигание пустым
        clearSeries();
        lastSmcPayload = { areas: [], labels: [], label_size: "normal" };
        const markers = [];
        const areaById = Object.fromEntries(active.map((a) => [a.id, a.area]));
        for (const it of data.items || []) {
          paintItem(it, areaById[it.id]);
          if (Array.isArray(it.markers)) {
            // Текст маркеров — только на canvas (привязка к time+price).
            // В LWC оставляем shape без text: иначе подпись уезжает вправо от бара.
            const overlayOn = !!global.ImpulseSmcFlowOverlay;
            for (const m of it.markers) {
              if (!m) continue;
              if (overlayOn && m.price != null && m.text) {
                lastSmcPayload.labels.push({
                  time: m.time,
                  price: m.price,
                  text: m.text,
                  color: m.color || "#fff",
                  position: m.position || "aboveBar",
                  background: "rgba(15, 23, 42, 0.78)",
                });
              }
              if (m.shape || !overlayOn) {
                const copy = { ...m };
                if (overlayOn) delete copy.text; // без текста в LWC
                markers.push(copy);
              }
            }
          }
        }
        lastIndMarkers = markers;
        const extra = getExtraMarkers() || [];
        const all = markers.concat(extra);
        all.sort((a, b) => a.time - b.time);
        const cs = getCandleSeries();
        if (cs) cs.setMarkers(all);
        paintSmcOverlay();
        const ms = Math.round(performance.now() - t0);
        onStatus(`ind ${data.count || 0} · ${data.calc_ms || "?"}ms · UI ${ms}ms`);
        if (!catalog.length && data.catalog) catalog = data.catalog;
        renderActiveBar();
      } catch (e) {
        onStatus(`ind err: ${e.message || e}`);
      } finally {
        busy = false;
        // Догнать тик, пришедший во время расчёта
        if (pendingReload && lastSymbol) {
          pendingReload = false;
          reload(lastSymbol, lastInterval).catch(() => {});
        }
      }
    }

    /**
     * Live-бар с Bybit WS: upsert в CandleStore + throttled пересчёт индикаторов.
     * confirm / смена time бара → сразу; иначе не чаще LIVE_THROTTLE_MS.
     */
    function onLiveBar(bar) {
      // seriesHidden: список active оставляем для «Показать», сеть не трогаем.
      if (!bar || !lastSymbol || !active.length || seriesHidden) return;
      const t = Number(bar.time);
      if (!Number.isFinite(t)) return;

      const isNewBar = lastLiveBarTime != null && t !== lastLiveBarTime;
      const immediate = !!(bar.confirm || isNewBar);
      lastLiveBarTime = t;

      const upsertBody = {
        interval: String(lastInterval || "1"),
        time: t,
        open: Number(bar.open),
        high: Number(bar.high),
        low: Number(bar.low),
        close: Number(bar.close),
        volume: Number(bar.volume || 0),
      };
      const upsertKey = `${upsertBody.time}:${upsertBody.close}:${upsertBody.high}:${upsertBody.low}`;

      const run = () => {
        liveTimer = null;
        // Не долбим upsert одинаковым тиком
        const doUpsert = upsertKey !== lastUpsertKey;
        lastUpsertKey = upsertKey;
        const upsertP = doUpsert
          ? fetch(`/api/market/candles/${encodeURIComponent(lastSymbol)}/upsert`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(upsertBody),
            }).catch(() => null)
          : Promise.resolve(null);
        upsertP.then(() => reload(lastSymbol, lastInterval)).catch(() => {});
      };

      if (immediate) {
        if (liveTimer) {
          clearTimeout(liveTimer);
          liveTimer = null;
        }
        run();
        return;
      }
      if (liveTimer) return; // уже запланирован пересчёт
      liveTimer = setTimeout(run, LIVE_THROTTLE_MS);
    }

    async function ensureCatalog() {
      if (catalog.length) {
        renderActiveBar();
        return catalog;
      }
      const res = await fetch("/api/market/indicators/catalog");
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      catalog = data.items || [];
      renderActiveBar();
      return catalog;
    }

    // ─── Create modal ──────────────────────────────────────────────────────

    function ensureModal() {
      if (modalEl) return modalEl;
      const wrap = document.createElement("div");
      wrap.id = "ind-modal";
      wrap.className = "ind-modal";
      wrap.hidden = true;
      wrap.innerHTML = `
        <div class="ind-modal-backdrop" data-ind-close></div>
        <div class="ind-modal-dialog" role="dialog" aria-modal="true" aria-labelledby="ind-modal-title">
          <header class="ind-modal-head">
            <h2 id="ind-modal-title">Добавить индикатор</h2>
            <button type="button" class="ind-modal-x" data-ind-close title="Закрыть">×</button>
          </header>
          <div class="ind-modal-search-row">
            <input type="search" id="ind-search" class="ind-search" placeholder="Search…" autocomplete="off" />
          </div>
          <div class="ind-modal-body">
            <div class="ind-modal-left">
              <div class="ind-tabs" role="tablist">
                <button type="button" class="ind-tab active" data-tab="Include">Include</button>
                <button type="button" class="ind-tab" data-tab="Script">Script</button>
                <button type="button" class="ind-tab" data-tab="TV SMC">TV SMC</button>
              </div>
              <div class="ind-list-wrap">
                <!-- Шире, как в platform: имя + краткое описание сбоку -->
                <table class="ind-list" id="ind-list">
                  <thead><tr><th></th><th>Тип индикатора</th><th>Что это</th><th></th></tr></thead>
                  <tbody></tbody>
                </table>
              </div>
            </div>
            <div class="ind-modal-right">
              <div class="ind-area-title">Область на графике</div>
              <div class="ind-area-list" id="ind-area-list"></div>
              <div class="ind-active-title">На графике сейчас</div>
              <div class="ind-active-list" id="ind-active-list"></div>
            </div>
          </div>
          <footer class="ind-modal-foot">
            <button type="button" class="btn secondary" data-ind-close>Отмена</button>
            <button type="button" class="btn" id="ind-accept">Accept</button>
          </footer>
        </div>`;
      document.body.appendChild(wrap);
      modalEl = wrap;

      wrap.querySelectorAll("[data-ind-close]").forEach((el) => {
        el.addEventListener("click", closeModal);
      });
      wrap.querySelectorAll(".ind-tab").forEach((btn) => {
        btn.addEventListener("click", () => {
          selectedTab = btn.dataset.tab;
          wrap.querySelectorAll(".ind-tab").forEach((b) => b.classList.toggle("active", b === btn));
          renderList();
        });
      });
      wrap.querySelector("#ind-search").addEventListener("input", renderList);
      wrap.querySelector("#ind-accept").addEventListener("click", onAccept);

      const areaHost = wrap.querySelector("#ind-area-list");
      areaHost.innerHTML = AREA_OPTIONS.map(
        (a, i) => `
        <label class="ind-area-row">
          <input type="radio" name="ind-area" value="${a.id}" ${i === 0 ? "checked" : ""} />
          <span>${a.label}</span>
        </label>`
      ).join("");
      areaHost.querySelectorAll("input").forEach((inp) => {
        inp.addEventListener("change", () => {
          pendingArea = inp.value;
        });
      });
      return wrap;
    }

    function escapeHtml(s) {
      return String(s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function renderList() {
      const q = ((modalEl && modalEl.querySelector("#ind-search").value) || "").trim().toLowerCase();
      const tbody = modalEl.querySelector("#ind-list tbody");
      const rows = catalog.filter((m) => m.tab === selectedTab && !m.hidden);
      tbody.innerHTML = rows
        .map((m) => {
          const title = m.title || m.id;
          const summary = m.summary || "";
          const match =
            !q ||
            title.toLowerCase().includes(q) ||
            String(m.id).toLowerCase().includes(q) ||
            summary.toLowerCase().includes(q);
          if (!match) return "";
          const checked = pendingSelect.has(m.id) || activeIds().includes(m.id) ? "checked" : "";
          const onChart = activeIds().includes(m.id) ? " ind-on-chart" : "";
          const nParams = (m.params || []).length;
          const hint = nParams ? ` · ${nParams} params` : "";
          return `<tr class="ind-row${onChart}" data-id="${m.id}">
            <td class="ind-col-check"><input type="checkbox" data-ind-pick="${m.id}" ${checked} /></td>
            <td class="ind-col-name">${escapeHtml(title)}<span class="ind-param-hint">${hint}</span></td>
            <td class="ind-col-summary" title="${escapeHtml(summary)}">${escapeHtml(summary)}</td>
            <td class="ind-col-help">
              <button type="button" class="ind-help-btn" data-ind-help="${escapeHtml(m.id)}"
                data-ind-help-title="${escapeHtml(title)}" title="Подробнее: ${escapeHtml(title)}" aria-label="Справка ${escapeHtml(title)}">?</button>
            </td>
          </tr>`;
        })
        .join("");
      tbody.querySelectorAll("input[data-ind-pick]").forEach((inp) => {
        inp.addEventListener("change", () => {
          const id = inp.dataset.indPick;
          if (inp.checked) pendingSelect.add(id);
          else pendingSelect.delete(id);
        });
      });
      tbody.querySelectorAll("[data-ind-help]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          e.stopPropagation();
          const id = btn.getAttribute("data-ind-help");
          const t = btn.getAttribute("data-ind-help-title") || id;
          if (global.ImpulseIndicatorHelp && typeof global.ImpulseIndicatorHelp.open === "function") {
            global.ImpulseIndicatorHelp.open(id, t);
          }
        });
      });
      tbody.querySelectorAll("tr.ind-row").forEach((tr) => {
        tr.addEventListener("dblclick", () => {
          const id = tr.dataset.id;
          const inp = tr.querySelector("input");
          if (!inp) return;
          inp.checked = !inp.checked;
          if (inp.checked) pendingSelect.add(id);
          else pendingSelect.delete(id);
        });
      });
      renderActiveList();
    }

    function renderActiveList() {
      const host = modalEl.querySelector("#ind-active-list");
      if (!active.length) {
        host.innerHTML = `<div class="muted">нет · клик по чипу под тулбаром тоже открывает настройки</div>`;
        return;
      }
      host.innerHTML = active
        .map((a) => {
          const meta = catalogById(a.id);
          const title = (meta && meta.title) || a.id;
          const hasParams = meta && meta.params && meta.params.length;
          const gear = hasParams
            ? `<button type="button" class="ind-gear-btn" data-ind-edit="${a.id}" title="Параметры">⚙</button>`
            : "";
          return `<div class="ind-active-row">
            <button type="button" class="ind-active-name" data-ind-edit="${a.id}" title="Параметры индикатора">
              ${title} <em>(${a.area})</em>
            </button>
            ${gear}
            <button type="button" data-ind-rm="${a.id}" title="Убрать">×</button>
          </div>`;
        })
        .join("");
      host.querySelectorAll("[data-ind-rm]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          removeActive(btn.getAttribute("data-ind-rm"));
        });
      });
      bindEditButtons(host);
    }

    function onAccept() {
      const picked = new Set(pendingSelect);
      if (modalEl) {
        modalEl.querySelectorAll("input[data-ind-pick]:checked").forEach((inp) => {
          picked.add(inp.getAttribute("data-ind-pick"));
        });
      }
      const areaInp = modalEl && modalEl.querySelector('input[name="ind-area"]:checked');
      if (areaInp) pendingArea = areaInp.value;

      const newly = [];
      for (const id of picked) {
        if (!id) continue;
        const meta = catalogById(id);
        const schema = (meta && meta.params) || [];
        if (!activeIds().includes(id)) {
          const entry = {
            id,
            area: pendingArea,
            params: defaultsFromSchema(schema),
          };
          active.push(entry);
          if (schema.length) newly.push(id);
        } else {
          active = active.map((a) =>
            a.id === id ? { ...a, area: pendingArea, params: a.params || defaultsFromSchema(schema) } : a
          );
        }
      }
      // Снятые галочки = убрать из active (иначе REST/live upsert продолжаются).
      active = active.filter(
        (a) =>
          picked.has(a.id) &&
          (String(a.id).includes(":") || catalog.some((m) => m.id === a.id))
      );
      // Accept = явное управление списком → снова показываем series, если что-то осталось.
      seriesHidden = false;
      saveActive();
      closeModal();
      settingsQueue = newly.slice();
      if (settingsQueue.length) {
        openSettings(settingsQueue.shift());
      } else if (lastSymbol) {
        reload(lastSymbol, lastInterval);
      } else {
        onStatus(`ind queued ${active.length}`);
      }
    }

    async function openModal() {
      ensureModal();
      await ensureCatalog();
      // прогрев каталога подробных справок «?» (не блокирует UI при ошибке)
      if (global.ImpulseIndicatorHelp && global.ImpulseIndicatorHelp.loadCatalog) {
        global.ImpulseIndicatorHelp.loadCatalog().catch(() => {});
      }
      pendingSelect = new Set(activeIds());
      pendingArea = "Prime";
      const areaInp = modalEl.querySelector(`input[name="ind-area"][value="Prime"]`);
      if (areaInp) areaInp.checked = true;
      modalEl.hidden = false;
      document.body.classList.add("ind-modal-open");
      selectedTab = "Include";
      modalEl.querySelectorAll(".ind-tab").forEach((b) =>
        b.classList.toggle("active", b.dataset.tab === "Include")
      );
      const search = modalEl.querySelector("#ind-search");
      search.value = "";
      renderList();
      search.focus();
    }

    function closeModal() {
      if (!modalEl) return;
      modalEl.hidden = true;
      document.body.classList.remove("ind-modal-open");
    }

    // ─── Settings dialog (OsEngine BollingerUi / AIndicatorUi) ─────────────

    function ensureSettings() {
      if (settingsEl) return settingsEl;
      const wrap = document.createElement("div");
      wrap.id = "ind-settings";
      wrap.className = "ind-modal ind-settings-modal";
      wrap.hidden = true;
      wrap.innerHTML = `
        <div class="ind-modal-backdrop" data-set-close></div>
        <div class="ind-modal-dialog ind-settings-dialog" role="dialog" aria-modal="true">
          <header class="ind-modal-head">
            <h2 id="ind-settings-title">Параметры индикатора</h2>
            <button type="button" class="ind-modal-x" data-set-close title="Закрыть">×</button>
          </header>
          <!-- TV-вкладки Inputs / Style / Visibility (для settings_ui=tradingview) -->
          <div class="ind-tv-tabs" id="ind-tv-tabs" hidden>
            <button type="button" class="ind-tv-tab active" data-tv-tab="inputs">Inputs</button>
            <button type="button" class="ind-tv-tab" data-tv-tab="style">Style</button>
            <button type="button" class="ind-tv-tab" data-tv-tab="visibility">Visibility</button>
          </div>
          <div class="ind-settings-body" id="ind-settings-body"></div>
          <footer class="ind-modal-foot">
            <button type="button" class="btn secondary" data-set-close>Отмена</button>
            <button type="button" class="btn" id="ind-settings-accept">Ok</button>
          </footer>
        </div>`;
      document.body.appendChild(wrap);
      settingsEl = wrap;
      wrap.querySelectorAll("[data-set-close]").forEach((el) => {
        el.addEventListener("click", () => closeSettings(false));
      });
      wrap.querySelector("#ind-settings-accept").addEventListener("click", () => closeSettings(true));
      wrap.querySelector("#ind-tv-tabs").addEventListener("click", (ev) => {
        const btn = ev.target.closest("[data-tv-tab]");
        if (!btn || !settingsTargetId) return;
        // перед сменой вкладки сохраняем поля текущей в память (ещё не в localStorage)
        flushSettingsFieldsToEntry();
        const tab = btn.getAttribute("data-tv-tab");
        wrap.querySelectorAll(".ind-tv-tab").forEach((b) => b.classList.toggle("active", b === btn));
        renderSettingsFields(settingsTargetId, tab);
      });
      return wrap;
    }

    let settingsTargetId = null;
    /** Снимок params при открытии — откат по «Отмена» после переключения TV-вкладок. */
    let settingsSnapshot = null;

    /** Считать DOM-поля формы в entry.params (без записи в localStorage). */
    function flushSettingsFieldsToEntry() {
      if (!settingsEl || !settingsTargetId) return;
      const entry = active.find((a) => a.id === settingsTargetId);
      const meta = catalogById(settingsTargetId);
      if (!entry || !meta) return;
      const schema = meta.params || [];
      const next = { ...defaultsFromSchema(schema), ...(entry.params || {}) };
      settingsEl.querySelectorAll("[data-pname]").forEach((inp) => {
        const name = inp.getAttribute("data-pname");
        const spec = schema.find((p) => p.name === name);
        if (!spec) return;
        if (spec.type === "bool") next[name] = !!inp.checked;
        else if (spec.type === "int") next[name] = parseInt(inp.value, 10);
        else if (spec.type === "float") next[name] = parseFloat(inp.value);
        else next[name] = inp.value;
      });
      entry.params = next;
    }

    /** Одно поле схемы → HTML (bool / color / select / number / text). */
    function renderParamField(p, cur) {
      const val = cur[p.name] != null ? cur[p.name] : p.default;
      const label = p.label || p.name;
      if (p.type === "bool") {
        return `<label class="ind-set-field">
          <span>${label}</span>
          <input type="checkbox" data-pname="${p.name}" ${val ? "checked" : ""} />
        </label>`;
      }
      if (p.type === "color") {
        const hex = String(val || "#888888");
        return `<label class="ind-set-field">
          <span>${label}</span>
          <input type="color" data-pname="${p.name}" value="${hex.startsWith("#") ? hex : "#888888"}" />
        </label>`;
      }
      if (p.options && p.options.length) {
        const opts = p.options
          .map(
            (o) =>
              `<option value="${o}" ${String(val) === String(o) ? "selected" : ""}>${o}</option>`
          )
          .join("");
        return `<label class="ind-set-field">
          <span>${label}</span>
          <select data-pname="${p.name}">${opts}</select>
        </label>`;
      }
      if (p.type === "string" || p.type === "timeframe") {
        return `<label class="ind-set-field">
          <span>${label}</span>
          <input type="text" data-pname="${p.name}" value="${val == null ? "" : val}" />
        </label>`;
      }
      const step = p.type === "float" ? p.step || 0.01 : 1;
      const min = p.min != null ? `min="${p.min}"` : "";
      const max = p.max != null ? `max="${p.max}"` : "";
      return `<label class="ind-set-field">
        <span>${label}</span>
        <input type="number" data-pname="${p.name}" value="${val}" step="${step}" ${min} ${max} />
      </label>`;
    }

    /**
     * Рендер тела настроек.
     * TradingView: вкладки Inputs/Style/Visibility + группы из Pine.
     * OsEngine (остальные): плоский список как раньше.
     */
    function renderSettingsFields(id, tvTab) {
      const meta = catalogById(id);
      const entry = active.find((a) => a.id === id);
      const body = settingsEl && settingsEl.querySelector("#ind-settings-body");
      if (!meta || !entry || !body) return;
      const schema = meta.params || [];
      const cur = { ...defaultsFromSchema(schema), ...(entry.params || {}) };
      const isTv = meta.settings_ui === "tradingview";
      const tabsEl = settingsEl.querySelector("#ind-tv-tabs");
      const dialog = settingsEl.querySelector(".ind-settings-dialog");
      if (tabsEl) tabsEl.hidden = !isTv;
      if (dialog) dialog.classList.toggle("ind-settings-tv", isTv);

      if (!schema.length) {
        body.innerHTML = `<p class="muted">У этого индикатора нет настраиваемых параметров.</p>`;
        return;
      }
      if (!isTv) {
        body.innerHTML = schema.map((p) => renderParamField(p, cur)).join("");
        return;
      }
      const tab = tvTab || "inputs";
      const rows = schema.filter((p) => (p.tab || "inputs") === tab);
      // группы в порядке первого появления
      const groups = [];
      const byG = {};
      rows.forEach((p) => {
        const g = p.group || "General";
        if (!byG[g]) {
          byG[g] = [];
          groups.push(g);
        }
        byG[g].push(p);
      });
      if (!rows.length) {
        body.innerHTML = `<p class="muted">Нет параметров на этой вкладке.</p>`;
        return;
      }
      body.innerHTML = groups
        .map((g) => {
          const fields = byG[g].map((p) => renderParamField(p, cur)).join("");
          return `<section class="ind-tv-group">
            <h3 class="ind-tv-group-title">${g}</h3>
            <div class="ind-tv-group-body">${fields}</div>
          </section>`;
        })
        .join("");
    }

    function openSettings(id) {
      ensureSettings();
      // каталог мог ещё не подгрузиться при клике по чипу
      const run = async () => {
        await ensureCatalog();
        const meta = catalogById(id);
        const entry = active.find((a) => a.id === id);
        if (!meta || !entry) {
          drainSettingsQueue();
          return;
        }
        // если params пустые (старый localStorage) — подставить дефолты схемы
        const schema = meta.params || [];
        if (schema.length && (!entry.params || !Object.keys(entry.params).length)) {
          entry.params = defaultsFromSchema(schema);
          saveActive();
        }
        settingsTargetId = id;
        settingsSnapshot = JSON.parse(JSON.stringify(entry.params || {}));
        settingsEl.querySelector("#ind-settings-title").textContent =
          meta.settings_ui === "tradingview"
            ? `${meta.title || id}`
            : `Параметры · ${meta.title || id}`;
        // сброс активной TV-вкладки на Inputs
        settingsEl.querySelectorAll(".ind-tv-tab").forEach((b) =>
          b.classList.toggle("active", b.getAttribute("data-tv-tab") === "inputs")
        );
        renderSettingsFields(id, "inputs");
        settingsEl.hidden = false;
        document.body.classList.add("ind-modal-open");
      };
      run().catch((e) => onStatus(`ind settings: ${e.message || e}`));
    }

    function closeSettings(accept) {
      if (!settingsEl) return;
      if (accept && settingsTargetId) {
        // TV: сначала забрать текущую вкладку, затем persist → API reload
        flushSettingsFieldsToEntry();
        const entry = active.find((a) => a.id === settingsTargetId);
        if (entry) saveActive();
      } else if (!accept && settingsTargetId && settingsSnapshot) {
        const entry = active.find((a) => a.id === settingsTargetId);
        if (entry) entry.params = settingsSnapshot;
      }
      settingsEl.hidden = true;
      settingsTargetId = null;
      settingsSnapshot = null;
      if (!modalEl || modalEl.hidden) document.body.classList.remove("ind-modal-open");
      drainSettingsQueue();
    }

    function drainSettingsQueue() {
      if (settingsQueue.length) {
        openSettings(settingsQueue.shift());
        return;
      }
      if (lastSymbol) reload(lastSymbol, lastInterval);
      else onStatus(`ind ${active.length}`);
    }

    function bindContextMenu(el) {
      if (!el || el._indCtxBound) return;
      el._indCtxBound = true;
      let menu = null;
      function hide() {
        if (menu) {
          menu.remove();
          menu = null;
        }
      }
      el.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        hide();
        menu = document.createElement("div");
        menu.className = "ind-ctx-menu";
        menu.style.left = `${ev.clientX}px`;
        menu.style.top = `${ev.clientY}px`;
        const editItems = active
          .map((a) => {
            const meta = catalogById(a.id);
            if (!meta || !(meta.params || []).length) return "";
            const title = meta.title || a.id;
            return `<button type="button" data-act-edit="${a.id}">Настроить: ${title}</button>`;
          })
          .join("");
        menu.innerHTML = `
          <button type="button" data-act="add">Добавить индикатор</button>
          ${editItems}
          <button type="button" data-act="clear">Скрыть индикаторы</button>
          <button type="button" data-act="show">Показать индикаторы</button>`;
        document.body.appendChild(menu);
        menu.querySelector('[data-act="add"]').onclick = () => {
          hide();
          openModal();
        };
        menu.querySelectorAll("[data-act-edit]").forEach((btn) => {
          btn.onclick = () => {
            hide();
            openSettings(btn.getAttribute("data-act-edit"));
          };
        });
        menu.querySelector('[data-act="clear"]').onclick = () => {
          hide();
          // Только UI off: active в LS остаётся для «Показать», но live REST/upsert стоп.
          seriesHidden = true;
          pendingReload = false;
          if (liveTimer) {
            clearTimeout(liveTimer);
            liveTimer = null;
          }
          clearSeries();
          onStatus("ind hidden");
        };
        menu.querySelector('[data-act="show"]').onclick = () => {
          hide();
          seriesHidden = false;
          if (lastSymbol) reload(lastSymbol, lastInterval);
        };
      });
      document.addEventListener("click", hide);
      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          hide();
          closeModal();
          if (settingsEl && !settingsEl.hidden) closeSettings(false);
        }
      });
    }

    function applyHostMarkers() {
      const extra = getExtraMarkers() || [];
      const all = lastIndMarkers.concat(extra);
      all.sort((a, b) => a.time - b.time);
      const cs = getCandleSeries();
      if (cs) cs.setMarkers(all);
      // Зум/маркеры сделок не должны сбивать SMC-лейблы — перерисовать оверлей
      scheduleSmcPaint();
      return all;
    }

    const chartEl = getChartEl();
    if (chartEl) bindContextMenu(chartEl);
    // первичная отрисовка чипов (каталог подтянется при reload/openModal)
    renderActiveBar();
    ensureCatalog().catch(() => {});

    return {
      openModal,
      openSettings,
      closeModal,
      reload,
      /** Подписка на live-свечу: upsert + пересчёт (throttle / confirm). */
      onLiveBar,
      clear: clearSeries,
      getActive: activeIds,
      /** false после ПКМ «Скрыть» — сеть индикаторов не должна идти. */
      isVisible: () => !seriesHidden,
      ensureCatalog,
      applyHostMarkers,
      getLastIndMarkers: () => lastIndMarkers.slice(),
      bindContextMenu,
      mountPanel: async () => {
        await ensureCatalog();
      },
    };
  }

  global.ImpulseChartIndicators = { create };
})(window);
