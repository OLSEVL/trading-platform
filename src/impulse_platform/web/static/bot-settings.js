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

  function multOf(p, n) {
    const m = p.candle_multipliers || {};
    const v = m[n] ?? m[String(n)];
    if (v != null && v !== "") return Number(v);
    // legacy: один multiplier на candle_count
    if (Number(p.candle_count) === n && p.multiplier != null) return Number(p.multiplier);
    return "";
  }

  function renderProfiles() {
    const body = $("profiles-body");
    body.innerHTML = profiles
      .map((p, i) => {
        const id = p.id || `profile_${i}`;
        return `<tr data-idx="${i}">
          <td><input type="checkbox" class="p-en" ${p.enabled !== false ? "checked" : ""} /></td>
          <td><input type="checkbox" class="p-lvl" ${p.filter_enabled !== false ? "checked" : ""} title="LVL filter для профиля" /></td>
          <td><input class="p-emoji" value="${escapeAttr(p.emoji || "")}" maxlength="8" /></td>
          <td><input class="p-label" value="${escapeAttr(p.label || "")}" maxlength="32" /></td>
          <td><code class="p-id">${escapeHtml(id)}</code></td>
          <td><input type="number" class="p-m1" step="0.01" min="0" value="${multOf(p, 1)}" /></td>
          <td><input type="number" class="p-m2" step="0.01" min="0" value="${multOf(p, 2)}" /></td>
          <td><input type="number" class="p-m3" step="0.01" min="0" value="${multOf(p, 3)}" /></td>
          <td><input type="number" class="p-m4" step="0.01" min="0" value="${multOf(p, 4)}" /></td>
        </tr>`;
      })
      .join("");
  }

  function readProfilesFromDom() {
    const rows = [...$("profiles-body").querySelectorAll("tr")];
    return rows.map((tr, i) => {
      const base = profiles[i] || {};
      const id = base.id || `profile_${i}`;
      const multipliers = {};
      [1, 2, 3, 4].forEach((n) => {
        const raw = tr.querySelector(`.p-m${n}`).value;
        if (raw !== "" && Number.isFinite(Number(raw)) && Number(raw) > 0) {
          multipliers[n] = Number(raw);
        }
      });
      return {
        ...base,
        id,
        enabled: tr.querySelector(".p-en").checked,
        filter_enabled: tr.querySelector(".p-lvl").checked,
        emoji: tr.querySelector(".p-emoji").value,
        label: tr.querySelector(".p-label").value,
        candle_multipliers: multipliers,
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
    profiles =
      Array.isArray(imp.profiles) && imp.profiles.length
        ? JSON.parse(JSON.stringify(imp.profiles))
        : defaultProfiles();
    renderProfiles();
  }

  /** Дефолтные профили как в impulse/config.py — если impulse ещё пустой. */
  function defaultProfiles() {
    return [
      { id: "extra_wl", enabled: true, label: "сильный", emoji: "⚪", filter_enabled: true, candle_multipliers: { 1: 2.5, 2: 3.1, 3: 3.7, 4: 4.3 } },
      { id: "extra", enabled: true, label: "обычный", emoji: "🟢", filter_enabled: true, candle_multipliers: { 2: 2.9, 3: 3.4, 4: 3.9 } },
      { id: "extreme", enabled: true, label: "частый", emoji: "🟡", filter_enabled: true, candle_multipliers: { 2: 2.7, 3: 3.1, 4: 3.5 } },
      { id: "structure", enabled: true, label: "мягкий", emoji: "🟣", filter_enabled: true, candle_multipliers: { 2: 2.5, 3: 2.8, 4: 3.1 } },
      { id: "structure_no_lvl", enabled: true, label: "без LVL", emoji: "🟤", filter_enabled: false, candle_multipliers: { 1: 2.7, 2: 3.3, 3: 3.9, 4: 4.5 } },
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
