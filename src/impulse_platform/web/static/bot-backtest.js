/**
 * Бэктест бота — /bots/{id}/backtest.
 * POST /api/bots/{id}/backtests → poll GET …/backtests/{run}.
 */
(function () {
  const $ = (id) => document.getElementById(id);
  const m = location.pathname.match(/^\/bots\/([^/]+)\/backtest\/?$/);
  const botId = m ? m[1] : "";
  let pollTimer = null;
  let runId = null;
  let histRuns = [];

  const ST_RU = {
    queued: "очередь",
    running: "идёт",
    completed: "готово",
    failed: "ошибка",
    cancelled: "отмена",
  };

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }

  $("link-bot").href = `/bots/${botId}`;
  $("bot-name-link").href = `/bots/${botId}`;
  $("link-settings").href = `/bots/${botId}/settings`;

  const params = new URLSearchParams(location.search);
  const urlSymbol = (params.get("symbol") || "").toUpperCase();

  function splitSyms(raw) {
    return String(raw || "")
      .replace(/;/g, ",")
      .split(",")
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
  }

  function readUniversePayload() {
    return {
      mode: ($("bt-universe-mode") && $("bt-universe-mode").value) || "all_linear",
      top_n: Number($("bt-topn") && $("bt-topn").value) || 0,
      min_turnover24h: Number($("bt-turnover") && $("bt-turnover").value) || 0,
      whitelist: splitSyms($("bt-whitelist") && $("bt-whitelist").value),
      blacklist: splitSyms($("bt-blacklist") && $("bt-blacklist").value),
    };
  }

  /** Показать Top N только в режиме top_n — как смысл поля в настройках бота. */
  function syncUniverseFields() {
    const mode = ($("bt-universe-mode") && $("bt-universe-mode").value) || "all_linear";
    const wrap = $("bt-topn-wrap");
    if (wrap) wrap.hidden = mode !== "top_n";
  }

  async function api(path, opts) {
    const res = await fetch(path, {
      ...opts,
      headers: { "Content-Type": "application/json", ...(opts && opts.headers) },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || res.statusText);
    return data;
  }

  function fmtTs(ts) {
    if (!ts) return "—";
    const d = new Date(Number(ts) * 1000);
    return d.toLocaleString("ru-RU", { hour12: false });
  }

  function paintMetrics(s) {
    const el = $("bt-metrics");
    if (!s) {
      el.hidden = true;
      return;
    }
    el.hidden = false;
    const wr = s.winrate != null ? s.winrate.toFixed(2) + "%" : "—";
    const pf = s.profit_factor != null ? s.profit_factor : "—";
    el.innerHTML = [
      ["Сделок", s.trades],
      ["% побед", wr],
      ["PnL USDT", Number(s.pnl_usdt || 0).toFixed(4)],
      ["Профит-фактор", pf],
      ["Макс. просадка", Number(s.max_drawdown_usdt || 0).toFixed(4)],
      ["W / L / D", `${s.wins} / ${s.losses} / ${s.draws}`],
      ["Макс. побед подряд", s.max_win_streak],
      ["Макс. поражений подряд", s.max_loss_streak],
    ]
      .map(
        ([k, v]) =>
          `<div class="bt-metric"><div class="muted xs">${esc(k)}</div><div class="bt-metric-v">${esc(v)}</div></div>`
      )
      .join("");
  }

  function paintEquity(curve) {
    const wrap = $("bt-equity-wrap");
    const svg = $("bt-equity");
    if (!curve || curve.length < 2) {
      wrap.hidden = true;
      return;
    }
    wrap.hidden = false;
    const ys = curve.map((p) => Number(p.equity));
    const minY = Math.min(0, ...ys);
    const maxY = Math.max(0, ...ys);
    const span = maxY - minY || 1;
    const w = 800;
    const h = 160;
    const pts = curve
      .map((p, i) => {
        const x = (i / (curve.length - 1)) * w;
        const y = h - ((Number(p.equity) - minY) / span) * (h - 8) - 4;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    const zeroY = h - ((0 - minY) / span) * (h - 8) - 4;
    svg.innerHTML =
      `<line x1="0" y1="${zeroY}" x2="${w}" y2="${zeroY}" stroke="#334155" stroke-dasharray="4 4"/>` +
      `<polyline fill="none" stroke="#67e8f9" stroke-width="2" points="${pts}"/>`;
  }

  function paintTrades(trades) {
    const wrap = $("bt-table-wrap");
    const tb = $("bt-tbl").querySelector("tbody");
    if (!trades || !trades.length) {
      wrap.hidden = true;
      tb.innerHTML = "";
      return;
    }
    wrap.hidden = false;
    tb.innerHTML = trades
      .map((t) => {
        const pnl = Number(t.pnl_usdt || 0);
        const cls = pnl > 0 ? "wr-w" : pnl < 0 ? "wr-l" : "muted";
        return `<tr>
          <td class="muted xs">${esc(fmtTs(t.entry_ts))}</td>
          <td class="mono">${esc(t.symbol)}</td>
          <td>${esc(String(t.side || "").toUpperCase())}</td>
          <td class="mono">${esc(t.entry_price)}</td>
          <td class="mono">${t.exit_price != null ? esc(t.exit_price) : "—"}</td>
          <td class="muted">${esc(t.exit_reason || "—")}</td>
          <td class="${cls} mono">${pnl.toFixed(4)}</td>
        </tr>`;
      })
      .join("");
  }

  function setProgress(run) {
    const wrap = $("bt-progress-wrap");
    const running = run && (run.status === "running" || run.status === "queued");
    wrap.hidden = !running;
    $("bt-cancel").hidden = !running;
    $("bt-run").disabled = !!running;
    const pct = Number(run && run.progress_pct) || 0;
    $("bt-progress-pct").textContent = pct.toFixed(0) + "%";
    $("bt-progress-fill").style.width = Math.min(100, pct) + "%";
    const cur = (run && run.params && run.params.current_symbol) || "";
    $("bt-progress-label").textContent = running
      ? cur
        ? `Прогон… ${cur}`
        : "Прогон…"
      : run
        ? run.status
        : "";
  }

  function periodLabel(run) {
    const h = run.params && run.params.hours;
    if (h) return h + " ч";
    const a = Number(run.from_ts) || 0;
    const b = Number(run.to_ts) || 0;
    if (a && b && b > a) return Math.round((b - a) / 3600) + " ч";
    return "—";
  }

  function symbolsLabel(run) {
    const xs = (run.params && run.params.symbols) || [];
    if (!xs.length) return "—";
    if (xs.length === 1) return xs[0];
    return xs[0] + " +" + (xs.length - 1);
  }

  function paintHistory() {
    const tb = $("bt-hist") && $("bt-hist").querySelector("tbody");
    const empty = $("bt-hist-empty");
    if (!tb) return;
    if (!histRuns.length) {
      tb.innerHTML = "";
      if (empty) empty.hidden = false;
      return;
    }
    if (empty) empty.hidden = true;
    tb.innerHTML = histRuns
      .map((r) => {
        const s = r.summary || {};
        const n = s.trades;
        const wr = s.winrate != null ? Number(s.winrate).toFixed(1) + "%" : "—";
        const pnl = s.pnl_usdt != null ? Number(s.pnl_usdt).toFixed(4) : "—";
        const pnlCls =
          Number(s.pnl_usdt) > 0 ? "wr-w" : Number(s.pnl_usdt) < 0 ? "wr-l" : "muted";
        const active = r.id === runId ? "is-active" : "";
        const st = ST_RU[r.status] || r.status;
        // Каждая ячейка (кроме ✕) — <a href="?run=">: клик открывает прогон
        // даже если JS-делегирование не сработало (как load-кнопка на platform).
        const href = `?run=${encodeURIComponent(r.id)}`;
        const cell = (inner, cls) =>
          `<td class="${cls || ""}"><a class="bt-hist-open" href="${esc(href)}">${inner}</a></td>`;
        return `<tr class="bt-hist-row ${active}" data-run="${esc(r.id)}" data-bt-open="1">
          ${cell(esc(fmtTs(r.created_at)), "muted xs")}
          ${cell(esc(periodLabel(r)))}
          ${cell(esc(symbolsLabel(r)), "mono")}
          ${cell(esc(st), "bt-hist-st " + esc(r.status))}
          ${cell(n != null ? esc(n) : "—", "mono")}
          ${cell(esc(wr), "mono")}
          ${cell(esc(pnl), "mono " + pnlCls)}
          <td><button type="button" class="bt-hist-del" data-del-run="${esc(r.id)}" title="Удалить прогон">✕</button></td>
        </tr>`;
      })
      .join("");
  }

  async function loadHistory() {
    const data = await api(`/api/bots/${botId}/backtests?limit=50`);
    histRuns = data.runs || [];
    paintHistory();
    return histRuns;
  }

  function setUrlRun(id) {
    const u = new URL(location.href);
    if (id) u.searchParams.set("run", id);
    else u.searchParams.delete("run");
    history.replaceState(null, "", u.pathname + u.search);
  }

  async function openRun(id, { pollIfLive } = { pollIfLive: true }) {
    runId = id;
    setUrlRun(id);
    paintHistory();
    const full = await api(`/api/bots/${botId}/backtests/${id}`);
    await paintRun(full);
    const live = full.status === "running" || full.status === "queued";
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if (pollIfLive && live) {
      pollTimer = setInterval(poll, 1000);
    }
    return full;
  }

  async function paintRun(run) {
    const name = ($("bot-name-link").textContent || "бот");
    const rid = String(run.id || runId || "");
    const who = `${periodLabel(run)} · ${symbolsLabel(run)} · #${rid}`;
    $("bt-status").textContent =
      run.status === "completed"
        ? `Готово · ${run.params && run.params.strategy ? run.params.strategy : ""} · ${who}`
        : run.status === "failed"
          ? `Ошибка: ${run.error_text || "failed"} · ${who}`
          : `Статус: ${run.status} · ${who}`;
    const hours = run.params && run.params.hours;
    if (hours && $("bt-hours")) {
      const opt = [...$("bt-hours").options].some((o) => o.value === String(hours));
      if (opt) $("bt-hours").value = String(hours);
    }
    setProgress(run);
    paintMetrics(run.summary);
    paintEquity(run.summary && run.summary.equity_curve);
    paintTrades(run.trades || []);
    const empty = $("bt-empty");
    if (empty) {
      const n = Number(run.summary && run.summary.trades) || 0;
      empty.hidden = !(run.status === "completed" && n === 0);
    }
    void name;
  }

  async function poll() {
    if (!runId) return;
    try {
      const run = await api(`/api/bots/${botId}/backtests/${runId}`);
      await paintRun(run);
      if (run.status === "completed" || run.status === "failed" || run.status === "cancelled") {
        clearInterval(pollTimer);
        pollTimer = null;
        loadHistory().catch(() => {});
      }
    } catch (e) {
      $("bt-status").textContent = "Ошибка: " + e.message;
    }
  }

  $("bt-run").onclick = async () => {
    try {
      const hours = Number($("bt-hours").value);
      const uni = readUniversePayload();
      $("bt-status").textContent = "Собираю список пар…";
      const preview = await api(`/api/bots/${botId}/universe-preview`, {
        method: "POST",
        body: JSON.stringify(uni),
      });
      const picked = (preview.symbols || []).map((s) => String(s).toUpperCase()).filter(Boolean);
      if (!picked.length) throw new Error("список пар пуст — проверьте режим / whitelist");
      const hint = $("bt-universe-hint");
      if (hint) hint.textContent = `${uni.mode}: ${picked.length} пар`;
      const body = { hours, symbols: picked };
      const run = await api(`/api/bots/${botId}/backtests`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      runId = run.id;
      setUrlRun(run.id);
      $("bt-status").textContent = "Запущен…";
      setProgress(run);
      loadHistory().catch(() => {});
      if (pollTimer) clearInterval(pollTimer);
      pollTimer = setInterval(poll, 1000);
      poll();
    } catch (e) {
      $("bt-status").textContent = "Ошибка: " + e.message;
    }
  };

  $("bt-cancel").onclick = async () => {
    if (!runId) return;
    await api(`/api/bots/${botId}/backtests/${runId}/cancel`, { method: "POST", body: "{}" });
  };

  api(`/api/bots/${botId}`)
    .then((b) => {
      $("bot-name-link").textContent = b.settings.name;
      document.title = `${b.settings.name} — бэктест`;
      const u = (b.settings && b.settings.universe) || {};
      if ($("bt-universe-mode")) $("bt-universe-mode").value = u.mode || "all_linear";
      if ($("bt-topn")) $("bt-topn").value = u.top_n != null ? u.top_n : 300;
      if ($("bt-turnover")) $("bt-turnover").value = u.min_turnover24h != null ? u.min_turnover24h : 0;
      if ($("bt-whitelist")) {
        const wl = u.whitelist || [];
        $("bt-whitelist").value = urlSymbol && !wl.includes(urlSymbol)
          ? [urlSymbol, ...wl].join(", ")
          : wl.join(", ");
      }
      if ($("bt-blacklist")) $("bt-blacklist").value = (u.blacklist || []).join(", ");
      syncUniverseFields();
    })
    .catch(() => {});

  if ($("bt-universe-mode")) {
    $("bt-universe-mode").addEventListener("change", syncUniverseFields);
  }

  function clearView() {
    runId = null;
    setUrlRun(null);
    $("bt-status").textContent = "Прогон удалён.";
    setProgress(null);
    paintMetrics(null);
    paintEquity(null);
    paintTrades([]);
    const empty = $("bt-empty");
    if (empty) empty.hidden = true;
  }

  async function deleteRun(id) {
    // Как на platform: window.confirm, не модалка.
    if (!confirm("Удалить прогон #" + id + "?")) return;
    const row = histRuns.find((r) => r.id === id);
    if (row && (row.status === "running" || row.status === "queued")) {
      await api(`/api/bots/${botId}/backtests/${id}/cancel`, { method: "POST", body: "{}" });
    }
    await api(`/api/bots/${botId}/backtests/${id}`, { method: "DELETE" });
    const was = runId === id;
    if (was && pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    const runs = await loadHistory();
    if (!was) return;
    if (runs[0]) await openRun(runs[0].id);
    else clearView();
  }

  const histTbl = $("bt-hist");
  if (histTbl) {
    histTbl.addEventListener("click", (ev) => {
      // Text-node target (клик по тексту ячейки) не имеет .closest.
      const t = ev.target instanceof Element ? ev.target : ev.target && ev.target.parentElement;
      if (!t) return;
      const del = t.closest("[data-del-run], .bt-hist-del");
      if (del) {
        ev.preventDefault();
        ev.stopPropagation();
        const id = del.getAttribute("data-del-run") || (del.closest("tr[data-run]") && del.closest("tr[data-run]").getAttribute("data-run"));
        if (id) {
          deleteRun(id).catch((e) => {
            $("bt-status").textContent = "Ошибка: " + e.message;
          });
        }
        return;
      }
      const tr = t.closest("tr[data-run]");
      if (!tr) return;
      const id = tr.getAttribute("data-run");
      if (!id) return;
      // Не SPA: preventDefault + replaceState визуально «ничего» при 0 сделок.
      // Полный переход на ?run= — как открытие прогона в address bar.
      ev.preventDefault();
      const u = new URL(location.href);
      u.searchParams.set("run", id);
      window.location.assign(u.pathname + u.search);
    });
  }

  loadHistory()
    .then(async (runs) => {
      const want = params.get("run") || (runs[0] && runs[0].id);
      if (!want) return;
      await openRun(want);
    })
    .catch(() => {});
})();
