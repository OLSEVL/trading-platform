/** Форма /settings: history_days + ui_font_size_px + quotes_* + ui_show_orderbook. */
(function () {
  const daysEl = document.getElementById("f-history-days");
  const fontEl = document.getElementById("f-ui-font-size");
  const volEl = document.getElementById("f-quotes-vol-cols");
  const bookEl = document.getElementById("f-ui-orderbook");
  const statusEl = document.getElementById("plat-status");
  const metaEl = document.getElementById("plat-meta");
  const form = document.getElementById("plat-form");

  function say(t) {
    if (statusEl) statusEl.textContent = t;
  }

  function show(prefs) {
    daysEl.value = String(prefs.history_days);
    if (fontEl) fontEl.value = String(prefs.ui_font_size_px ?? 16);
    if (volEl) volEl.checked = prefs.quotes_show_volume_columns !== false;
    if (bookEl) bookEl.checked = prefs.ui_show_orderbook !== false;
    const sort = prefs.quotes_sort_column
      ? `${prefs.quotes_sort_column}/${prefs.quotes_sort_direction || "desc"}`
      : "нет";
    metaEl.textContent =
      "Сейчас на диске до " +
      prefs.archive_maxlen +
      " M1-баров на пару (≈ " +
      prefs.history_days +
      " сут.). Шрифт: " +
      (prefs.ui_font_size_px ?? 16) +
      " px. Колонки объёма: " +
      (prefs.quotes_show_volume_columns !== false ? "вкл" : "выкл") +
      ". Стакан: " +
      (prefs.ui_show_orderbook !== false ? "вкл" : "выкл") +
      ". Сортировка котировок: " +
      sort +
      ".";
  }

  function applyClient(prefs) {
    if (typeof window.__impulseApplyUiFontSize === "function" && prefs.ui_font_size_px != null) {
      window.__impulseApplyUiFontSize(prefs.ui_font_size_px);
    }
    if (typeof window.__impulseApplyQuotesShowVolumeColumns === "function") {
      window.__impulseApplyQuotesShowVolumeColumns(prefs.quotes_show_volume_columns !== false);
    }
    if (typeof window.__impulseApplyUiShowOrderbook === "function") {
      window.__impulseApplyUiShowOrderbook(prefs.ui_show_orderbook !== false);
    }
    if (typeof window.__impulseApplyQuotesSort === "function") {
      window.__impulseApplyQuotesSort(prefs.quotes_sort_column, prefs.quotes_sort_direction);
    }
  }

  async function load() {
    const r = await fetch("/api/platform/settings");
    if (!r.ok) throw new Error("load " + r.status);
    const prefs = await r.json();
    show(prefs);
    applyClient(prefs);
  }

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    say("Сохраняю…");
    try {
      const body = {
        history_days: Number(daysEl.value),
        ui_font_size_px: Number(fontEl ? fontEl.value : 16),
        quotes_show_volume_columns: !!(volEl && volEl.checked),
        ui_show_orderbook: !!(bookEl && bookEl.checked),
      };
      const r = await fetch("/api/platform/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!r.ok) throw new Error("save " + r.status);
      const prefs = await r.json();
      show(prefs);
      applyClient(prefs);
      say("Сохранено");
    } catch (e) {
      say("Ошибка: " + e.message);
    }
  });

  if (fontEl) {
    fontEl.addEventListener("input", () => {
      if (typeof window.__impulseApplyUiFontSize === "function") {
        window.__impulseApplyUiFontSize(fontEl.value);
      }
    });
  }
  if (volEl) {
    volEl.addEventListener("change", () => {
      if (typeof window.__impulseApplyQuotesShowVolumeColumns === "function") {
        window.__impulseApplyQuotesShowVolumeColumns(volEl.checked);
      }
    });
  }
  if (bookEl) {
    bookEl.addEventListener("change", () => {
      if (typeof window.__impulseApplyUiShowOrderbook === "function") {
        window.__impulseApplyUiShowOrderbook(bookEl.checked);
      }
    });
  }

  load().catch((e) => say("Ошибка загрузки: " + e.message));
})();
