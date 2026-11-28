/**
 * Лента сделок — /bots/live-trades.
 * Poll /api/bots/live-trades раз в 1с (как platform).
 *
 * Сортировка/фильтр по ботам — только на клиенте:
 * API уже отдаёт окно ≤200 строк; лишний round-trip и SQL ORDER BY не нужны.
 */
(function () {
  const body = document.getElementById("live-trades-body");
  const meta = document.getElementById("live-meta");
  const windowLabel = document.getElementById("live-window");
  const botSelect = document.getElementById("f-bot");
  const sortSelect = document.getElementById("f-sort");
  const sortHint = document.getElementById("live-sort-hint");
  const thSortBot = document.getElementById("th-sort-bot");
  const thSortBotInd = document.getElementById("th-sort-bot-ind");

  const params = new URLSearchParams(location.search);
  const targetTradeId = params.get("trade_id") || null;
  let targetScrolled = false;
  let lastIds = new Set();
  let timer = null;
  /** Последний сырой список сделок с API — пересортируем без повторного fetch. */
  let lastTrades = [];
  /** Ключ набора ботов в селекте — не пересобираем DOM select каждую секунду. */
  let lastBotOptionsKey = "";

  const LS_SORT = "impulse.liveTrades.sort";
  const LS_BOT = "impulse.liveTrades.botId";
  const SORT_MODES = new Set(["time", "bot", "bot_desc"]);

  // Старт: URL → localStorage → дефолт «по времени».
  let sortMode = normalizeSort(params.get("sort") || localStorage.getItem(LS_SORT) || "time");
  let botFilter = String(params.get("bot_id") || localStorage.getItem(LS_BOT) || "");

  if (sortSelect) sortSelect.value = sortMode;
  updateSortChrome();

  function normalizeSort(v) {
    const s = String(v || "time");
    return SORT_MODES.has(s) ? s : "time";
  }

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

  /** Подпись хинта + индикатор на заголовке «Бот». */
  function updateSortChrome() {
    if (sortHint) {
      if (sortMode === "bot") {
        sortHint.textContent = "Группы ботов A→Я, внутри — новые сверху.";
      } else if (sortMode === "bot_desc") {
        sortHint.textContent = "Группы ботов Я→A, внутри — новые сверху.";
      } else {
        sortHint.textContent = "По времени входа (как API). Фильтр «Бот» сужает список.";
      }
    }
    if (thSortBotInd) {
      thSortBotInd.textContent =
        sortMode === "bot" ? "▲" : sortMode === "bot_desc" ? "▼" : "";
    }
    if (thSortBot) {
      thSortBot.setAttribute(
        "aria-sort",
        sortMode === "bot" ? "ascending" : sortMode === "bot_desc" ? "descending" : "none"
      );
      thSortBot.classList.toggle("is-active", sortMode === "bot" || sortMode === "bot_desc");
    }
  }

  /**
   * Синхронизация ?sort=&bot_id= без перезагрузки + localStorage.
   * replaceState — чтобы poll не плодил историю браузера.
   */
  function persistControls() {
    try {
      localStorage.setItem(LS_SORT, sortMode);
      if (botFilter) localStorage.setItem(LS_BOT, botFilter);
      else localStorage.removeItem(LS_BOT);
    } catch (_) {
      /* private mode — ок */
    }
    const next = new URLSearchParams(location.search);
    if (sortMode === "time") next.delete("sort");
    else next.set("sort", sortMode);
    if (botFilter) next.set("bot_id", botFilter);
    else next.delete("bot_id");
    // trade_id оставляем как был
    const q = next.toString();
    const url = q ? `${location.pathname}?${q}` : location.pathname;
    if (url !== `${location.pathname}${location.search}`) {
      history.replaceState(null, "", url);
    }
  }

  /**
   * Опции селекта ботов из текущего окна сделок.
   * Ключ — sorted id|name: если набор не менялся, DOM select не трогаем
   * (иначе каждую секунду сбрасывался бы фокус/открытый dropdown).
   */
  function syncBotOptions(trades) {
    if (!botSelect) return;
    const byId = new Map();
    for (const t of trades) {
      const id = String(t.bot_id || "");
      if (!id || byId.has(id)) continue;
      byId.set(id, String(t.bot_name || id));
    }
    // Выбранный бот без сделок в окне — оставляем в списке, чтобы фильтр не «пропадал».
    if (botFilter && !byId.has(botFilter)) {
      byId.set(botFilter, `(нет в окне) ${botFilter.slice(0, 8)}`);
    }
    const rows = Array.from(byId.entries()).sort((a, b) =>
      a[1].localeCompare(b[1], "ru", { sensitivity: "base" })
    );
    const key = rows.map(([id, name]) => `${id}\t${name}`).join("\n");
    if (key === lastBotOptionsKey) {
      // Набор тот же — только убеждаемся, что value актуален.
      if (botSelect.value !== botFilter) botSelect.value = botFilter;
      return;
    }
    lastBotOptionsKey = key;
    const prev = botFilter;
    botSelect.innerHTML =
      '<option value="">Все боты</option>' +
      rows
        .map(([id, name]) => `<option value="${esc(id)}">${esc(name)}</option>`)
        .join("");
    botSelect.value = prev;
    // Если value не принялся (битый id) — сбрасываем фильтр.
    if (botSelect.value !== prev) {
      botFilter = "";
      botSelect.value = "";
    }
  }

  /**
   * Фильтр + сортировка без мутации исходного массива API.
   * При sort=bot*: сначала имя (localeCompare ru), затем entry_ts DESC.
   */
  function applyView(trades) {
    let rows = Array.isArray(trades) ? trades.slice() : [];
    if (botFilter) {
      rows = rows.filter((t) => String(t.bot_id) === botFilter);
    }
    if (sortMode === "bot" || sortMode === "bot_desc") {
      const dir = sortMode === "bot" ? 1 : -1;
      rows.sort((a, b) => {
        const na = String(a.bot_name || a.bot_id || "");
        const nb = String(b.bot_name || b.bot_id || "");
        const byName = na.localeCompare(nb, "ru", { sensitivity: "base" });
        if (byName !== 0) return byName * dir;
        return (Number(b.entry_ts) || 0) - (Number(a.entry_ts) || 0);
      });
    } else {
      // API уже отдаёт entry_ts DESC; на всякий случай стабилизируем после фильтра.
      rows.sort((a, b) => (Number(b.entry_ts) || 0) - (Number(a.entry_ts) || 0));
    }
    return rows;
  }

  function renderRows(trades) {
    if (!trades.length) {
      const emptyMsg = botFilter
        ? "Нет сделок выбранного бота за последние 2 часа."
        : "За последние 2 часа сделок нет.";
      body.innerHTML = `<tr><td colspan="15" class="live-empty">${emptyMsg}</td></tr>`;
      return;
    }
    const newIds = new Set(trades.map((t) => String(t.id)));
    body.innerHTML = trades
      .map((t) => {
        const id = String(t.id);
        const isNew = !lastIds.has(id);
        const isTarget = targetTradeId !== null && id === String(targetTradeId);
        const rowCls = isTarget
          ? "live-row-target"
          : isNew
            ? "live-row-new"
            : "";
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
    lastIds = newIds;

    if (targetTradeId && !targetScrolled) {
      const row = body.querySelector(`tr[data-trade-id="${CSS.escape(String(targetTradeId))}"]`);
      if (row) {
        row.scrollIntoView({ behavior: "smooth", block: "center" });
        targetScrolled = true;
      }
    }
  }

  /** Применить текущие контролы к lastTrades и отрисовать. */
  function renderView() {
    syncBotOptions(lastTrades);
    const view = applyView(lastTrades);
    renderRows(view);
    return view.length;
  }

  /** Meta после смены фильтра/сортировки — без ожидания следующего poll. */
  function touchMetaCount(shown) {
    if (!meta) return;
    const total = lastTrades.length;
    const filterHint = botFilter ? " · фильтр: 1 бот" : "";
    // Сохраняем хвост «· N ms», если он уже был от последнего fetch.
    const msMatch = String(meta.textContent || "").match(/·\s*(\d+)\s*ms/);
    const msPart = msMatch ? ` · ${msMatch[1]} ms` : "";
    const now = new Date().toLocaleTimeString("ru-RU", { hour12: false });
    meta.textContent = `Обновление: ${now} · показано: ${shown}/${total}${msPart}${filterHint}`;
  }

  async function refreshOnce() {
    try {
      const t0 = performance.now();
      const res = await fetch("/api/bots/live-trades?hours=2&limit=200", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      const data = await res.json();
      const ms = Math.round(performance.now() - t0);
      lastTrades = Array.isArray(data.trades) ? data.trades : [];
      const shown = renderView();
      if (windowLabel && data.hours) {
        windowLabel.textContent = `(последние ${data.hours} ч)`;
      }
      const now = new Date().toLocaleTimeString("ru-RU", { hour12: false });
      const hint =
        targetTradeId && !targetScrolled ? ` · ищем #${targetTradeId}` : "";
      const filterHint = botFilter ? ` · фильтр: 1 бот` : "";
      meta.textContent = `Обновление: ${now} · показано: ${shown}/${data.count ?? 0} · ${ms} ms${filterHint}${hint}`;
    } catch (_) {
      meta.textContent = "Ошибка обновления. Повторяем…";
    }
  }

  function onControlsChange() {
    sortMode = normalizeSort(sortSelect ? sortSelect.value : sortMode);
    botFilter = botSelect ? String(botSelect.value || "") : "";
    updateSortChrome();
    persistControls();
    // Мгновенный отклик без ожидания следующего poll.
    if (lastTrades.length) touchMetaCount(renderView());
  }

  if (sortSelect) sortSelect.addEventListener("change", onControlsChange);
  if (botSelect) botSelect.addEventListener("change", onControlsChange);

  // Клик по заголовку «Бот»: time → bot → bot_desc → time.
  if (thSortBot) {
    thSortBot.addEventListener("click", () => {
      if (sortMode === "time") sortMode = "bot";
      else if (sortMode === "bot") sortMode = "bot_desc";
      else sortMode = "time";
      if (sortSelect) sortSelect.value = sortMode;
      updateSortChrome();
      persistControls();
      if (lastTrades.length) touchMetaCount(renderView());
    });
  }

  refreshOnce();
  timer = setInterval(refreshOnce, 1000);
  window.addEventListener("beforeunload", () => {
    if (timer) clearInterval(timer);
  });
})();
