/**
 * Страница логов OpenRouter — /bots/{id}/llm-logs.
 * Порт platform resources/views/bots/logs-analyst.blade.php:
 * сводка, фильтры, таблица с request/response + токены/стоимость in·out.
 */
(function () {
  const parts = location.pathname.split("/").filter(Boolean);
  // /bots/{id}/llm-logs
  const botId = parts[0] === "bots" ? parts[1] : null;
  if (!botId) {
    alert("Некорректный URL логов LLM");
    return;
  }

  const $ = (id) => document.getElementById(id);
  $("link-bot").href = `/bots/${botId}`;
  $("bot-name-link").href = `/bots/${botId}`;
  $("link-settings").href = `/bots/${botId}/settings`;
  $("link-scan-log").href = `/bots/${botId}/log`;

  async function api(path, opts) {
    const res = await fetch(path, opts);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  function escapeHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }

  function fmtTs(ts) {
    if (ts == null) return "—";
    const d = new Date(Number(ts) * 1000);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleString("ru-RU", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  }

  function fmtUsd(v) {
    if (v == null || !Number.isFinite(Number(v))) return "—";
    const n = Number(v);
    if (n === 0) return "$0";
    if (Math.abs(n) < 0.0001) return "$" + n.toExponential(2);
    if (Math.abs(n) < 0.01) return "$" + n.toFixed(6);
    return "$" + n.toFixed(4);
  }

  function fmtTokens(n) {
    if (n == null || !Number.isFinite(Number(n))) return "—";
    return Number(n).toLocaleString("ru-RU");
  }

  function fillHeader(b) {
    const name = (b.settings && b.settings.name) || botId;
    $("bot-name-link").textContent = name;
    document.title = `Логи LLM · ${name} · Trading`;
    const mode = String((b.settings && b.settings.trading_mode) || "dry_run");
    const modeEl = $("bot-mode");
    if (modeEl) {
      modeEl.textContent =
        ({ dry_run: "Симуляция", demo: "Demo", live: "Live" }[mode] || mode);
      modeEl.dataset.mode = mode;
      modeEl.className = "pill mode-pill mode-" + mode;
    }
  }

  function fillStats(stats, logs) {
    const s = stats || {};
    $("stat-ok").textContent = String(s.ok ?? 0);
    $("stat-err").textContent = String(s.error ?? 0);
    $("stat-lat").textContent =
      s.avg_latency_ms != null
        ? `${Number(s.avg_latency_ms).toFixed(0)} ms`
        : "—";
    // Σ стоимости — по загруженной странице (billing уже в каждой строке)
    let cin = 0;
    let cout = 0;
    let ctot = 0;
    let n = 0;
    for (const log of logs || []) {
      const b = log.billing || {};
      if (b.prompt_cost_usd != null) cin += Number(b.prompt_cost_usd);
      if (b.completion_cost_usd != null) cout += Number(b.completion_cost_usd);
      if (b.total_cost_usd != null) {
        ctot += Number(b.total_cost_usd);
        n += 1;
      }
    }
    $("stat-cost-in").textContent = n ? fmtUsd(cin) : "—";
    $("stat-cost-out").textContent = n ? fmtUsd(cout) : "—";
    $("stat-cost-total").textContent = n ? fmtUsd(ctot) : "—";
    $("stat-cost-total").title = n
      ? `Σ по ${n} записям на этой странице`
      : "";
  }

  function fillInstruments(list, selected) {
    const sel = $("f-instrument");
    const want = String(selected || "");
    const opts = [`<option value="">Все</option>`];
    for (const inst of list || []) {
      const v = String(inst || "");
      if (!v) continue;
      opts.push(
        `<option value="${escapeHtml(v)}"${v === want ? " selected" : ""}>${escapeHtml(v)}</option>`
      );
    }
    sel.innerHTML = opts.join("");
    if (want) sel.value = want;
  }

  function sideClass(side) {
    const s = String(side || "").toLowerCase();
    if (s === "long" || s === "call") return "side-long";
    if (s === "short" || s === "put") return "side-short";
    return "side-none";
  }

  function billingCell(log) {
    const b = log.billing || {};
    const tin = fmtTokens(b.prompt_tokens);
    const tout = fmtTokens(b.completion_tokens);
    const cin = fmtUsd(b.prompt_cost_usd);
    const cout = fmtUsd(b.completion_cost_usd);
    return {
      tokens: `<span class="mono">${escapeHtml(tin)}</span> / <span class="mono">${escapeHtml(tout)}</span>`,
      cost: `<span class="mono">${escapeHtml(cin)}</span> / <span class="mono">${escapeHtml(cout)}</span>`,
      total: b.total_cost_usd != null ? fmtUsd(b.total_cost_usd) : "",
    };
  }

  function metaLine(log) {
    const req = log.request || {};
    const meta = req.payload_meta || {};
    const bits = [];
    if (req.temperature != null) bits.push(`temp ${req.temperature}`);
    if (req.max_tokens != null) bits.push(`max_tokens ${req.max_tokens}`);
    if (meta.m1_n != null) bits.push(`m1×${meta.m1_n}`);
    if (meta.hybrid) bits.push("hybrid");
    if (meta.short_prompt_mode) bits.push("short");
    if (Array.isArray(meta.indicator_ids) && meta.indicator_ids.length) {
      bits.push(`ind ${meta.indicator_ids.length}`);
    }
    if (log.confidence != null) {
      bits.push(`conf ${(Number(log.confidence) * 100).toFixed(0)}%`);
    }
    const bill = log.billing || {};
    if (bill.total_cost_usd != null) bits.push(`Σ ${fmtUsd(bill.total_cost_usd)}`);
    return bits.join(" · ");
  }

  /** Строка таблицы с раскрываемыми request/response. */
  function rowHtml(log) {
    const st = String(log.status || "ok");
    const bill = billingCell(log);
    const conf =
      log.confidence != null
        ? ` ${(Number(log.confidence) * 100).toFixed(0)}%`
        : "";
    const err = log.error_message
      ? `<div class="llm-err">${escapeHtml(log.error_message)}</div>`
      : "";
    const resp = log.response_text
      ? `<details class="llm-details">
          <summary>Текст ответа</summary>
          <pre class="llm-pre">${escapeHtml(log.response_text)}</pre>
        </details>`
      : "";
    const hasReq =
      (log.request_display && String(log.request_display).trim()) ||
      (log.request && log.request.has_messages);
    const reqBlock = hasReq
      ? `<details class="llm-details" data-log-id="${escapeHtml(log.id)}" data-kind="request">
          <summary>Запрос</summary>
          <pre class="llm-pre llm-pre-req">${escapeHtml(log.request_display || "Загрузка…")}</pre>
        </details>`
      : "";
    const levels = log.chart_levels
      ? `<details class="llm-details">
          <summary>chart_levels</summary>
          <pre class="llm-pre">${escapeHtml(JSON.stringify(log.chart_levels, null, 2))}</pre>
        </details>`
      : "";
    const meta = metaLine(log);
    return `<tr class="llm-row" data-id="${escapeHtml(log.id)}">
      <td class="mono nowrap">${escapeHtml(fmtTs(log.created_at))}</td>
      <td>${escapeHtml(log.instrument || "—")}</td>
      <td><span class="llm-status llm-status-${escapeHtml(st)}">${escapeHtml(st)}</span></td>
      <td class="${sideClass(log.side)}">${escapeHtml((log.side || "—") + conf)}</td>
      <td class="xs muted">${escapeHtml(log.model || "—")}</td>
      <td class="mono">${log.latency_ms != null ? escapeHtml(String(log.latency_ms)) + " ms" : "—"}</td>
      <td>${bill.tokens}</td>
      <td title="${escapeHtml(bill.total ? "Σ " + bill.total : "")}">${bill.cost}</td>
      <td class="llm-payload">
        ${err}
        ${resp}
        ${reqBlock}
        ${levels}
        ${meta ? `<div class="llm-meta muted">${escapeHtml(meta)}</div>` : ""}
      </td>
    </tr>`;
  }

  async function expandFullRequest(details) {
    const logId = details.getAttribute("data-log-id");
    const pre = details.querySelector("pre");
    if (!logId || !pre || details.dataset.loaded === "1") return;
    details.dataset.loaded = "1";
    try {
      const data = await api(`/api/bots/${botId}/llm/logs/${encodeURIComponent(logId)}`);
      const log = data.log || {};
      pre.textContent =
        log.request_display ||
        (log.request
          ? JSON.stringify(log.request, null, 2)
          : "(пустой request)");
    } catch (e) {
      pre.textContent = `Не удалось загрузить полный запрос: ${e.message || e}`;
      details.dataset.loaded = "0";
    }
  }

  function wireDetails(tbody) {
    tbody.querySelectorAll("details[data-kind=request]").forEach((el) => {
      el.addEventListener("toggle", () => {
        if (el.open) void expandFullRequest(el);
      });
    });
  }

  async function loadLogs() {
    const status = $("f-status").value;
    const instrument = $("f-instrument").value;
    const limit = $("f-limit").value || "50";
    const qs = new URLSearchParams({ limit: String(limit) });
    if (status) qs.set("status", status);
    if (instrument) qs.set("instrument", instrument);
    $("logs-meta").textContent = "Загрузка…";
    const t0 = performance.now();
    const data = await api(`/api/bots/${botId}/llm/logs?${qs}`);
    const ms = Math.round(performance.now() - t0);
    const logs = data.logs || [];
    fillStats(data.stats, logs);
    fillInstruments(data.instruments || [], instrument);
    const body = $("tbl-body");
    if (!logs.length) {
      body.innerHTML =
        '<tr><td colspan="9" class="muted">Запросов пока нет. Запустите анализ на графике или из Telegram.</td></tr>';
    } else {
      body.innerHTML = logs.map(rowHtml).join("");
      wireDetails(body);
    }
    $("logs-meta").textContent = `${logs.length} записей · ${ms} ms`;
  }

  $("btn-reload").onclick = () => void loadLogs().catch((e) => alert(e.message));
  $("f-status").onchange = () => void loadLogs().catch((e) => alert(e.message));
  $("f-instrument").onchange = () => void loadLogs().catch((e) => alert(e.message));
  $("f-limit").onchange = () => void loadLogs().catch((e) => alert(e.message));

  Promise.all([api(`/api/bots/${botId}`), loadLogs()])
    .then(([b]) => fillHeader(b))
    .catch((e) => alert(e.message));
})();
