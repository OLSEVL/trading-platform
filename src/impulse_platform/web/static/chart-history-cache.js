/**
 * Кэш истории свечей в браузере: смена пары = setData из RAM, без повторного REST.
 * Ключ: SYMBOL|interval. Live-бар дописывается в пакет текущей пары.
 */
(function (global) {
  const packs = new Map();
  let gen = 0;
  // Константы как /home/o/platform dashboard-chart.js (не 43k сразу).
  const VIEW_BARS = 110; // CHART_DEFAULT_VISIBLE_BARS
  const INITIAL_BUFFER = 20;
  const INITIAL_BARS = VIEW_BARS + INITIAL_BUFFER; // 130
  const FAST_LIMIT = INITIAL_BARS + 10; // initialLimitForTf
  const LOAD_MORE = 1440; // LOAD_MORE_LIMIT
  const MAX_WINDOW_SEC = 30 * 86400; // потолок как history_days, стоп loadMore

  function cacheKey(symbol, interval) {
    return `${String(symbol || "").toUpperCase()}|${String(interval || "1")}`;
  }

  function expectedBars(interval) {
    const s = String(interval || "1");
    let sec = 60;
    if (s === "D") sec = 86400;
    else if (s === "W") sec = 604800;
    else {
      const n = Number(s);
      sec = Number.isFinite(n) && n > 0 ? n * 60 : 60;
    }
    return Math.min(50000, Math.ceil((30 * 86400) / sec) + 50);
  }

  function toPack(rows) {
    const candles = [];
    const volumes = [];
    for (let i = 0; i < rows.length; i++) {
      const c = rows[i];
      candles.push({
        time: c.time,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      });
      volumes.push({
        time: c.time,
        value: c.volume || 0,
        color: c.close >= c.open ? "rgba(14, 203, 129, 0.45)" : "rgba(246, 70, 93, 0.45)",
      });
    }
    const last = rows[rows.length - 1] || null;
    return {
      candles,
      volumes,
      count: rows.length,
      last: last
        ? {
            time: last.time,
            open: last.open,
            high: last.high,
            low: last.low,
            close: last.close,
            volume: last.volume,
          }
        : null,
    };
  }

  function get(symbol, interval) {
    return packs.get(cacheKey(symbol, interval)) || null;
  }

  function set(symbol, interval, pack) {
    packs.set(cacheKey(symbol, interval), pack);
    return pack;
  }

  /** Склейка по time: loadMore слева не должен затирать хвост. */
  function merge(symbol, interval, incoming) {
    const cur = get(symbol, interval);
    if (!incoming || !incoming.candles || !incoming.candles.length) return cur;
    if (!cur) return set(symbol, interval, incoming);
    const by = new Map();
    cur.candles.forEach((c, i) => by.set(c.time, { c, v: cur.volumes[i] }));
    incoming.candles.forEach((c, i) => by.set(c.time, { c, v: incoming.volumes[i] }));
    const times = Array.from(by.keys()).sort((a, b) => a - b);
    const candles = times.map((t) => by.get(t).c);
    const volumes = times.map((t) => by.get(t).v);
    const last = candles[candles.length - 1];
    const lastVol = volumes[volumes.length - 1];
    return set(symbol, interval, {
      candles,
      volumes,
      count: candles.length,
      last: last
        ? {
            time: last.time,
            open: last.open,
            high: last.high,
            low: last.low,
            close: last.close,
            volume: lastVol && lastVol.value != null ? lastVol.value : 0,
          }
        : null,
    });
  }

  function viewWindow(pack, focusTs) {
    const n = pack && pack.candles ? pack.candles.length : 0;
    if (!n) return { from: 0, to: 0 };
    const vis = VIEW_BARS;
    if (focusTs != null && Number.isFinite(Number(focusTs))) {
      const ts = Number(focusTs);
      const first = pack.candles[0].time;
      const last = pack.candles[n - 1].time;
      // Времени нет в ряде. Раньше брали левые 40 баров и потом setVisibleRange
      // в пустоту — LWC растягивал 1–2 свечи на всю ширину экрана.
      if (ts < first || ts > last) {
        return { from: Math.max(0, n - vis), to: n };
      }
      let i = pack.candles.findIndex((c) => c.time >= ts);
      if (i < 0) i = n - 1;
      // ~70 баров предыстории слева и хвост справа. Окно не короче vis, если ряд длиннее.
      const from = Math.max(0, Math.min(i - 70, n - vis));
      const to = Math.min(n, Math.max(i + 40, from + vis));
      return { from, to };
    }
    return { from: Math.max(0, n - vis), to: n };
  }

  /** Live WS: правим хвост кэша, чтобы при возврате на пару не было дырки. */
  function patchBar(symbol, interval, bar) {
    const pack = get(symbol, interval);
    if (!pack || !bar || !pack.candles.length) return;
    const i = pack.candles.length - 1;
    const last = pack.candles[i];
    const vol = {
      time: bar.time,
      value: bar.volume || 0,
      color: bar.close >= bar.open ? "rgba(14, 203, 129, 0.45)" : "rgba(246, 70, 93, 0.45)",
    };
    if (last.time === bar.time) {
      last.open = bar.open;
      last.high = bar.high;
      last.low = bar.low;
      last.close = bar.close;
      pack.volumes[i] = vol;
    } else if (bar.time > last.time) {
      pack.candles.push({
        time: bar.time,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      });
      pack.volumes.push(vol);
      pack.count = pack.candles.length;
    } else {
      return;
    }
    pack.last = {
      time: bar.time,
      open: bar.open,
      high: bar.high,
      low: bar.low,
      close: bar.close,
      volume: bar.volume,
    };
  }

  function nextGen() {
    gen += 1;
    return gen;
  }

  function isCurrent(g) {
    return g === gen;
  }

  /** Узкий ряд в RAM: hover / соседние пары. Не затирает более длинный кэш. */
  function prefetch(symbol, interval) {
    const s = String(symbol || "").toUpperCase();
    const iv = String(interval || "1");
    if (!s || get(s, iv)) return;
    fetch(
      `/api/market/candles/${encodeURIComponent(s)}?interval=${encodeURIComponent(iv)}&limit=${FAST_LIMIT}&refresh=false`
    )
      .then((r) => (r.ok ? r.json() : null))
      .then((rows) => {
        if (rows && rows.length) merge(s, iv, toPack(rows));
      })
      .catch(() => {});
  }

  function prefetchNeighbors(symbol, list, interval) {
    const s = String(symbol || "").toUpperCase();
    const arr = list || [];
    const idx = arr.findIndex((x) => String(x).toUpperCase() === s);
    [arr[idx - 1], arr[idx + 1], arr[idx + 2]].forEach((n) => n && prefetch(n, interval));
  }

  /**
   * Тихий прогрев списка: refresh=false, по одной паре, очередь ограничена.
   * Раньше all_linear ~850 засовывали в очередь → шторм запросов и лаги UI.
   * Теперь максимум WARM_MAX пар за вызов (соседи выбранной + голова списка).
   */
  const WARM_MAX = 24;
  const warmQueue = [];
  let warmRunning = false;

  function warmList(symbols, interval, opts) {
    const iv = String(interval || "1");
    const focus = opts && opts.focus ? String(opts.focus).toUpperCase() : "";
    const arr = (symbols || []).map((s) => String(s || "").toUpperCase());
    // Приоритет: focus ± соседи, затем начало списка (топ по обороту / universe).
    const ordered = [];
    const seen = new Set();
    const push = (s) => {
      if (!s || seen.has(s) || get(s, iv)) return;
      seen.add(s);
      ordered.push(s);
    };
    if (focus) {
      const idx = arr.findIndex((x) => x === focus);
      if (idx >= 0) {
        [arr[idx], arr[idx - 1], arr[idx + 1], arr[idx + 2], arr[idx - 2]].forEach(push);
      } else {
        push(focus);
      }
    }
    for (let i = 0; i < arr.length && ordered.length < WARM_MAX; i++) push(arr[i]);

    // Новая порция — сбрасываем хвост старой очереди того же ТФ (не копим сотни).
    for (let i = warmQueue.length - 1; i >= 0; i--) {
      if (warmQueue[i].iv === iv) warmQueue.splice(i, 1);
    }
    const queued = new Set(warmQueue.map((job) => job.s + "|" + job.iv));
    ordered.slice(0, WARM_MAX).forEach((s) => {
      const key = s + "|" + iv;
      if (queued.has(key)) return;
      queued.add(key);
      warmQueue.push({ s, iv });
    });
    pumpWarm();
  }

  function pumpWarm() {
    if (warmRunning) return;
    const job = warmQueue.shift();
    if (!job) return;
    if (get(job.s, job.iv)) {
      pumpWarm();
      return;
    }
    warmRunning = true;
    const run = () => {
      fetch(
        `/api/market/candles/${encodeURIComponent(job.s)}?interval=${encodeURIComponent(job.iv)}&limit=${FAST_LIMIT}&refresh=false`
      )
        .then((r) => (r.ok ? r.json() : null))
        .then((rows) => {
          if (rows && rows.length && !get(job.s, job.iv)) merge(job.s, job.iv, toPack(rows));
        })
        .catch(() => {})
        .finally(() => {
          warmRunning = false;
          // Пауза между парами — не забивать HTTP/2 пул кликам по графику.
          setTimeout(pumpWarm, 120);
        });
    };
    if (typeof requestIdleCallback === "function") requestIdleCallback(run, { timeout: 2000 });
    else setTimeout(run, 120);
  }

  async function fetchBars(symbol, interval, opts) {
    const limit = (opts && opts.limit) || FAST_LIMIT;
    // Запрос, который страница отправила ещё из <head>, до скачивания bot.js.
    const pre = window.__chartPrefetch;
    const s0 = String(symbol || "").toUpperCase();
    const iv0 = String(interval || "1");
    if (
      pre &&
      pre.symbol === s0 &&
      String(pre.interval) === iv0 &&
      !(opts && opts.before) &&
      opts && opts.refresh === false &&
      limit <= FAST_LIMIT
    ) {
      window.__chartPrefetch = null;
      const early = await pre.promise;
      if (early && early.length) return merge(symbol, interval, toPack(early));
    }
    const qs = new URLSearchParams({
      interval: String(interval || "1"),
      limit: String(limit),
      refresh: opts && opts.refresh === false ? "false" : "true",
    });
    if (opts && opts.before) qs.set("before", String(opts.before));
    const res = await fetch(
      `/api/market/candles/${encodeURIComponent(symbol)}?${qs.toString()}`,
      opts && opts.signal ? { signal: opts.signal } : undefined
    );
    if (!res.ok) throw new Error(await res.text());
    const rows = await res.json();
    return merge(symbol, interval, toPack(rows || []));
  }

  function historyFloor() {
    return Math.floor(Date.now() / 1000) - MAX_WINDOW_SEC;
  }

  function bindHoverPrefetch(root, selector, getInterval) {
    if (!root) return;
    root.querySelectorAll(selector).forEach((el) => {
      el.onmouseenter = () => {
        const s = el.getAttribute("data-sym") || el.dataset.sym;
        prefetch(s, getInterval());
      };
    });
  }

  global.ImpulseChartHistory = {
    VIEW_BARS,
    INITIAL_BARS,
    FAST_LIMIT,
    LOAD_MORE,
    MAX_WINDOW_SEC,
    cacheKey,
    expectedBars,
    toPack,
    get,
    set,
    merge,
    viewWindow,
    patchBar,
    nextGen,
    isCurrent,
    prefetch,
    prefetchNeighbors,
    warmList,
    bindHoverPrefetch,
    fetchBars,
    historyFloor,
  };
})(window);
