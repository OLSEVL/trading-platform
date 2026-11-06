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
  let historyCount = 0;
  let logCursor = 0; // последний seq из /log
  let logTimer = null;
  let stickToBottom = true; // автопрокрутка, пока пользователь не ушёл вверх

  const $ = (id) => document.getElementById(id);
  $("link-settings").href = `/bots/${botId}/settings`;

  const live = window.ImpulseLiveKline.create({
    getSeries: () => candleSeries,
    onStatus: (st) => {
      if (!bot || !bot.selected_symbol) return;
      $("chart-meta").textContent = `${historyCount} bars · 1m · ${st}`;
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

  function renderSymbols(b) {
    const root = $("symbols");
    const list = b.scanned_symbols || [];
    if (!list.length) {
      root.innerHTML = '<p class="muted">Нажмите «Обновить universe»</p>';
      return;
    }
    root.innerHTML = list
      .map((sym) => {
        const active = sym === b.selected_symbol ? "active" : "";
        return `<div class="sym ${active}" data-sym="${sym}">${sym}</div>`;
      })
      .join("");
    root.querySelectorAll(".sym").forEach((el) => {
      el.onclick = () => selectSymbol(el.dataset.sym);
    });
  }

  function renderSignals(b) {
    const root = $("signals");
    const items = (b.recent_signals || []).slice().reverse();
    if (!items.length) {
      root.innerHTML = '<p class="muted">Пока нет сигналов</p>';
      return;
    }
    root.innerHTML = items
      .map(
        (s) => `
      <div class="signal ${s.side}" data-sym="${s.symbol}">
        <div><strong>${s.symbol}</strong> · ${s.side.toUpperCase()} · ${s.label || s.strategy_id}</div>
        <div class="muted">${s.color} · LVL: ${(s.lvl_labels || []).join(" ") || "—"} · ${new Date(
          s.signal_timestamp * 1000
        ).toLocaleString()}</div>
      </div>`
      )
      .join("");
    root.querySelectorAll(".signal").forEach((el) => {
      el.onclick = () => selectSymbol(el.dataset.sym);
    });
  }

  function ensureChart() {
    if (chart) return;
    chart = LightweightCharts.createChart($("chart"), {
      layout: { background: { color: "#0b0f14" }, textColor: "#9aa7b5" },
      grid: { vertLines: { color: "#1a222d" }, horzLines: { color: "#1a222d" } },
      rightPriceScale: { borderColor: "#2a323d" },
      timeScale: { borderColor: "#2a323d", timeVisible: true },
    });
    candleSeries = chart.addCandlestickSeries({
      upColor: "#22c55e",
      downColor: "#ef4444",
      borderVisible: false,
      wickUpColor: "#22c55e",
      wickDownColor: "#ef4444",
    });
    new ResizeObserver(() => {
      chart.applyOptions({ width: $("chart").clientWidth, height: $("chart").clientHeight || 480 });
    }).observe($("chart"));
  }

  async function loadChart(symbol) {
    ensureChart();
    $("chart-title").textContent = symbol;
    $("chart-meta").textContent = "loading…";
    live.unsubscribe();
    const t0 = performance.now();
    const rows = await api(
      `/api/market/candles/${encodeURIComponent(symbol)}?interval=1&limit=300&refresh=true`
    );
    const loadMs = Math.round(performance.now() - t0);
    historyCount = rows.length;
    candleSeries.setData(
      rows.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close }))
    );
    const markers = (bot.recent_signals || [])
      .filter((s) => s.symbol === symbol)
      .map((s) => ({
        time: s.signal_timestamp,
        position: s.side === "long" ? "belowBar" : "aboveBar",
        color: s.side === "long" ? "#22c55e" : "#ef4444",
        shape: s.side === "long" ? "arrowUp" : "arrowDown",
        text: s.label || s.strategy_id,
      }));
    candleSeries.setMarkers(markers);
    chart.timeScale().fitContent();
    $("chart-meta").textContent = `${historyCount} bars · 1m · REST ${loadMs}ms`;
    live.subscribe(symbol, "1");
  }

  async function selectSymbol(symbol) {
    bot = await api(`/api/bots/${botId}/select-symbol`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ symbol }),
    });
    fillHeader(bot);
    renderSymbols(bot);
    renderSignals(bot);
    await loadChart(symbol);
  }

  // --- Живой лог ---

  function fmtLogTs(ts) {
    const d = new Date(ts * 1000);
    return d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function appendLogItems(items) {
    const root = $("bot-log");
    if (!items.length) return;
    const frag = document.createDocumentFragment();
    for (const it of items) {
      const div = document.createElement("div");
      div.className = `log-line ${it.level || "info"}`;
      div.innerHTML = `<span class="log-ts">${fmtLogTs(it.ts)}</span>${escapeHtml(it.msg)}`;
      frag.appendChild(div);
    }
    root.appendChild(frag);
    // Не раздуваем DOM: оставляем последние ~500 строк в виде
    while (root.children.length > 500) root.removeChild(root.firstChild);
    if (stickToBottom) root.scrollTop = root.scrollHeight;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }

  /** Карточка справа от лога: сек / пары / пар·с — из round_stats того же /log. */
  function paintRoundStats(rs) {
    if (!rs) return;
    const hint = $("stat-round-hint");
    // live=true: первый круг после рестарта ещё не завершён — показываем текущий прогресс
    if (hint) {
      hint.textContent = rs.live
        ? "Идёт круг (live) — время и пар/с считаются по ходу"
        : "Последний полный обход universe";
    }
    $("stat-round-no").textContent = rs.round != null ? `#${rs.round}` : "—";
    // sec/pps: завершённый круг, либо live из API (чтобы не было «—» на длинном all_linear)
    const sec = rs.live && rs.live_sec != null ? rs.live_sec : rs.sec;
    const pps = rs.live && rs.live_pps != null ? rs.live_pps : rs.pps;
    const done = rs.live && rs.live_done != null ? rs.live_done : rs.done;
    const total =
      rs.live && rs.live_total != null ? rs.live_total : rs.pairs != null ? rs.pairs : null;
    $("stat-round-sec").textContent =
      sec != null && Number.isFinite(Number(sec)) ? `${Number(sec).toFixed(1)} с` : "—";
    $("stat-bybit-total").textContent =
      rs.bybit_linear_total != null && rs.bybit_linear_total > 0
        ? String(rs.bybit_linear_total)
        : "—";
    $("stat-round-pairs").textContent = rs.pairs != null ? String(rs.pairs) : "—";
    $("stat-round-done").textContent =
      done != null && total != null ? `${done}/${total}` : done != null ? String(done) : "—";
    $("stat-round-pps").textContent =
      pps != null && Number.isFinite(Number(pps)) ? `${Number(pps).toFixed(1)}` : "—";
  }

  async function pollLog() {
    try {
      const data = await api(`/api/bots/${botId}/log?after=${logCursor}&limit=200`);
      if (data.items && data.items.length) {
        appendLogItems(data.items);
        logCursor = data.next;
      } else if (typeof data.next === "number") {
        logCursor = Math.max(logCursor, data.next);
      }
      const cur = data.current_symbol ? ` · сейчас ${data.current_symbol}` : "";
      const alive = data.scanner_alive ? "scanner on" : "scanner off";
      $("log-meta").textContent = `круг #${data.round || 0} · ${alive}${cur}`;
      paintRoundStats(data.round_stats);
      // Подтянуть сигналы, если сканер нашёл хиты
      if (data.items && data.items.some((x) => x.level === "hit")) {
        bot = await api(`/api/bots/${botId}`);
        fillHeader(bot);
        renderSignals(bot);
      }
    } catch (_) {
      /* сеть/перезагрузка — следующий тик */
    }
  }

  function startLogPolling() {
    if (logTimer) return;
    pollLog();
    logTimer = setInterval(pollLog, 700);
  }

  $("bot-log").addEventListener("scroll", () => {
    const el = $("bot-log");
    stickToBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  });

  $("btn-log-clear").onclick = () => {
    $("bot-log").innerHTML = "";
  };

  async function refreshBot() {
    bot = await api(`/api/bots/${botId}`);
    fillHeader(bot);
    renderSymbols(bot);
    renderSignals(bot);
    if (bot.selected_symbol) await loadChart(bot.selected_symbol);
  }

  $("btn-universe").onclick = async () => {
    try {
      bot = await api(`/api/bots/${botId}/refresh-universe`, { method: "POST" });
      fillHeader(bot);
      renderSymbols(bot);
      if (bot.selected_symbol) await loadChart(bot.selected_symbol);
    } catch (e) {
      alert(e.message);
    }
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
      await pollLog();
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
      await pollLog();
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-stop").onclick = async () => {
    try {
      bot = await api(`/api/bots/${botId}/stop`, { method: "POST" });
      fillHeader(bot);
      await pollLog();
    } catch (e) {
      alert(e.message);
    }
  };

  window.addEventListener("beforeunload", () => {
    live.unsubscribe();
    if (logTimer) clearInterval(logTimer);
  });

  refreshBot()
    .then(() => startLogPolling())
    .catch((err) => alert(err.message));
})();
