/**
 * Настройки бота — /bots/{id}/settings.
 * Impulse-поля + импорт с platform (MySQL) или JSON.
 */
(function () {
  const parts = location.pathname.split("/").filter(Boolean);
  const botId = parts[0] === "bots" ? parts[1] : null;
  if (!botId) {
    alert("Некорректный URL настроек");
    return;
  }

  let bot = null;
  /** @type {array} текущие профили в таблице */
  let profiles = [];

  const $ = (id) => document.getElementById(id);
  const botHref = `/bots/${botId}`;
  $("link-bot").href = botHref;
  $("link-bot-bottom").href = botHref;
  $("bot-name-link").href = botHref;
  if ($("link-log")) $("link-log").href = `/bots/${botId}/log`;

  document.querySelectorAll("[data-hint]").forEach((el) => {
    el.textContent = window.impulseHint(el.getAttribute("data-hint"));
  });

  async function api(path, opts) {
    const res = await fetch(path, opts);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  function impulseOf(b) {
    return (b && b.settings && b.settings.impulse) || {};
  }

  /**
   * Нормализация профиля к формату platform: candle_count + multiplier.
   * Старые боты с матрицей candle_multipliers → берём наибольший N (как PHP array_key_last).
   */
  function countMultOf(p) {
    if (p.candle_count != null && p.multiplier != null && p.multiplier !== "") {
      const count = Math.max(1, Math.min(8, Number(p.candle_count) || 1));
      const mult = Number(p.multiplier);
      if (Number.isFinite(mult) && mult > 0) return { count, mult };
    }
    const m = p.candle_multipliers || {};
    const keys = Object.keys(m)
      .map((k) => Number(k))
      .filter((n) => Number.isFinite(n) && n >= 1 && n <= 8)
      .sort((a, b) => a - b);
    if (keys.length) {
      const n = keys[keys.length - 1];
      const mult = Number(m[n] ?? m[String(n)]);
      return { count: n, mult: Number.isFinite(mult) && mult > 0 ? mult : 3 };
    }
    return { count: 1, mult: 3 };
  }

  function renderProfiles() {
    const body = $("profiles-body");
    body.innerHTML = profiles
      .map((p, i) => {
        const id = p.id || `profile_${i}`;
        const cm = countMultOf(p);
        return `<tr data-idx="${i}">
          <td><input type="checkbox" class="p-en" ${p.enabled !== false ? "checked" : ""} /></td>
          <td><input type="checkbox" class="p-lvl" ${p.filter_enabled !== false ? "checked" : ""} title="LVL filter для профиля" /></td>
          <td><input class="p-emoji" value="${escapeAttr(p.emoji || "")}" maxlength="8" /></td>
          <td><input class="p-label" value="${escapeAttr(p.label || "")}" maxlength="32" /></td>
          <td><code class="p-id">${escapeHtml(id)}</code></td>
          <td><input type="number" class="p-count" min="1" max="8" step="1" value="${cm.count}" title="Свечей (N)" /></td>
          <td><input type="number" class="p-mult" min="0.5" max="20" step="0.01" value="${cm.mult}" title="Множитель к mean" /></td>
        </tr>`;
      })
      .join("");
  }

  function readProfilesFromDom() {
    const rows = [...$("profiles-body").querySelectorAll("tr")];
    return rows.map((tr, i) => {
      const base = profiles[i] || {};
      const id = base.id || `profile_${i}`;
      let count = Math.round(Number(tr.querySelector(".p-count").value));
      if (!Number.isFinite(count)) count = 1;
      count = Math.max(1, Math.min(8, count));
      let mult = Number(tr.querySelector(".p-mult").value);
      if (!Number.isFinite(mult) || mult < 0.5) mult = 3;
      mult = Math.max(0.5, Math.min(20, mult));
      // Пишем только candle_count + multiplier (без матрицы ×1…×4)
      const { candle_multipliers: _drop, ...rest } = base;
      return {
        ...rest,
        id,
        enabled: tr.querySelector(".p-en").checked,
        filter_enabled: tr.querySelector(".p-lvl").checked,
        emoji: tr.querySelector(".p-emoji").value,
        label: tr.querySelector(".p-label").value,
        candle_count: count,
        multiplier: mult,
      };
    });
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }
  function escapeAttr(s) {
    return escapeHtml(s).replace(/`/g, "");
  }

  function fillImpulse(imp) {
    $("f-count").value = imp.count ?? 400;
    $("f-history").value = imp.history_period ?? 100;
    $("f-trim-low").value = imp.trim_low_count ?? 10;
    $("f-trim-high").value = imp.trim_high_count ?? 10;
    $("f-max-pct").value = imp.max_percent_default ?? 120;
    const series = imp.max_percent_series || {};
    $("f-max-pct-1").value = series[1] ?? series["1"] ?? 110;
    $("f-max-pct-2").value = series[2] ?? series["2"] ?? 130;
    $("f-max-longest").value = imp.max_only_longest === false ? "0" : "1";
    $("f-overlay-htf").value = imp.overlay_forming_htf === false ? "0" : "1";
    $("f-m5").value = imp.m5_take ?? 80;
    $("f-m15").value = imp.m15_take ?? 60;
    $("f-m30").value = imp.m30_take ?? 40;
    $("f-scan-iv").value = imp.scan_interval_sec ?? 2;
    $("f-timing").value = imp.signal_timing === "closed" ? "closed" : "live";
    $("f-eval-prev").value = imp.eval_prev_candle === false ? "0" : "1";
    $("f-wick").value = imp.live_candle_wick_signals ? "1" : "0";
    $("f-send-all").value = imp.send_all_bar_alerts === false ? "0" : "1";
    $("f-occ-paper").value = imp.occupancy_blocks_paper === false ? "0" : "1";
    $("f-occ-alerts").value = imp.occupancy_blocks_alerts ? "1" : "0";
    $("f-occ-scope").value = imp.occupancy_scope === "bot" ? "bot" : "instrument";
    $("f-min-conf").value = imp.min_confidence ?? 0;
    $("f-tg-on").value = imp.telegram_enabled ? "1" : "0";
    $("f-tg-token").value = imp.telegram_bot_token || "";
    $("f-tg-chat").value = imp.telegram_chat_id || "";
    profiles =
      Array.isArray(imp.profiles) && imp.profiles.length
        ? JSON.parse(JSON.stringify(imp.profiles))
        : defaultProfiles();
    renderProfiles();
  }

  /** Дефолты как ImpulseLvl1minConfig::defaultProfiles() на platform. */
  function defaultProfiles() {
    return [
      { id: "extra_wl", enabled: true, label: "сильный", emoji: "⚪", filter_enabled: true, candle_count: 3, multiplier: 4.75 },
      { id: "extra", enabled: true, label: "обычный", emoji: "🟢", filter_enabled: true, candle_count: 1, multiplier: 3.5 },
      { id: "extreme", enabled: true, label: "частый", emoji: "🟡", filter_enabled: true, candle_count: 3, multiplier: 4.25 },
      { id: "structure", enabled: true, label: "мягкий", emoji: "🟣", filter_enabled: true, candle_count: 1, multiplier: 3.0 },
    ];
  }

  function collectImpulse() {
    const prev = impulseOf(bot);
    return {
      ...prev,
      count: Number($("f-count").value) || 400,
      history_period: Number($("f-history").value) || 100,
      trim_low_count: Number($("f-trim-low").value) || 0,
      trim_high_count: Number($("f-trim-high").value) || 0,
      max_percent_default: Number($("f-max-pct").value) || 120,
      max_percent_series: {
        1: Number($("f-max-pct-1").value) || 110,
        2: Number($("f-max-pct-2").value) || 130,
      },
      max_only_longest: $("f-max-longest").value === "1",
      overlay_forming_htf: $("f-overlay-htf").value === "1",
      m5_take: Number($("f-m5").value) || 80,
      m15_take: Number($("f-m15").value) || 60,
      m30_take: Number($("f-m30").value) || 40,
      scan_interval_sec: Number($("f-scan-iv").value) || 2,
      signal_timing: $("f-timing").value === "closed" ? "closed" : "live",
      eval_prev_candle: $("f-eval-prev").value === "1",
      live_candle_wick_signals: $("f-wick").value === "1",
      send_all_bar_alerts: $("f-send-all").value === "1",
      occupancy_blocks_paper: $("f-occ-paper").value === "1",
      occupancy_blocks_alerts: $("f-occ-alerts").value === "1",
      occupancy_scope: $("f-occ-scope").value === "bot" ? "bot" : "instrument",
      min_confidence: Number($("f-min-conf").value) || 0,
      telegram_enabled: $("f-tg-on").value === "1",
      telegram_bot_token: $("f-tg-token").value.trim(),
      telegram_chat_id: $("f-tg-chat").value.trim(),
      telegram_send_chart: true,
      profiles: readProfilesFromDom(),
      // дублируем флаги в impulse для совместимости с merge/platform JSON
      entry_side_mode: $("f-entry").value,
      lvl_filter: $("f-lvl").value === "1",
      max_enabled: $("f-max").value === "1",
    };
  }

  function fillSettings(b) {
    $("bot-name-link").textContent = b.settings.name;
    document.title = `Настройки · ${b.settings.name}`;
    $("bot-mode").textContent = b.settings.trading_mode;
    $("bot-status").textContent = b.status;
    $("bot-status").className = "pill " + b.status;
    $("f-name").value = b.settings.name;
    $("f-mode").value = b.settings.trading_mode;
    $("f-entry").value = b.settings.entry_side_mode;
    $("f-lvl").value = b.settings.lvl_filter ? "1" : "0";
    $("f-max").value = b.settings.max_enabled ? "1" : "0";
    $("f-workers").value = b.settings.scan_workers;
    $("f-universe-mode").value = b.settings.universe.mode;
    $("f-topn").value = b.settings.universe.top_n;
    $("f-turnover").value = b.settings.universe.min_turnover24h;
    $("f-whitelist").value = (b.settings.universe.whitelist || []).join(", ");
    $("f-blacklist").value = (b.settings.universe.blacklist || []).join(", ");
    $("f-stake").value = b.settings.risk.stake_usdt;
    $("f-leverage").value = b.settings.risk.leverage;
    $("f-max-open").value = b.settings.risk.max_open_trades;
    $("f-daily-loss").value = b.settings.risk.daily_loss_usdt;
    $("f-sl").value = b.settings.risk.sl_percent;
    $("f-tp").value = b.settings.risk.tp_percent;
    $("f-hold").value = b.settings.risk.max_hold_bars;
    fillImpulse(impulseOf(b));
  }

  function collectSettings() {
    const whitelist = $("f-whitelist")
      .value.split(/[,\s]+/)
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    const blacklist = $("f-blacklist")
      .value.split(/[,\s]+/)
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    return {
      ...bot.settings,
      name: $("f-name").value,
      trading_mode: $("f-mode").value,
      entry_side_mode: $("f-entry").value,
      lvl_filter: $("f-lvl").value === "1",
      max_enabled: $("f-max").value === "1",
      scan_workers: Number($("f-workers").value) || 4,
      impulse: collectImpulse(),
      universe: {
        ...bot.settings.universe,
        mode: $("f-universe-mode").value,
        top_n: Number($("f-topn").value),
        min_turnover24h: Number($("f-turnover").value),
        whitelist,
        blacklist,
      },
      risk: {
        ...bot.settings.risk,
        stake_usdt: Number($("f-stake").value),
        leverage: Number($("f-leverage").value),
        max_open_trades: Number($("f-max-open").value),
        daily_loss_usdt: Number($("f-daily-loss").value),
        sl_percent: Number($("f-sl").value),
        tp_percent: Number($("f-tp").value),
        max_hold_bars: Number($("f-hold").value),
      },
    };
  }

  $("settings-form").onsubmit = async (ev) => {
    ev.preventDefault();
    try {
      bot = await api(`/api/bots/${botId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collectSettings()),
      });
      fillSettings(bot);
      $("save-msg").textContent = "Сохранено";
      setTimeout(() => {
        $("save-msg").textContent = "";
      }, 2000);
    } catch (e) {
      alert(e.message);
    }
  };

  async function loadPlatformBots() {
    const sel = $("f-platform-bot");
    try {
      const list = await api("/api/platform/impulse-bots");
      sel.innerHTML =
        '<option value="">— выберите бота platform —</option>' +
        list
          .map(
            (b) =>
              `<option value="${b.id}">#${b.id} ${escapeHtml(b.name)} · ${b.type} · ${b.profiles} проф. · ${b.entry_side_mode}</option>`
          )
          .join("");
      // Удобный дефолт: Impulse LVL 1min #47
      if (list.some((b) => b.id === 47)) sel.value = "47";
    } catch (e) {
      sel.innerHTML = `<option value="">platform недоступен: ${escapeHtml(e.message)}</option>`;
    }
  }

  $("btn-import-platform").onclick = async () => {
    const pid = $("f-platform-bot").value;
    if (!pid) {
      alert("Выберите бота platform");
      return;
    }
    try {
      $("import-msg").textContent = "Импорт…";
      bot = await api(`/api/bots/${botId}/import-platform`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ platform_bot_id: Number(pid) }),
      });
      fillSettings(bot);
      $("import-msg").textContent = `Импортировано с #${pid}. Нажмите «Сохранить», если правили дальше.`;
    } catch (e) {
      $("import-msg").textContent = "";
      alert(e.message);
    }
  };

  $("btn-import-json").onclick = async () => {
    const raw = $("f-import-json").value.trim();
    if (!raw) {
      alert("Вставьте JSON");
      return;
    }
    let payload;
    try {
      payload = JSON.parse(raw);
    } catch (e) {
      alert("Невалидный JSON: " + e.message);
      return;
    }
    try {
      $("import-msg").textContent = "Импорт JSON…";
      bot = await api(`/api/bots/${botId}/import-platform`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      fillSettings(bot);
      $("import-msg").textContent = "JSON применён и сохранён.";
    } catch (e) {
      $("import-msg").textContent = "";
      alert(e.message);
    }
  };

  Promise.all([api(`/api/bots/${botId}`), loadPlatformBots()])
    .then(([b]) => {
      bot = b;
      fillSettings(b);
    })
    .catch((err) => alert(err.message));
})();
