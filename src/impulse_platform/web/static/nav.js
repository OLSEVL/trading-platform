/**
 * Общая шапка: «График» | «Боты» | «Аналитика» | «Лента сделок»
 * + шестерёнка справа → /settings (общие настройки платформы).
 * + ui_font_size_px / quotes_* из platform_settings.
 */
(function () {
  // --- Базовый размер шрифта UI (глобальная настройка) ---
  const FONT_KEY = "impulse_ui_font_size_px";
  const FONT_MIN = 12;
  const FONT_MAX = 22;
  const FONT_DEF = 16;
  const QUOTES_VOL_KEY = "impulse_quotes_show_volume_columns";
  const QUOTES_SORT_COL_KEY = "impulse_quotes_sort_column";
  const QUOTES_SORT_DIR_KEY = "impulse_quotes_sort_direction";
  const ORDERBOOK_KEY = "impulse_ui_show_orderbook";

  function clampFontPx(n) {
    const v = Number(n);
    if (!Number.isFinite(v)) return FONT_DEF;
    return Math.max(FONT_MIN, Math.min(FONT_MAX, Math.round(v)));
  }

  /** Пишет --ui-font-size и font-size на html/body; кэш в localStorage против FOUC. */
  function applyUiFontSize(px) {
    const n = clampFontPx(px);
    const css = n + "px";
    const root = document.documentElement;
    root.style.setProperty("--ui-font-size", css);
    root.style.fontSize = css;
    if (document.body) document.body.style.fontSize = css;
    try {
      localStorage.setItem(FONT_KEY, String(n));
    } catch (_) {
      /* private mode */
    }
    return n;
  }

  /** Скрыть/показать колонки Спрос·Объём·Предл. в сайдбаре котировок. */
  function applyQuotesShowVolumeColumns(show) {
    const on = show !== false && show !== 0 && show !== "0" && show !== "false";
    if (document.body) document.body.classList.toggle("quotes-hide-vol", !on);
    try {
      localStorage.setItem(QUOTES_VOL_KEY, on ? "1" : "0");
    } catch (_) {
      /* ignore */
    }
    return on;
  }

  /** Стакан справа на графиках: CSS + hidden/display + DOM-оверлей на свечах. */
  function applyUiShowOrderbook(show) {
    const on = show !== false && show !== 0 && show !== "0" && show !== "false";
    if (document.body) document.body.classList.toggle("ui-hide-orderbook", !on);
    document.documentElement.classList.toggle("ui-hide-orderbook-pending", !on);
    const book = document.getElementById("dash-book");
    if (book) {
      book.hidden = !on;
      // inline !important бьёт .dash-book { display:flex } даже без нового CSS
      if (on) {
        book.style.removeProperty("display");
      } else {
        book.style.setProperty("display", "none", "important");
      }
    }
    // Volume Data у прайс-оси — тоже «стакан» на графике
    if (window.ImpulseBookChartVolume && typeof window.ImpulseBookChartVolume.setGlobalGate === "function") {
      window.ImpulseBookChartVolume.setGlobalGate(on);
    }
    try {
      localStorage.setItem(ORDERBOOK_KEY, on ? "1" : "0");
    } catch (_) {
      /* ignore */
    }
    try {
      window.dispatchEvent(new CustomEvent("impulse-orderbook-prefs", { detail: { show: on } }));
    } catch (_) {
      /* ignore */
    }
    return on;
  }

  function isOrderbookEnabled() {
    if (document.body && document.body.classList.contains("ui-hide-orderbook")) return false;
    try {
      const ls = localStorage.getItem(ORDERBOOK_KEY);
      if (ls === "0") return false;
    } catch (_) {
      /* ignore */
    }
    return true;
  }

  /** Текущая сортировка котировок (для dashboard/bot.js). */
  function getQuotesSort() {
    let col = "";
    let dir = "desc";
    try {
      col = localStorage.getItem(QUOTES_SORT_COL_KEY) || "";
      dir = localStorage.getItem(QUOTES_SORT_DIR_KEY) || "desc";
    } catch (_) {
      /* ignore */
    }
    if (col !== "bid" && col !== "ask") col = "";
    if (dir !== "asc" && dir !== "desc") dir = "desc";
    return { column: col, direction: dir };
  }

  function applyQuotesSort(column, direction) {
    let col = String(column || "");
    let dir = String(direction || "desc");
    if (col !== "bid" && col !== "ask") col = "";
    if (dir !== "asc" && dir !== "desc") dir = "desc";
    try {
      localStorage.setItem(QUOTES_SORT_COL_KEY, col);
      localStorage.setItem(QUOTES_SORT_DIR_KEY, dir);
    } catch (_) {
      /* ignore */
    }
    // Подсветка заголовков на всех quotes-panel
    document.querySelectorAll(".quotes-cols .qh-bid, .quotes-cols .qh-ask").forEach((el) => {
      const isBid = el.classList.contains("qh-bid");
      const match = (isBid && col === "bid") || (!isBid && col === "ask");
      el.classList.toggle("qh-sort-active", match);
      if (match) el.setAttribute("data-sort-dir", dir === "asc" ? "↑" : "↓");
      else el.removeAttribute("data-sort-dir");
    });
    return { column: col, direction: dir };
  }

  /** PUT частичных quotes-prefs (merge на сервере). */
  function persistQuotesPrefs(partial) {
    return fetch("/api/platform/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(partial || {}),
    }).then((r) => (r.ok ? r.json() : null));
  }

  // Мгновенно из кэша (до ответа API), чтобы не мигал дефолт 16px.
  try {
    const cached = localStorage.getItem(FONT_KEY);
    if (cached != null && cached !== "") applyUiFontSize(cached);
    const vol = localStorage.getItem(QUOTES_VOL_KEY);
    if (vol != null) applyQuotesShowVolumeColumns(vol !== "0");
    const book = localStorage.getItem(ORDERBOOK_KEY);
    if (book != null) applyUiShowOrderbook(book !== "0");
    applyQuotesSort(
      localStorage.getItem(QUOTES_SORT_COL_KEY) || "",
      localStorage.getItem(QUOTES_SORT_DIR_KEY) || "desc"
    );
  } catch (_) {
    /* ignore */
  }

  // Актуальные prefs с сервера (источник истины).
  fetch("/api/platform/settings")
    .then((r) => (r.ok ? r.json() : null))
    .then((prefs) => {
      if (!prefs) return;
      if (prefs.ui_font_size_px != null) applyUiFontSize(prefs.ui_font_size_px);
      if (prefs.quotes_show_volume_columns != null) {
        applyQuotesShowVolumeColumns(prefs.quotes_show_volume_columns);
      }
      if (prefs.ui_show_orderbook != null) {
        applyUiShowOrderbook(prefs.ui_show_orderbook);
      }
      applyQuotesSort(prefs.quotes_sort_column, prefs.quotes_sort_direction);
      // Страницы котировок могут подписаться на смену prefs.
      try {
        window.dispatchEvent(new CustomEvent("impulse-quotes-prefs", { detail: prefs }));
      } catch (_) {
        /* ignore */
      }
    })
    .catch(() => {
      /* офлайн / старт без API */
    });

  // Для /settings и страниц котировок.
  window.__impulseApplyUiFontSize = applyUiFontSize;
  window.__impulseApplyQuotesShowVolumeColumns = applyQuotesShowVolumeColumns;
  window.__impulseApplyUiShowOrderbook = applyUiShowOrderbook;
  window.__impulseIsOrderbookEnabled = isOrderbookEnabled;
  window.__impulseApplyQuotesSort = applyQuotesSort;
  window.__impulseGetQuotesSort = getQuotesSort;
  window.__impulsePersistQuotesPrefs = persistQuotesPrefs;

  // --- Навигация ---
  const path = location.pathname.replace(/\/$/, "") || "/";
  const isAnalytics =
    path === "/bots/analytics" || /\/bots\/[^/]+\/analytics(\/|$)/.test(path);
  // Лента (2ч) и история (вся БД) — одна зона навигации «сделки».
  const isTradesNav =
    path === "/bots/live-trades" || path === "/bots/trades";
  const items = [
    { href: "/", label: "График", match: (p) => p === "/" },
    {
      href: "/bots",
      label: "Боты",
      match: (p) =>
        (p === "/bots" || p.startsWith("/bots/")) && !isAnalytics && !isTradesNav,
    },
    {
      href: "/bots/analytics",
      label: "Аналитика",
      match: () => isAnalytics,
    },
    {
      href: "/bots/live-trades",
      label: "Лента сделок",
      match: () => isTradesNav,
    },
  ];
  const el = document.getElementById("main-nav");
  if (el) {
    el.innerHTML = items
      .map((it) => {
        const active = it.match(path) ? "active" : "";
        return `<a class="nav-link ${active}" href="${it.href}">${it.label}</a>`;
      })
      .join("");
  }

  const top = document.querySelector("header.top");
  if (!top || document.getElementById("platform-settings-link")) return;
  const gear = document.createElement("a");
  gear.id = "platform-settings-link";
  gear.className = "nav-gear" + (path === "/settings" ? " active" : "");
  gear.href = "/settings";
  gear.title = "Общие настройки";
  gear.setAttribute("aria-label", "Общие настройки");
  gear.innerHTML =
    '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">' +
    '<path fill="currentColor" d="M19.14 12.94c.04-.31.06-.63.06-.94s-.02-.63-.06-.94l2.03-1.58a.5.5 0 0 0 .12-.64l-1.92-3.32a.5.5 0 0 0-.6-.22l-2.39.96a7.1 7.1 0 0 0-1.63-.94l-.36-2.54A.5.5 0 0 0 13.9 2h-3.8a.5.5 0 0 0-.5.42l-.36 2.54c-.6.24-1.15.55-1.63.94l-2.39-.96a.5.5 0 0 0-.6.22L2.8 8.84a.5.5 0 0 0 .12.64l2.03 1.58c-.04.31-.06.63-.06.94s.02.63.06.94L2.92 14.52a.5.5 0 0 0-.12.64l1.92 3.32c.13.22.4.31.64.22l2.39-.96c.48.39 1.03.7 1.63.94l.36 2.54c.05.24.26.42.5.42h3.8c.24 0 .45-.18.5-.42l.36-2.54c.6-.24 1.15-.55 1.63-.94l2.39.96c.24.09.51 0 .64-.22l1.92-3.32a.5.5 0 0 0-.12-.64l-2.03-1.58zM12 15.5A3.5 3.5 0 1 1 12 8.5a3.5 3.5 0 0 1 0 7z"/>' +
    "</svg>";
  top.appendChild(gear);
})();
