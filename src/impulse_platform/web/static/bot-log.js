/**
 * Страница лога скана — /bots/{id}/log.
 * Polling /api/bots/{id}/log → живой лог + карточка «Круг скана».
 */
(function () {
  const parts = location.pathname.split("/").filter(Boolean);
  // /bots/{id}/log
  const botId = parts[0] === "bots" ? parts[1] : null;
  if (!botId) {
    alert("Некорректный URL лога");
    return;
  }

  const $ = (id) => document.getElementById(id);
  $("link-bot").href = `/bots/${botId}`;
  $("bot-name-link").href = `/bots/${botId}`;
  $("link-settings").href = `/bots/${botId}/settings`;

  let logCursor = 0;
  let stickToBottom = true;
  let logTimer = null;

  async function api(path, opts) {
    const res = await fetch(path, opts);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  function syncRunControls(status) {
    const st = String(status || "stopped");
    const run = $("bot-run");
    const label = $("bot-status");
    const startBtn = $("btn-start");
    const stopBtn = $("btn-stop");
    if (run) run.dataset.state = st;
    const titles = { running: "Работает", stopped: "Остановлен", error: "Ошибка" };
    if (label) {
      label.textContent = titles[st] || st;
      label.className = "bot-run-state";
    }
    if (startBtn) startBtn.disabled = st === "running";
    if (stopBtn) stopBtn.disabled = st !== "running";
  }

  function fillHeader(b) {
    $("bot-name-link").textContent = b.settings.name;
    document.title = `Лог · ${b.settings.name} · Trading`;
    const mode = String(b.settings.trading_mode || "dry_run");
    const modeEl = $("bot-mode");
    if (modeEl) {
      modeEl.textContent = ({ dry_run: "Симуляция", demo: "Demo", live: "Live" }[mode] || mode);
      modeEl.dataset.mode = mode;
      modeEl.className = "pill mode-pill mode-" + mode;
    }
    syncRunControls(b.status);
  }

  function fmtLogTs(ts) {
    const d = new Date(ts * 1000);
    return d.toLocaleTimeString("ru-RU", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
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
    while (root.children.length > 800) root.removeChild(root.firstChild);
    if (stickToBottom) root.scrollTop = root.scrollHeight;
  }

  /** Карточка «Круг скана» из round_stats ответа /log. */
  function paintRoundStats(rs) {
    if (!rs) return;
    const hint = $("stat-round-hint");
    if (hint) {
      hint.textContent = rs.live
        ? "Идёт круг (live) — время и пар/с считаются по ходу"
        : "Последний полный обход universe";
    }
    $("stat-round-no").textContent = rs.round != null ? `#${rs.round}` : "—";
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
    const srcEl = $("stat-round-src");
    if (srcEl) {
      const src = rs.src || {};
      const parts = Object.keys(src)
        .sort()
        .map((k) => `${k}:${src[k]}`);
      srcEl.textContent = parts.length ? parts.join(" ") : "—";
    }
    const wsEl = $("stat-round-ws");
    if (wsEl) {
      const ws = rs.ws;
      if (ws && ws.shards != null) {
        wsEl.textContent = `${ws.alive_shards ?? 0}/${ws.shards} · ↑${ws.upserts ?? 0}`;
      } else {
        wsEl.textContent = "—";
      }
    }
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
      if (data.status) syncRunControls(data.status);
    } catch (_) {
      /* следующий тик */
    }
  }

  $("bot-log").addEventListener("scroll", () => {
    const el = $("bot-log");
    stickToBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  });

  $("btn-log-clear").onclick = () => {
    $("bot-log").innerHTML = "";
  };

  $("btn-start").onclick = async () => {
    try {
      const bot = await api(`/api/bots/${botId}/start`, { method: "POST" });
      fillHeader(bot);
      await pollLog();
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-stop").onclick = async () => {
    try {
      const bot = await api(`/api/bots/${botId}/stop`, { method: "POST" });
      fillHeader(bot);
      await pollLog();
    } catch (e) {
      alert(e.message);
    }
  };

  api(`/api/bots/${botId}`)
    .then((bot) => {
      fillHeader(bot);
      pollLog();
      logTimer = setInterval(pollLog, 700);
    })
    .catch((e) => {
      alert(e.message);
    });

  window.addEventListener("beforeunload", () => {
    if (logTimer) clearInterval(logTimer);
  });
})();
