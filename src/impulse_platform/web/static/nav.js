/**
 * Общая шапка: «График» | «Боты».
 * Подсветка «Боты» также на /bots/{id} и /bots/{id}/settings.
 */
(function () {
  const path = location.pathname.replace(/\/$/, "") || "/";
  const items = [
    { href: "/", label: "График", match: (p) => p === "/" },
    // Любой путь под /bots/* — раздел ботов (список, карточка, настройки).
    { href: "/bots", label: "Боты", match: (p) => p === "/bots" || p.startsWith("/bots/") },
  ];
  const el = document.getElementById("main-nav");
  if (!el) return;
  el.innerHTML = items
    .map((it) => {
      const active = it.match(path) ? "active" : "";
      return `<a class="nav-link ${active}" href="${it.href}">${it.label}</a>`;
    })
    .join("");
})();
