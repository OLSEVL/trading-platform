/** Форма /settings: GET/PUT /api/platform/settings. */
(function () {
  const daysEl = document.getElementById("f-history-days");
  const statusEl = document.getElementById("plat-status");
  const metaEl = document.getElementById("plat-meta");
  const form = document.getElementById("plat-form");

  function say(t) {
    if (statusEl) statusEl.textContent = t;
  }

  function show(prefs) {
    daysEl.value = String(prefs.history_days);
    metaEl.textContent =
      "Сейчас на диске до " +
      prefs.archive_maxlen +
      " M1-баров на пару (≈ " +
      prefs.history_days +
      " сут.).";
  }

  async function load() {
    const r = await fetch("/api/platform/settings");
    if (!r.ok) throw new Error("load " + r.status);
    show(await r.json());
  }

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    say("Сохраняю…");
    try {
      const r = await fetch("/api/platform/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ history_days: Number(daysEl.value) }),
      });
      if (!r.ok) throw new Error("save " + r.status);
      show(await r.json());
      say("Сохранено");
    } catch (e) {
      say("Ошибка: " + e.message);
    }
  });

  load().catch((e) => say("Ошибка загрузки: " + e.message));
})();
