/**
 * Общая шапка: «График» | «Боты» | «Аналитика» | «Лента сделок»
 * + шестерёнка справа → /settings (общие настройки платформы).
 */
(function () {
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
