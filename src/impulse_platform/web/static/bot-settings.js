/**
 * Настройки бота — /bots/{id}/settings.
 * Тематические блоки + редактирование полного settings JSON (как на platform).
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
    if (!body) return; // у SL/ST секция профилей снята из DOM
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

  /** Безопасно писать value, если поле есть в DOM (у SL/ST Impulse-поля сняты). */
  function setVal(id, v) {
    const el = $(id);
    if (el) el.value = v;
  }

  function fillImpulse(imp) {
    // Общие ops — есть у всех стратегий
    setVal("f-scan-iv", imp.scan_interval_sec ?? 2);
    setVal("f-occ-paper", imp.occupancy_blocks_paper === false ? "0" : "1");
    setVal("f-occ-alerts", imp.occupancy_blocks_alerts ? "1" : "0");
    setVal("f-occ-scope", imp.occupancy_scope === "bot" ? "bot" : "instrument");
    setVal("f-tg-on", imp.telegram_enabled ? "1" : "0");
    setVal("f-tg-token", imp.telegram_bot_token || "");
    setVal("f-tg-chat", imp.telegram_chat_id || "");
    setVal("f-tg-auto", imp.telegram_auto_subscribe === false ? "0" : "1");
    const subs = Array.isArray(imp.telegram_subscribers)
      ? imp.telegram_subscribers
      : [];
    setVal("f-tg-subs", subs.map((s) => String(s).trim()).filter(Boolean).join("\n"));
    renderTgRecipients();

    // Impulse-алгоритм / профили — только если узлы ещё в DOM (strategy=impulse)
    if (!$("f-count") || !$("profiles-body")) return;
    setVal("f-count", imp.count ?? 400);
    setVal("f-history", imp.history_period ?? 100);
    setVal("f-trim-low", imp.trim_low_count ?? 10);
    setVal("f-trim-high", imp.trim_high_count ?? 10);
    setVal("f-max-pct", imp.max_percent_default ?? 120);
    const series = imp.max_percent_series || {};
    setVal("f-max-pct-1", series[1] ?? series["1"] ?? 110);
    setVal("f-max-pct-2", series[2] ?? series["2"] ?? 130);
    setVal("f-max-longest", imp.max_only_longest === false ? "0" : "1");
    setVal("f-overlay-htf", imp.overlay_forming_htf === false ? "0" : "1");
    setVal("f-m5", imp.m5_take ?? 80);
    setVal("f-m15", imp.m15_take ?? 60);
    setVal("f-m30", imp.m30_take ?? 40);
    setVal("f-timing", imp.signal_timing === "closed" ? "closed" : "live");
    setVal("f-eval-prev", imp.eval_prev_candle === false ? "0" : "1");
    setVal("f-wick", imp.live_candle_wick_signals ? "1" : "0");
    setVal("f-send-all", imp.send_all_bar_alerts === false ? "0" : "1");
    setVal("f-min-conf", imp.min_confidence ?? 0);
    profiles =
      Array.isArray(imp.profiles) && imp.profiles.length
        ? JSON.parse(JSON.stringify(imp.profiles))
        : defaultProfiles();
    renderProfiles();
  }

  /** Разбор textarea подписчиков → list chat_id. */
  function readTgSubscribers() {
    const raw = ($("f-tg-subs") && $("f-tg-subs").value) || "";
    const parts = raw.replace(/;/g, ",").split(/[\n,]+/);
    const out = [];
    const seen = new Set();
    for (const p of parts) {
      const id = String(p || "").trim();
      if (!id || seen.has(id)) continue;
      seen.add(id);
      out.push(id);
    }
    return out;
  }

  /** Primary + subscribers → UI «Сейчас в рассылке». */
  function renderTgRecipients() {
    const primary = (($("f-tg-chat") && $("f-tg-chat").value) || "").trim();
    const subs = readTgSubscribers();
    const ids = [];
    const seen = new Set();
    if (primary) {
      ids.push(primary);
      seen.add(primary);
    }
    for (const s of subs) {
      if (seen.has(s)) continue;
      seen.add(s);
      ids.push(s);
    }
    const summary = $("tg-recipients-summary");
    const list = $("tg-recipients-list");
    if (summary) {
      summary.textContent =
        `получателей: ${ids.length}` +
        (subs.length ? ` · по подписке: ${subs.length}` : "");
    }
    if (list) {
      list.innerHTML = ids.length
        ? ids
            .map((id) => {
              const isPrimary = primary && id === primary;
              return `<li class="${isPrimary ? "tg-primary" : ""}">${escapeHtml(id)}${
                isPrimary ? ' <span class="muted">(основной)</span>' : ""
              }</li>`;
            })
            .join("")
        : '<li class="muted">Пока пусто — укажите Chat ID или Discover после /start</li>';
    }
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

  function currentStrategy() {
    return ($("f-strategy") && $("f-strategy").value) || "impulse";
  }

  /**
   * Парковка узлов по стратегии: чужие блоки снимаем из DOM (не hidden).
   * Impulse / профили / LVL / MAX / timing живут только при strategy=impulse
   * (Impulse Bybit #1). У Strong Level / Strong Trend их в странице нет.
   */
  const strategyPark = new Map(); // key -> { parent, next, node }

  function parkNode(el) {
    if (!el || !el.parentNode) return;
    const key = el.id || el.getAttribute("href") || el;
    if (strategyPark.has(key)) return;
    strategyPark.set(key, { parent: el.parentNode, next: el.nextSibling, node: el });
    el.remove();
  }

  function unparkNode(key) {
    const slot = strategyPark.get(key);
    if (!slot) return;
    const { parent, next, node } = slot;
    if (next && next.parentNode === parent) parent.insertBefore(node, next);
    else parent.appendChild(node);
    strategyPark.delete(key);
  }

  /** Совпадение strategy с data-for-strategy: точное или префикс `rdn_*`. */
  function strategyAllowed(allowList, strategy) {
    return allowList.some((a) => {
      if (a === strategy) return true;
      // Wildcard: "rdn_*" → любой strategy, начинающийся с "rdn_"
      if (a.length > 1 && a.endsWith("*")) {
        return strategy.indexOf(a.slice(0, -1)) === 0;
      }
      return false;
    });
  }

  function applyStrategyUi(strategy) {
    // Сначала вернуть всё припаркованное, потом снова снять лишнее —
    // так смена strategy в селекте восстанавливает Impulse-блоки.
    [...strategyPark.keys()].forEach(unparkNode);

    document.querySelectorAll("[data-for-strategy]").forEach((el) => {
      const allow = (el.getAttribute("data-for-strategy") || "")
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      if (!strategyAllowed(allow, strategy)) parkNode(el);
    });
  }

  function numOr(id, d) {
    const el = $(id);
    if (!el) return d;
    const n = Number(el.value);
    return Number.isFinite(n) ? n : d;
  }

  function flagOr(id, onVal, d) {
    const el = $(id);
    if (!el) return d;
    return el.value === onVal;
  }

  function strOr(id, d) {
    const el = $(id);
    return el && el.value ? el.value : d;
  }

  /** Общие INP-фильтры RdnScalp → settings.rdn_common */
  function collectRdnCommon() {
    const prev = (bot && bot.settings && bot.settings.rdn_common) || {};
    return {
      ...prev,
      min_turnover24h: numOr("f-rdn-min-turn", prev.min_turnover24h != null ? prev.min_turnover24h : 5000000),
      min_change24h_pct: numOr("f-rdn-min-chg", prev.min_change24h_pct != null ? prev.min_change24h_pct : 3),
      linear_usdt_only: flagOr("f-rdn-linear", "1", prev.linear_usdt_only !== false),
      phase_pause_breakouts: flagOr("f-rdn-phase-pause", "1", !!prev.phase_pause_breakouts),
    };
  }

  function fillRdnCommon(cfg) {
    const c = cfg || {};
    if ($("f-rdn-min-turn")) $("f-rdn-min-turn").value = c.min_turnover24h != null ? c.min_turnover24h : 5000000;
    if ($("f-rdn-min-chg")) $("f-rdn-min-chg").value = c.min_change24h_pct != null ? c.min_change24h_pct : 3;
    if ($("f-rdn-linear")) $("f-rdn-linear").value = c.linear_usdt_only === false ? "0" : "1";
    if ($("f-rdn-phase-pause")) $("f-rdn-phase-pause").value = c.phase_pause_breakouts ? "1" : "0";
  }

  /** Собрать блок настроек активной rdn_* стратегии из DOM. */
  function collectRdnStrategy(sid) {
    const prev = (bot && bot.settings && bot.settings[sid]) || {};
    switch (sid) {
      case "rdn_pull":
        return {
          ...prev,
          level_tf: strOr("f-rdn-pull-tf", prev.level_tf || "15"),
          pre_break_pct: numOr("f-rdn-pull-pre", prev.pre_break_pct != null ? prev.pre_break_pct : 0.05),
          two_wave_exit: flagOr("f-rdn-pull-2w", "1", prev.two_wave_exit !== false),
          wave1_fraction: numOr("f-rdn-pull-w1", prev.wave1_fraction != null ? prev.wave1_fraction : 0.5),
          cancel_retrace_pct: numOr("f-rdn-pull-cancel", prev.cancel_retrace_pct != null ? prev.cancel_retrace_pct : 0.25),
          prefer_majors: flagOr("f-rdn-pull-majors", "1", prev.prefer_majors !== false),
        };
      case "rdn_sweep":
        return {
          ...prev,
          sweep_tf: strOr("f-rdn-sweep-tf", prev.sweep_tf || "1"),
          pierce_pct: numOr("f-rdn-sweep-pierce", prev.pierce_pct != null ? prev.pierce_pct : 0.08),
          reclaim_timeout_sec: numOr("f-rdn-sweep-reclaim", prev.reclaim_timeout_sec != null ? prev.reclaim_timeout_sec : 90),
          require_close_beyond: flagOr("f-rdn-sweep-beyond", "1", prev.require_close_beyond !== false),
          stop_beyond_extreme_pct: numOr("f-rdn-sweep-stop", prev.stop_beyond_extreme_pct != null ? prev.stop_beyond_extreme_pct : 0.05),
        };
      case "rdn_structure":
        return {
          ...prev,
          structure_tf: strOr("f-rdn-struct-tf", prev.structure_tf || "5"),
          min_correction_bars: numOr("f-rdn-struct-bars", prev.min_correction_bars != null ? prev.min_correction_bars : 3),
          stop_beyond_impulse_pct: numOr("f-rdn-struct-stop", prev.stop_beyond_impulse_pct != null ? prev.stop_beyond_impulse_pct : 0.1),
          leave_runner_pct: numOr("f-rdn-struct-runner", prev.leave_runner_pct != null ? prev.leave_runner_pct : 0.2),
        };
      case "rdn_retest":
        return {
          ...prev,
          zone_tf: strOr("f-rdn-retest-tf", prev.zone_tf || "15"),
          min_impulse_body_atr: numOr("f-rdn-retest-atr", prev.min_impulse_body_atr != null ? prev.min_impulse_body_atr : 1.5),
          max_zone_age_hours: numOr("f-rdn-retest-age", prev.max_zone_age_hours != null ? prev.max_zone_age_hours : 72),
          touch_tolerance_pct: numOr("f-rdn-retest-tol", prev.touch_tolerance_pct != null ? prev.touch_tolerance_pct : 0.08),
        };
      case "rdn_spoof":
        return {
          ...prev,
          wall_vs_median_mult: numOr("f-rdn-spoof-wall", prev.wall_vs_median_mult != null ? prev.wall_vs_median_mult : 8),
          min_reposts: numOr("f-rdn-spoof-reposts", prev.min_reposts != null ? prev.min_reposts : 2),
          confirm_window_ms: numOr("f-rdn-spoof-win", prev.confirm_window_ms != null ? prev.confirm_window_ms : 1500),
          enter_on_confirm_only: flagOr("f-rdn-spoof-confirm", "1", prev.enter_on_confirm_only !== false),
          book_depth: numOr("f-rdn-spoof-depth", prev.book_depth != null ? prev.book_depth : 50),
        };
      case "rdn_density":
        return {
          ...prev,
          wall_vs_median_mult: numOr("f-rdn-dens-wall", prev.wall_vs_median_mult != null ? prev.wall_vs_median_mult : 10),
          discount_pct: numOr("f-rdn-dens-disc", prev.discount_pct != null ? prev.discount_pct : 0.04),
          stop_beyond_wall_pct: numOr("f-rdn-dens-stop", prev.stop_beyond_wall_pct != null ? prev.stop_beyond_wall_pct : 0.06),
          eat_exit_ratio: numOr("f-rdn-dens-eat", prev.eat_exit_ratio != null ? prev.eat_exit_ratio : 0.45),
          book_depth: numOr("f-rdn-dens-depth", prev.book_depth != null ? prev.book_depth : 50),
        };
      case "rdn_impulse_break":
        return {
          ...prev,
          level_tf: strOr("f-rdn-ib-tf", prev.level_tf || "1"),
          pre_break_pct: numOr("f-rdn-ib-pre", prev.pre_break_pct != null ? prev.pre_break_pct : 0.03),
          burst_window_sec: numOr("f-rdn-ib-burst", prev.burst_window_sec != null ? prev.burst_window_sec : 3),
          exit_on_tape_fade: flagOr("f-rdn-ib-fade", "1", prev.exit_on_tape_fade !== false),
          min_turnover24h: numOr("f-rdn-ib-turn", prev.min_turnover24h != null ? prev.min_turnover24h : 200000000),
        };
      case "rdn_trendline":
        return {
          ...prev,
          tf: strOr("f-rdn-tl-tf", prev.tf || "5"),
          min_touches: numOr("f-rdn-tl-touches", prev.min_touches != null ? prev.min_touches : 3),
          with_trend_only: flagOr("f-rdn-tl-wtrend", "1", prev.with_trend_only !== false),
          stop_beyond_impulse_pct: numOr("f-rdn-tl-stop", prev.stop_beyond_impulse_pct != null ? prev.stop_beyond_impulse_pct : 0.12),
        };
      case "rdn_vol_harvest":
        return {
          ...prev,
          micro_tf_sec: numOr("f-rdn-vh-tf", prev.micro_tf_sec != null ? prev.micro_tf_sec : 15),
          enable_break: flagOr("f-rdn-vh-break", "1", prev.enable_break !== false),
          enable_retest: flagOr("f-rdn-vh-retest", "1", prev.enable_retest !== false),
          enable_trendline: flagOr("f-rdn-vh-tl", "1", prev.enable_trendline !== false),
          enable_structure: flagOr("f-rdn-vh-struct", "1", prev.enable_structure !== false),
          stake_scale: numOr("f-rdn-vh-stake", prev.stake_scale != null ? prev.stake_scale : 0.35),
          max_trades_per_hour: numOr("f-rdn-vh-max", prev.max_trades_per_hour != null ? prev.max_trades_per_hour : 30),
        };
      case "rdn_knife":
        return {
          ...prev,
          min_move24h_pct: numOr("f-rdn-knife-move", prev.min_move24h_pct != null ? prev.min_move24h_pct : 25),
          require_book_stall: flagOr("f-rdn-knife-stall", "1", prev.require_book_stall !== false),
          wall_vs_median_mult: numOr("f-rdn-knife-wall", prev.wall_vs_median_mult != null ? prev.wall_vs_median_mult : 12),
          leverage_cap: numOr("f-rdn-knife-lev", prev.leverage_cap != null ? prev.leverage_cap : 3),
          stake_scale: numOr("f-rdn-knife-stake", prev.stake_scale != null ? prev.stake_scale : 0.25),
          no_chase: flagOr("f-rdn-knife-chase", "1", prev.no_chase !== false),
        };
      default:
        return { ...prev };
    }
  }

  /** Заполнить DOM-поля из settings[sid] (после unpark нужной секции). */
  function fillRdnStrategy(sid, cfg) {
    const c = cfg || {};
    const set = (id, v) => { if ($(id)) $(id).value = v; };
    switch (sid) {
      case "rdn_pull":
        set("f-rdn-pull-tf", c.level_tf || "15");
        set("f-rdn-pull-pre", c.pre_break_pct != null ? c.pre_break_pct : 0.05);
        set("f-rdn-pull-2w", c.two_wave_exit === false ? "0" : "1");
        set("f-rdn-pull-w1", c.wave1_fraction != null ? c.wave1_fraction : 0.5);
        set("f-rdn-pull-cancel", c.cancel_retrace_pct != null ? c.cancel_retrace_pct : 0.25);
        set("f-rdn-pull-majors", c.prefer_majors === false ? "0" : "1");
        break;
      case "rdn_sweep":
        set("f-rdn-sweep-tf", c.sweep_tf || "1");
        set("f-rdn-sweep-pierce", c.pierce_pct != null ? c.pierce_pct : 0.08);
        set("f-rdn-sweep-reclaim", c.reclaim_timeout_sec != null ? c.reclaim_timeout_sec : 90);
        set("f-rdn-sweep-beyond", c.require_close_beyond === false ? "0" : "1");
        set("f-rdn-sweep-stop", c.stop_beyond_extreme_pct != null ? c.stop_beyond_extreme_pct : 0.05);
        break;
      case "rdn_structure":
        set("f-rdn-struct-tf", c.structure_tf || "5");
        set("f-rdn-struct-bars", c.min_correction_bars != null ? c.min_correction_bars : 3);
        set("f-rdn-struct-stop", c.stop_beyond_impulse_pct != null ? c.stop_beyond_impulse_pct : 0.1);
        set("f-rdn-struct-runner", c.leave_runner_pct != null ? c.leave_runner_pct : 0.2);
        break;
      case "rdn_retest":
        set("f-rdn-retest-tf", c.zone_tf || "15");
        set("f-rdn-retest-atr", c.min_impulse_body_atr != null ? c.min_impulse_body_atr : 1.5);
        set("f-rdn-retest-age", c.max_zone_age_hours != null ? c.max_zone_age_hours : 72);
        set("f-rdn-retest-tol", c.touch_tolerance_pct != null ? c.touch_tolerance_pct : 0.08);
        break;
      case "rdn_spoof":
        set("f-rdn-spoof-wall", c.wall_vs_median_mult != null ? c.wall_vs_median_mult : 8);
        set("f-rdn-spoof-reposts", c.min_reposts != null ? c.min_reposts : 2);
        set("f-rdn-spoof-win", c.confirm_window_ms != null ? c.confirm_window_ms : 1500);
        set("f-rdn-spoof-confirm", c.enter_on_confirm_only === false ? "0" : "1");
        set("f-rdn-spoof-depth", c.book_depth != null ? c.book_depth : 50);
        break;
      case "rdn_density":
        set("f-rdn-dens-wall", c.wall_vs_median_mult != null ? c.wall_vs_median_mult : 10);
        set("f-rdn-dens-disc", c.discount_pct != null ? c.discount_pct : 0.04);
        set("f-rdn-dens-stop", c.stop_beyond_wall_pct != null ? c.stop_beyond_wall_pct : 0.06);
        set("f-rdn-dens-eat", c.eat_exit_ratio != null ? c.eat_exit_ratio : 0.45);
        set("f-rdn-dens-depth", c.book_depth != null ? c.book_depth : 50);
        break;
      case "rdn_impulse_break":
        set("f-rdn-ib-tf", c.level_tf || "1");
        set("f-rdn-ib-pre", c.pre_break_pct != null ? c.pre_break_pct : 0.03);
        set("f-rdn-ib-burst", c.burst_window_sec != null ? c.burst_window_sec : 3);
        set("f-rdn-ib-fade", c.exit_on_tape_fade === false ? "0" : "1");
        set("f-rdn-ib-turn", c.min_turnover24h != null ? c.min_turnover24h : 200000000);
        break;
      case "rdn_trendline":
        set("f-rdn-tl-tf", c.tf || "5");
        set("f-rdn-tl-touches", c.min_touches != null ? c.min_touches : 3);
        set("f-rdn-tl-wtrend", c.with_trend_only === false ? "0" : "1");
        set("f-rdn-tl-stop", c.stop_beyond_impulse_pct != null ? c.stop_beyond_impulse_pct : 0.12);
        break;
      case "rdn_vol_harvest":
        set("f-rdn-vh-tf", c.micro_tf_sec != null ? c.micro_tf_sec : 15);
        set("f-rdn-vh-break", c.enable_break === false ? "0" : "1");
        set("f-rdn-vh-retest", c.enable_retest === false ? "0" : "1");
        set("f-rdn-vh-tl", c.enable_trendline === false ? "0" : "1");
        set("f-rdn-vh-struct", c.enable_structure === false ? "0" : "1");
        set("f-rdn-vh-stake", c.stake_scale != null ? c.stake_scale : 0.35);
        set("f-rdn-vh-max", c.max_trades_per_hour != null ? c.max_trades_per_hour : 30);
        break;
      case "rdn_knife":
        set("f-rdn-knife-move", c.min_move24h_pct != null ? c.min_move24h_pct : 25);
        set("f-rdn-knife-stall", c.require_book_stall === false ? "0" : "1");
        set("f-rdn-knife-wall", c.wall_vs_median_mult != null ? c.wall_vs_median_mult : 12);
        set("f-rdn-knife-lev", c.leverage_cap != null ? c.leverage_cap : 3);
        set("f-rdn-knife-stake", c.stake_scale != null ? c.stake_scale : 0.25);
        set("f-rdn-knife-chase", c.no_chase === false ? "0" : "1");
        break;
      default:
        break;
    }
  }

  function collectStrongTrend() {
    const prev = (bot && bot.settings && bot.settings.strong_trend_telegram) || {};
    return {
      ...prev,
      streak_len: Number($("f-st-streak") && $("f-st-streak").value) || 6,
      candle_strictness: ($("f-st-strict") && $("f-st-strict").value) || "strict",
      min_body_to_range_ratio: Number($("f-st-min-body") && $("f-st-min-body").value) || 0,
      max_body_to_range_ratio: Number($("f-st-max-body") && $("f-st-max-body").value) || 0,
      wait_opposite_then_continue: $("f-st-wait-opp") && $("f-st-wait-opp").value === "1",
      require_pullback_to_ma: $("f-st-pullback") && $("f-st-pullback").value === "1",
    };
  }

  function fillStrongTrend(cfg) {
    const c = cfg || {};
    if ($("f-st-streak")) $("f-st-streak").value = c.streak_len != null ? c.streak_len : 6;
    if ($("f-st-strict")) $("f-st-strict").value = c.candle_strictness || "strict";
    if ($("f-st-min-body")) $("f-st-min-body").value = c.min_body_to_range_ratio != null ? c.min_body_to_range_ratio : 0;
    if ($("f-st-max-body")) $("f-st-max-body").value = c.max_body_to_range_ratio != null ? c.max_body_to_range_ratio : 0;
    if ($("f-st-wait-opp")) $("f-st-wait-opp").value = c.wait_opposite_then_continue ? "1" : "0";
    if ($("f-st-pullback")) $("f-st-pullback").value = c.require_pullback_to_ma ? "1" : "0";
  }

  /** Параметры Strong Level (DGT+SMC) — отдельный блок, не impulse.profiles. */
  function collectStrongLevel() {
    const prev = (bot && bot.settings && bot.settings.strong_level) || {};
    return {
      ...prev,
      entry_mode: ($("f-slv-entry") && $("f-slv-entry").value) || "bounce",
      min_sources: Number($("f-slv-sources") && $("f-slv-sources").value) || 2,
      min_level_strength: Number($("f-slv-strength") && $("f-slv-strength").value) || 0,
      block_h1_flat: $("f-slv-h1flat") && $("f-slv-h1flat").value === "1",
      require_h1_alignment: !$("f-slv-h1align") || $("f-slv-h1align").value !== "0",
    };
  }

  function fillStrongLevel(cfg) {
    const c = cfg || {};
    if ($("f-slv-entry")) $("f-slv-entry").value = c.entry_mode || "bounce";
    if ($("f-slv-sources")) $("f-slv-sources").value = c.min_sources != null ? c.min_sources : 2;
    if ($("f-slv-strength")) $("f-slv-strength").value = c.min_level_strength != null ? c.min_level_strength : 0;
    if ($("f-slv-h1flat")) $("f-slv-h1flat").value = c.block_h1_flat ? "1" : "0";
    if ($("f-slv-h1align")) $("f-slv-h1align").value = c.require_h1_alignment === false ? "0" : "1";
  }

  /**
   * Ops для Strong Level / Strong Trend: TG / occupancy / scan interval.
   * Без профилей, LVL, MAX, timing — этих полей нет в DOM.
   */
  function collectOpsImpulse() {
    const prev = impulseOf(bot);
    return {
      scan_interval_sec: Number($("f-scan-iv") && $("f-scan-iv").value) || prev.scan_interval_sec || 2,
      occupancy_blocks_paper: !$("f-occ-paper") || $("f-occ-paper").value === "1",
      occupancy_blocks_alerts: $("f-occ-alerts") && $("f-occ-alerts").value === "1",
      occupancy_scope: $("f-occ-scope") && $("f-occ-scope").value === "bot" ? "bot" : "instrument",
      telegram_enabled: $("f-tg-on") && $("f-tg-on").value === "1",
      telegram_bot_token: (($("f-tg-token") && $("f-tg-token").value) || "").trim(),
      telegram_chat_id: (($("f-tg-chat") && $("f-tg-chat").value) || "").trim(),
      telegram_auto_subscribe: !$("f-tg-auto") || $("f-tg-auto").value !== "0",
      telegram_subscribers: readTgSubscribers(),
      telegram_send_chart: true,
      // Кнопка LLM на HIT-алертах source-бота
      telegram_analyst_llm_enabled: !$("f-tg-llm-btn") || $("f-tg-llm-btn").value !== "0",
      telegram_analyst_bot_id: (($("f-tg-analyst-id") && $("f-tg-analyst-id").value) || "").trim(),
    };
  }

  /** Настройки strategy=llm_analyst → settings.llm_analyst */
  function collectLlmAnalyst() {
    const prev = (bot && bot.settings && bot.settings.llm_analyst) || {};
    const idsRaw = (($("f-llm-indicators") && $("f-llm-indicators").value) || "").trim();
    const indicator_ids = idsRaw
      ? idsRaw.split(/[,;\s]+/).map((s) => s.trim()).filter(Boolean)
      : [];
    return {
      ...prev,
      model: (($("f-llm-model") && $("f-llm-model").value) || "openai/gpt-4.1-mini").trim(),
      temperature: Number($("f-llm-temp") && $("f-llm-temp").value) || 0.2,
      max_tokens: Number($("f-llm-max-tokens") && $("f-llm-max-tokens").value) || 900,
      timeout_sec: Number($("f-llm-timeout") && $("f-llm-timeout").value) || 120,
      short_prompt_mode: !$("f-llm-short") || $("f-llm-short").value !== "0",
      mtf_enabled: !$("f-llm-mtf") || $("f-llm-mtf").value !== "0",
      m1_take: Number($("f-llm-m1") && $("f-llm-m1").value) || 120,
      m5_take: Number($("f-llm-m5") && $("f-llm-m5").value) || 96,
      m15_take: Number($("f-llm-m15") && $("f-llm-m15").value) || 64,
      h1_take: Number($("f-llm-h1") && $("f-llm-h1").value) || 48,
      indicator_ids,
      user_question_default:
        (($("f-llm-question") && $("f-llm-question").value) || "").trim() ||
        "напиши ответ кратко, посчитай процент вероятности успеха анализа",
      hybrid_enabled: $("f-llm-hybrid") && $("f-llm-hybrid").value === "1",
      hybrid_source_bot_id: (($("f-llm-hybrid-src") && $("f-llm-hybrid-src").value) || "").trim(),
      hybrid_publish: ($("f-llm-hybrid-pub") && $("f-llm-hybrid-pub").value) || "always",
      telegram_llm_button_enabled: !$("f-llm-tg-btn") || $("f-llm-tg-btn").value !== "0",
      system_prompt: (($("f-llm-system") && $("f-llm-system").value) || "").trim(),
    };
  }

  function fillLlmAnalyst(cfg) {
    const c = cfg || {};
    if ($("f-llm-model")) $("f-llm-model").value = c.model || "openai/gpt-4.1-mini";
    if ($("f-llm-temp")) $("f-llm-temp").value = c.temperature != null ? c.temperature : 0.2;
    if ($("f-llm-max-tokens")) $("f-llm-max-tokens").value = c.max_tokens != null ? c.max_tokens : 900;
    if ($("f-llm-timeout")) $("f-llm-timeout").value = c.timeout_sec != null ? c.timeout_sec : 120;
    if ($("f-llm-short")) $("f-llm-short").value = c.short_prompt_mode === false ? "0" : "1";
    if ($("f-llm-mtf")) $("f-llm-mtf").value = c.mtf_enabled === false ? "0" : "1";
    if ($("f-llm-m1")) $("f-llm-m1").value = c.m1_take != null ? c.m1_take : 120;
    if ($("f-llm-m5")) $("f-llm-m5").value = c.m5_take != null ? c.m5_take : 96;
    if ($("f-llm-m15")) $("f-llm-m15").value = c.m15_take != null ? c.m15_take : 64;
    if ($("f-llm-h1")) $("f-llm-h1").value = c.h1_take != null ? c.h1_take : 48;
    if ($("f-llm-indicators"))
      $("f-llm-indicators").value = Array.isArray(c.indicator_ids)
        ? c.indicator_ids.join(", ")
        : "";
    if ($("f-llm-question"))
      $("f-llm-question").value =
        c.user_question_default ||
        "напиши ответ кратко, посчитай процент вероятности успеха анализа";
    if ($("f-llm-hybrid")) $("f-llm-hybrid").value = c.hybrid_enabled ? "1" : "0";
    if ($("f-llm-hybrid-src")) $("f-llm-hybrid-src").value = c.hybrid_source_bot_id || "";
    if ($("f-llm-hybrid-pub")) $("f-llm-hybrid-pub").value = c.hybrid_publish || "always";
    if ($("f-llm-tg-btn"))
      $("f-llm-tg-btn").value = c.telegram_llm_button_enabled === false ? "0" : "1";
    if ($("f-llm-system")) $("f-llm-system").value = c.system_prompt || "";
  }

  /** Полный Impulse-конфиг — только когда алгоритм/профили в DOM (Impulse Bybit #1). */
  function collectImpulse() {
    const prev = impulseOf(bot);
    const num = (id, d) => {
      const el = $(id);
      if (!el) return d;
      const n = Number(el.value);
      return Number.isFinite(n) ? n : d;
    };
    const flag = (id, onVal) => {
      const el = $(id);
      return el ? el.value === onVal : false;
    };
    return {
      ...prev,
      count: num("f-count", 400),
      history_period: num("f-history", 100),
      trim_low_count: num("f-trim-low", 0),
      trim_high_count: num("f-trim-high", 0),
      max_percent_default: num("f-max-pct", 120),
      max_percent_series: {
        1: num("f-max-pct-1", 110),
        2: num("f-max-pct-2", 130),
      },
      max_only_longest: flag("f-max-longest", "1"),
      overlay_forming_htf: flag("f-overlay-htf", "1"),
      m5_take: num("f-m5", 80),
      m15_take: num("f-m15", 60),
      m30_take: num("f-m30", 40),
      scan_interval_sec: num("f-scan-iv", 2),
      signal_timing: flag("f-timing", "closed") ? "closed" : "live",
      eval_prev_candle: flag("f-eval-prev", "1"),
      live_candle_wick_signals: flag("f-wick", "1"),
      send_all_bar_alerts: flag("f-send-all", "1"),
      occupancy_blocks_paper: flag("f-occ-paper", "1"),
      occupancy_blocks_alerts: flag("f-occ-alerts", "1"),
      occupancy_scope: flag("f-occ-scope", "bot") ? "bot" : "instrument",
      min_confidence: num("f-min-conf", 0),
      telegram_enabled: flag("f-tg-on", "1"),
      telegram_bot_token: (($("f-tg-token") && $("f-tg-token").value) || "").trim(),
      telegram_chat_id: (($("f-tg-chat") && $("f-tg-chat").value) || "").trim(),
      telegram_auto_subscribe: !flag("f-tg-auto", "0"),
      telegram_subscribers: readTgSubscribers(),
      telegram_send_chart: true,
      telegram_analyst_llm_enabled: !$("f-tg-llm-btn") || $("f-tg-llm-btn").value !== "0",
      telegram_analyst_bot_id: (($("f-tg-analyst-id") && $("f-tg-analyst-id").value) || "").trim(),
      profiles: $("profiles-body") ? readProfilesFromDom() : prev.profiles || defaultProfiles(),
      entry_side_mode: ($("f-entry") && $("f-entry").value) || "continuation",
      lvl_filter: flag("f-lvl", "1"),
      max_enabled: flag("f-max", "1"),
    };
  }

  function fillSettings(b) {
    $("bot-name-link").textContent = b.settings.name;
    document.title = `Настройки · ${b.settings.name}`;
    $("bot-mode").textContent = b.settings.trading_mode;
    // Настройки без кнопок Запуск/Стоп — только читаемый статус и режим.
    const st = String(b.status || "stopped");
    const titles = { running: "Работает", stopped: "Остановлен", error: "Ошибка" };
    $("bot-status").textContent = titles[st] || st;
    $("bot-status").className = "pill " + st;
    const mode = String((b.settings && b.settings.trading_mode) || "dry_run");
    const modeEl = $("bot-mode");
    if (modeEl) {
      modeEl.textContent = ({ dry_run: "Симуляция", demo: "Demo", live: "Live" }[mode] || mode);
      modeEl.dataset.mode = mode;
      modeEl.className = "pill mode-pill mode-" + mode;
    }
    $("f-name").value = b.settings.name;
    $("f-mode").value = b.settings.trading_mode;
    if ($("f-strategy")) $("f-strategy").value = b.settings.strategy || "impulse";
    applyStrategyUi(currentStrategy());
    fillStrongTrend(b.settings.strong_trend_telegram || {});
    fillStrongLevel(b.settings.strong_level || {});
    fillLlmAnalyst(b.settings.llm_analyst || {});
    // Rdn: common всегда в DOM при rdn_*; активная стратегия — после unpark
    fillRdnCommon(b.settings.rdn_common || {});
    {
      const st = currentStrategy();
      if (String(st).indexOf("rdn_") === 0) fillRdnStrategy(st, b.settings[st] || {});
    }
    // Telegram → LLM button (на source-ботах)
    const imp0 = impulseOf(b);
    if ($("f-tg-llm-btn"))
      $("f-tg-llm-btn").value = imp0.telegram_analyst_llm_enabled === false ? "0" : "1";
    if ($("f-tg-analyst-id"))
      $("f-tg-analyst-id").value = imp0.telegram_analyst_bot_id || "";
    // Demo и live ключи отдельно (api-demo vs api.bybit.com)
    const creds = b.settings.credentials || {};
    if ($("f-demo-api-key")) {
      $("f-demo-api-key").value = creds.demo_api_key || "";
      $("f-demo-api-secret").value = creds.demo_api_secret || "";
      $("f-live-api-key").value = creds.live_api_key || creds.api_key || "";
      $("f-live-api-secret").value = creds.live_api_secret || creds.api_secret || "";
    }
    // LVL/MAX/entry — только у Impulse (узлы могут быть сняты из DOM)
    setVal("f-entry", b.settings.entry_side_mode);
    setVal("f-lvl", b.settings.lvl_filter ? "1" : "0");
    setVal("f-max", b.settings.max_enabled ? "1" : "0");
    setVal("f-workers", b.settings.scan_workers);
    $("f-universe-mode").value = b.settings.universe.mode;
    $("f-topn").value = b.settings.universe.top_n;
    $("f-turnover").value = b.settings.universe.min_turnover24h;
    $("f-whitelist").value = (b.settings.universe.whitelist || []).join(", ");
    $("f-blacklist").value = (b.settings.universe.blacklist || []).join(", ");
    $("f-stake").value = b.settings.risk.stake_usdt;
    if ($("f-start-balance")) {
      $("f-start-balance").value =
        b.settings.risk.starting_balance_usdt != null
          ? b.settings.risk.starting_balance_usdt
          : 100;
    }
    $("f-leverage").value = b.settings.risk.leverage;
    $("f-max-open").value = b.settings.risk.max_open_trades;
    $("f-daily-loss").value = b.settings.risk.daily_loss_usdt;
    $("f-sl").value = b.settings.risk.sl_percent;
    $("f-tp").value = b.settings.risk.tp_percent;
    // Политика SL→BE (+ буфер / close|wick / порог / trail)
    const risk = b.settings.risk || {};
    if ($("f-sl-to-be")) {
      const m = risk.sl_to_be_mode || "breakeven";
      $("f-sl-to-be").value = ["off", "entry", "breakeven", "two_step"].includes(m) ? m : "breakeven";
    }
    if ($("f-sl-to-be-trigger")) {
      $("f-sl-to-be-trigger").value = risk.sl_to_be_trigger === "wick" ? "wick" : "close";
    }
    if ($("f-sl-to-be-buffer")) $("f-sl-to-be-buffer").value = risk.sl_to_be_buffer_percent != null ? risk.sl_to_be_buffer_percent : 0.03;
    if ($("f-sl-to-be-act-pct")) $("f-sl-to-be-act-pct").value = risk.sl_to_be_activate_pct != null ? risk.sl_to_be_activate_pct : 30;
    if ($("f-sl-to-be-act-r")) $("f-sl-to-be-act-r").value = risk.sl_to_be_activate_r != null ? risk.sl_to_be_activate_r : 0;
    if ($("f-sl-trail-after")) $("f-sl-trail-after").value = risk.sl_trail_after_be ? "1" : "0";
    if ($("f-sl-trail-pct")) $("f-sl-trail-pct").value = risk.sl_trail_percent != null ? risk.sl_trail_percent : 0.2;
    fillImpulse(impulseOf(b));
    // Синхронизируем textarea JSON со снимком settings (как config_json на platform)
    syncConfigJsonFromSettings(b.settings);
  }

  /** Pretty-print settings в textarea конфигурации. */
  function syncConfigJsonFromSettings(settings) {
    const el = $("f-config-json");
    if (!el) return;
    try {
      el.value = JSON.stringify(settings || {}, null, 2);
    } catch (e) {
      el.value = "{}";
    }
  }

  /**
   * База из JSON + оверлей полей формы.
   * Невалидный JSON → throw (блокирует сохранение).
   */
  function collectSettings() {
    const raw = ($("f-config-json") && $("f-config-json").value.trim()) || "";
    let base = { ...(bot.settings || {}) };
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          throw new Error("JSON должен быть объектом {...}");
        }
        base = parsed;
      } catch (e) {
        throw new Error("Невалидный JSON конфигурации: " + e.message);
      }
    }

    const whitelist = $("f-whitelist")
      .value.split(/[,\s]+/)
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    const blacklist = $("f-blacklist")
      .value.split(/[,\s]+/)
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);

    const strategy = ($("f-strategy") && $("f-strategy").value) || "impulse";
    const isSt = strategy === "strong_trend_telegram";
    const isSl = strategy === "strong_level";
    const isLlm = strategy === "llm_analyst";
    const isRdn = String(strategy).indexOf("rdn_") === 0;
    // Strong Trend / Strong Level / Rdn / LLM: Impulse-поля формы могут быть сняты из DOM
    const skipImpulseUi = isSt || isSl || isRdn || isLlm;
    let impulse;
    if (skipImpulseUi) {
      // LLM / ST / SL: ops+TG; Rdn: сохраняем impulse из JSON как есть
      impulse = isRdn ? ((base && base.impulse) || {}) : collectOpsImpulse();
    } else {
      impulse = {
        ...((base && base.impulse) || {}),
        ...collectImpulse(),
      };
    }
    // Поля формы перекрывают совпадающие ключи из JSON
    const out = {
      ...base,
      name: $("f-name").value,
      trading_mode: $("f-mode").value,
      strategy,
      credentials: {
        ...((base && base.credentials) || {}),
        demo_api_key: ($("f-demo-api-key") && $("f-demo-api-key").value || "").trim(),
        demo_api_secret: ($("f-demo-api-secret") && $("f-demo-api-secret").value || "").trim(),
        live_api_key: ($("f-live-api-key") && $("f-live-api-key").value || "").trim(),
        live_api_secret: ($("f-live-api-secret") && $("f-live-api-secret").value || "").trim(),
        // Legacy fallback: live, чтобы старый код с api_key не ломался
        api_key: ($("f-live-api-key") && $("f-live-api-key").value || "").trim(),
        api_secret: ($("f-live-api-secret") && $("f-live-api-secret").value || "").trim(),
      },
      entry_side_mode: skipImpulseUi ? (base.entry_side_mode || "continuation") : $("f-entry").value,
      lvl_filter: skipImpulseUi ? false : $("f-lvl").value === "1",
      max_enabled: skipImpulseUi ? false : $("f-max").value === "1",
      scan_workers: Number($("f-workers").value) || 4,
      strong_trend_telegram: isSt
        ? collectStrongTrend()
        : (base.strong_trend_telegram || {}),
      // Strong Level хранит свои поля отдельно; у Impulse/ST — прежний strong_level из JSON
      strong_level: isSl ? collectStrongLevel() : (base.strong_level || {}),
      llm_analyst: isLlm ? collectLlmAnalyst() : (base.llm_analyst || {}),
      // Rdn: common + активный блок; остальные rdn_* ключи сохраняем из base
      rdn_common: isRdn ? collectRdnCommon() : (base.rdn_common || {}),
      impulse,
      universe: {
        ...((base && base.universe) || {}),
        mode: $("f-universe-mode").value,
        top_n: Number($("f-topn").value),
        min_turnover24h: Number($("f-turnover").value),
        whitelist,
        blacklist,
      },
      risk: {
        ...((base && base.risk) || {}),
        stake_usdt: Number($("f-stake").value),
        starting_balance_usdt: Number(
          ($("f-start-balance") && $("f-start-balance").value) || 100
        ),
        leverage: Number($("f-leverage").value),
        max_open_trades: Number($("f-max-open").value),
        daily_loss_usdt: Number($("f-daily-loss").value),
        sl_percent: Number($("f-sl").value),
        tp_percent: Number($("f-tp").value),
        sl_to_be_mode: ($("f-sl-to-be") && $("f-sl-to-be").value) || "breakeven",
        sl_to_be_trigger: ($("f-sl-to-be-trigger") && $("f-sl-to-be-trigger").value) || "close",
        sl_to_be_buffer_percent: Number($("f-sl-to-be-buffer") && $("f-sl-to-be-buffer").value) || 0,
        sl_to_be_activate_pct: Number($("f-sl-to-be-act-pct") && $("f-sl-to-be-act-pct").value) || 0,
        sl_to_be_activate_r: Number($("f-sl-to-be-act-r") && $("f-sl-to-be-act-r").value) || 0,
        sl_trail_after_be: $("f-sl-trail-after") && $("f-sl-trail-after").value === "1",
        sl_trail_percent: Number($("f-sl-trail-pct") && $("f-sl-trail-pct").value) || 0,
      },
    };
    // Активная rdn_* стратегия — оверлей полей формы поверх base
    if (isRdn) {
      out[strategy] = collectRdnStrategy(strategy);
    }
    // Убрали max_hold из продукта — не тащим legacy-ключ из JSON textarea.
    if (out.risk && Object.prototype.hasOwnProperty.call(out.risk, "max_hold_bars")) {
      delete out.risk.max_hold_bars;
    }
    return out;
  }

  $("settings-form").onsubmit = async (ev) => {
    ev.preventDefault();
    try {
      const payload = collectSettings();
      bot = await api(`/api/bots/${botId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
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

  // JSON-блок: свёрнут по умолчанию, раскрывается кнопкой
  const btnToggleJson = $("btn-toggle-json");
  const jsonPanel = $("json-panel");
  const jsonSection = $("sec-json");
  if (btnToggleJson && jsonPanel && jsonSection) {
    btnToggleJson.onclick = () => {
      const open = jsonPanel.hasAttribute("hidden");
      if (open) {
        jsonPanel.removeAttribute("hidden");
        jsonSection.classList.remove("is-collapsed");
        btnToggleJson.setAttribute("aria-expanded", "true");
        btnToggleJson.textContent = "Скрыть JSON";
      } else {
        jsonPanel.setAttribute("hidden", "");
        jsonSection.classList.add("is-collapsed");
        btnToggleJson.setAttribute("aria-expanded", "false");
        btnToggleJson.textContent = "Показать JSON";
      }
    };
  }

  // Живое обновление списка recipients при правке полей
  ["f-tg-chat", "f-tg-subs"].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener("input", renderTgRecipients);
  });

  $("btn-tg-discover").onclick = async () => {
    const msg = $("tg-action-msg");
    try {
      msg.textContent = "Discover… напишите боту /start, если список пуст";
      // Сначала сохраняем token/auto из формы в бота, чтобы API видел актуальные значения
      bot = await api(`/api/bots/${botId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collectSettings()),
      });
      const res = await api(`/api/bots/${botId}/telegram/discover`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          wait_sec: 12,
          token: ($("f-tg-token").value || "").trim(),
        }),
      });
      // Подтянуть обновлённых подписчиков с сервера
      bot = await api(`/api/bots/${botId}`);
      fillSettings(bot);
      msg.textContent = res.hint || `chats=${(res.chats || []).length}`;
    } catch (e) {
      msg.textContent = "";
      alert(e.message);
    }
  };

  $("btn-tg-test").onclick = async () => {
    const msg = $("tg-action-msg");
    try {
      msg.textContent = "Отправка теста…";
      const res = await api(`/api/bots/${botId}/telegram/test`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          token: ($("f-tg-token").value || "").trim(),
          chat_id: ($("f-tg-chat").value || "").trim(),
          subscribers: readTgSubscribers(),
        }),
      });
      msg.textContent = res.ok
        ? `Ок: ${res.ok_count}/${res.recipients_count} получателей`
        : `Ошибка: ${res.error || "fail"}`;
    } catch (e) {
      msg.textContent = "";
      alert(e.message);
    }
  };

  if ($("f-strategy")) {
    $("f-strategy").addEventListener("change", () => {
      applyStrategyUi(currentStrategy());
      // После unpark — заполнить Rdn/LLM-поля из текущего bot.settings
      const st = currentStrategy();
      if (!bot || !bot.settings) return;
      if (String(st).indexOf("rdn_") === 0) {
        fillRdnCommon(bot.settings.rdn_common || {});
        fillRdnStrategy(st, bot.settings[st] || {});
      }
      if (st === "llm_analyst") fillLlmAnalyst(bot.settings.llm_analyst || {});
    });
  }

  // Пробный LLM-анализ с формы настроек (нужен IMPULSE_OPENROUTER_API_KEY)
  if ($("btn-llm-analyze")) {
    $("btn-llm-analyze").onclick = async () => {
      const msg = $("llm-analyze-msg");
      const out = $("llm-analyze-out");
      const symbol = (($("f-llm-test-symbol") && $("f-llm-test-symbol").value) || "").trim().toUpperCase();
      if (!symbol) {
        alert("Укажите символ, например BTCUSDT");
        return;
      }
      try {
        msg.textContent = "Сохраняю настройки и вызываю LLM…";
        if (out) out.textContent = "";
        // Сначала сохранить llm_analyst с формы, чтобы analyze видел актуальную модель
        bot = await api(`/api/bots/${botId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(collectSettings()),
        });
        const res = await api(`/api/bots/${botId}/llm/analyze`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            symbol,
            user_question: ($("f-llm-question") && $("f-llm-question").value) || "",
          }),
        });
        msg.textContent = `ok · ${res.side || "?"} · ${res.latency_ms || 0}ms · ${res.billing_label || ""}`;
        if (out) out.textContent = res.analysis_text || JSON.stringify(res, null, 2);
      } catch (e) {
        msg.textContent = "";
        if (out) out.textContent = String(e.message || e);
        alert(e.message);
      }
    };
  }

  // Подтянуть каталог моделей (не критично, если ключа нет)
  api("/api/openrouter/models")
    .then((res) => {
      const list = $("llm-model-list");
      if (!list || !res || !Array.isArray(res.models)) return;
      list.innerHTML = res.models
        .slice(0, 400)
        .map((m) => `<option value="${escapeAttr(m.id)}">${escapeHtml(m.name || m.id)}</option>`)
        .join("");
    })
    .catch(() => {});

  api(`/api/bots/${botId}`)
    .then((b) => {
      bot = b;
      fillSettings(b);
    })
    .catch((err) => alert(err.message));
})();
