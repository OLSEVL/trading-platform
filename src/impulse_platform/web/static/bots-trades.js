/**
 * История сделок — /bots/trades (порт platform).
 * Данные: GET /api/bots/trades-history?bot_id=&result=&page=&per_page=50
 * Фильтр по боту — серверный, по всей таблице trades (не окно 2ч ленты).
 */
(function () {
  const body = document.getElementById("hist-body");
  const meta = document.getElementById("hist-meta");
  const botSelect = document.getElementById("f-bot");
  const resultSelect = document.getElementById("f-result");
  const pager = document.getElementById("hist-pager");
  const pgPrev = document.getElementById("pg-prev");
  const pgNext = document.getElementById("pg-next");
  const pgLabel = document.getElementById("pg-label");

  const params = new URLSearchParams(location.search);
  /** Точечный переход с графика; сбрасывается при «Применить». */
  let targetTradeId = params.get("trade_id") || null;
  let targetScrolled = false;

  let state = {
    bot_id: params.get("bot_id") || "",
    result: params.get("result") || "",
    page: Math.max(1, parseInt(params.get("page") || "1", 10) || 1),
    pages: 1,
    total: 0,
  };

  if (resultSelect) resultSelect.value = state.result;

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }

  function sideLabel(side) {
    const s = String(side || "").toLowerCase();
    if (s === "long") return '<span class="side-long">LONG</span>';
    if (s === "short") return '<span class="side-short">SHORT</span>';
    return esc(side || "—");
  }

  function resultCell(result) {
    const r = String(result || "").toLowerCase();
    if (r === "win") return '<span class="wr-w">win</span>';
    if (r === "loss") return '<span class="wr-l">loss</span>';
    if (r === "draw") return '<span class="res-draw">draw</span>';
    if (r === "pending" || r === "") return '<span class="muted">pending</span>';
    return `<span class="muted">${esc(r)}</span>`;
  }

  function pnlCell(pnl) {
    if (pnl == null || pnl === "") return '<span class="muted">—</span>';
    const n = Number(pnl);
    const cls = n > 0 ? "wr-w" : n < 0 ? "wr-l" : "muted";
    const sign = n > 0 ? "+" : "";
    return `<span class="${cls} mono">${sign}${n.toFixed(4)}</span>`;
  }

  /** Синхронизация URL без перезагрузки — shareable фильтры. */
  function syncUrl() {
    const q = new URLSearchParams();
    if (state.bot_id) q.set("bot_id", state.bot_id);
    if (state.result) q.set("result", state.result);
    if (state.page > 1) q.set("page", String(state.page));
    if (targetTradeId) q.set("trade_id", targetTradeId);
    const qs = q.toString();
    const url = qs ? `${location.pathname}?${qs}` : location.pathname;
    history.replaceState(null, "", url);
  }

  function fillBots(bots) {
    if (!botSelect) return;
    const cur = state.bot_id;
    botSelect.innerHTML =
      '<option value="">Все боты</option>' +
      (bots || [])
        .map((b) => `<option value="${esc(b.id)}">${esc(b.name || b.id)}</option>`)
        .join("");
    botSelect.value = cur;
    if (botSelect.value !== cur) {
      state.bot_id = "";
      botSelect.value = "";
    }
  }

  function renderRows(trades) {
    if (!trades.length) {
      body.innerHTML =
        '<tr><td colspan="15" class="live-empty">Сделок по фильтру нет.</td></tr>';
      return;
    }
    body.innerHTML = trades
      .map((t) => {
        const id = String(t.id);
        const isTarget = targetTradeId !== null && id === String(targetTradeId);
        const rowCls = isTarget ? "live-row-target" : "";
        const openUrl = t.show_url || `/bots/${esc(t.bot_id)}?symbol=${esc(t.symbol)}`;
        return `
          <tr data-trade-id="${esc(id)}" class="${rowCls}">
            <td class="mono muted">${esc(id.slice(0, 8))}</td>
            <td>${esc(t.bot_name || "—")}</td>
            <td class="mono">${esc(t.symbol || "—")}</td>
            <td>${sideLabel(t.side)}</td>
            <td><span class="pill">${esc(t.mode || "—")}</span></td>
            <td class="mono">${t.entry_price != null ? esc(t.entry_price) : "—"}</td>
            <td class="mono muted">${t.qty != null ? esc(t.qty) : "—"}</td>
            <td class="muted xs">${esc(t.entry_time || "—")}</td>
            <td class="mono">${t.exit_price != null ? esc(t.exit_price) : "—"}</td>
            <td class="muted xs">${esc(t.exit_time || "—")}</td>
            <td><span class="pill ${esc(t.status)}">${esc(t.status)}</span></td>
            <td>${resultCell(t.result)}</td>
            <td>${pnlCell(t.pnl)}</td>
            <td class="muted xs">${esc(t.exit_reason || "—")}</td>
            <td><a class="btn secondary btn-xs" href="${openUrl}">Открыть</a></td>
          </tr>`;
      })
      .join("");

    if (targetTradeId && !targetScrolled) {
      const row = body.querySelector(`tr[data-trade-id="${CSS.escape(String(targetTradeId))}"]`);
      if (row) {
        row.scrollIntoView({ behavior: "smooth", block: "center" });
        targetScrolled = true;
      }
    }
  }

  function renderPager() {
    if (!pager) return;
    const show = state.total > 0 && state.pages > 1;
    pager.hidden = !show;
    if (pgLabel) {
      pgLabel.textContent = `Стр. ${state.page} / ${state.pages} · всего ${state.total}`;
    }
    if (pgPrev) pgPrev.disabled = state.page <= 1;
    if (pgNext) pgNext.disabled = state.page >= state.pages;
  }

  async function load() {
    const t0 = performance.now();
    meta.textContent = "Загрузка…";
    const q = new URLSearchParams();
    q.set("page", String(state.page));
    q.set("per_page", "50");
    if (state.bot_id) q.set("bot_id", state.bot_id);
    if (state.result) q.set("result", state.result);
    if (targetTradeId) q.set("trade_id", targetTradeId);
    try {
      const res = await fetch(`/api/bots/trades-history?${q}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      const data = await res.json();
      const ms = Math.round(performance.now() - t0);
      fillBots(data.bots || []);
      state.page = data.page || 1;
      state.pages = data.pages || 1;
      state.total = data.total || 0;
      renderRows(data.trades || []);
      renderPager();
      syncUrl();
      const filterBits = [];
      if (state.bot_id) filterBits.push("бот");
      if (state.result) filterBits.push(state.result);
      const f = filterBits.length ? ` · фильтр: ${filterBits.join("+")}` : "";
      meta.textContent = `Всего: ${state.total} · стр. ${state.page}/${state.pages} · ${ms} ms${f}`;
    } catch (_) {
      meta.textContent = "Ошибка загрузки истории.";
      body.innerHTML =
        '<tr><td colspan="15" class="live-empty">Не удалось загрузить.</td></tr>';
    }
  }

  function applyFilters() {
    state.bot_id = botSelect ? String(botSelect.value || "") : "";
    state.result = resultSelect ? String(resultSelect.value || "") : "";
    state.page = 1;
    // trade_id сбрасываем при ручном Apply — иначе whereKey прячет остальные.
    targetTradeId = null;
    targetScrolled = false;
    load();
  }

  document.getElementById("btn-apply")?.addEventListener("click", applyFilters);
  pgPrev?.addEventListener("click", () => {
    if (state.page > 1) {
      state.page -= 1;
      load();
    }
  });
  pgNext?.addEventListener("click", () => {
    if (state.page < state.pages) {
      state.page += 1;
      load();
    }
  });

  load();
})();
