/**
 * Страница карточек открытых сделок (/bots/{id}/cards).
 * Порт UX platform cards: poll, звук новых, сетка, модалка, закрытие сделки.
 * Адаптация: long/short + SL/TP (без max_hold timer) вместо binary expiry/payout.
 */
(function () {
  "use strict";

  const path = location.pathname.replace(/\/$/, "");
  const m = path.match(/^\/bots\/([^/]+)\/cards$/);
  const botId = m ? m[1] : null;
  if (!botId) {
    document.body.innerHTML = "<p class='muted'>Неверный URL карточек</p>";
    return;
  }

  const $ = (id) => document.getElementById(id);
  const grid = $("cards-grid");
  const meta = $("cards-meta");
  const soundToggle = $("cards-sound-toggle");
  const modal = $("card-modal");
  const DATA_URL = `/api/bots/${botId}/cards`;
  const SOUND_KEY = `bot_cards_sound_${botId}`;
  // Тот же ключ, что chart-trade-overlay / шестерёнка на графике.
  const SHOW_BE_KEY = "impulse_show_be";
  const POLL_MS = 2000;
  // Мини-графики (PNG data-URI) тяжёлые: на каждом poll меняют img.src → layout/scroll прыгает.
  // Вариант A: thumbs раз в минуту (сервер тоже кэширует по minute-bucket); между — ?thumbs=0.
  const THUMB_REFRESH_MS = 60000;

  let knownIds = new Set();
  let cardsById = new Map();
  let firstLoad = true;
  let pollTimer = null;
  let tickTimer = null;
  let currentModalCard = null;
  let serverSkewMs = 0; // Date.now() - server_ts*1000 приближение
  let pollInFlight = false; // не копить параллельные /cards (API ~3–4с при thumbs)
  let lastThumbFetchAt = 0;

  /**
   * Короткий id сделки для лейбла «Вход (… )».
   * Полные id вида a8722958-425 оставляем как есть; длинные UUID — первые 8 символов.
   */
  function shortTradeId(id) {
    const s = String(id || "").trim();
    if (!s) return "";
    return s.length > 14 ? s.slice(0, 8) : s;
  }

  /** Подпись уровня входа с id: «Вход (a8722958-425)». */
  function entryLabelWithId(card) {
    const sid = shortTradeId(card && card.id);
    return sid ? `Вход (${sid})` : "Вход";
  }

  /** История сделок с подсветкой этой карточки. */
  function tradeHistoryUrl(card) {
    const tid = String((card && card.id) || "").trim();
    if (!tid) return "#";
    const q = new URLSearchParams();
    q.set("bot_id", botId);
    q.set("trade_id", tid);
    return `/bots/trades?${q}`;
  }

  /** Читаем pref показа BE (шестерёнка на графике бота/главной). */
  function loadShowBe() {
    try {
      const v = localStorage.getItem(SHOW_BE_KEY);
      if (v === "0" || v === "false" || v === "off") return false;
    } catch (_) {
      /* ignore */
    }
    return true;
  }

  let showBe = loadShowBe();

  function applyBeVisibility() {
    document.body.classList.toggle("cards-hide-be", !showBe);
  }
  applyBeVisibility();
  window.addEventListener("impulse-show-be", (ev) => {
    showBe = !!(ev.detail && ev.detail.showBe);
    applyBeVisibility();
  });
  window.addEventListener("storage", (ev) => {
    if (ev.key !== SHOW_BE_KEY) return;
    showBe = loadShowBe();
    applyBeVisibility();
  });

  $("link-bot").href = `/bots/${botId}`;
  $("link-settings").href = `/bots/${botId}/settings`;

  soundToggle.checked = localStorage.getItem(SOUND_KEY) !== "0";
  soundToggle.addEventListener("change", () => {
    localStorage.setItem(SOUND_KEY, soundToggle.checked ? "1" : "0");
  });

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function attrUrl(url) {
    return String(url ?? "").replace(/"/g, "&quot;");
  }

  function serverUnixNow() {
    return Math.floor((Date.now() - serverSkewMs) / 1000);
  }

  function formatActiveSec(sec) {
    sec = Math.max(0, Math.floor(sec));
    if (sec < 60) return sec + "с назад";
    const m = Math.floor(sec / 60);
    if (m < 60) return m + "м назад";
    return Math.floor(m / 60) + "ч назад";
  }

  function formatCountdown(sec) {
    sec = Math.max(0, Math.floor(sec));
    const mm = Math.floor(sec / 60);
    const ss = sec % 60;
    return String(mm).padStart(2, "0") + ":" + String(ss).padStart(2, "0");
  }

  function playNewCardSound() {
    if (!soundToggle.checked) return;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = 880;
      gain.gain.value = 0.08;
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.25);
      osc.stop(ctx.currentTime + 0.25);
    } catch (_) {
      /* ignore */
    }
  }

  function sideBadge(card) {
    const up = !!card.is_up;
    const cls = up ? "trade-card-side up" : "trade-card-side down";
    const arrow = up ? "↑" : "↓";
    return `<span class="${cls}">${arrow} ${escapeHtml(card.side_ru)} · ${escapeHtml(
      card.mode || ""
    )}</span>`;
  }

  function cardThumbSrc(card) {
    return card.chart_thumb_data_uri || "";
  }

  function renderCard(card) {
    // Без полоски-таймера: сделка живёт до SL/TP, карточка исчезает после закрытия (poll).
    const nowSec = serverUnixNow();
    const created = Number(card.created_ts || card.entry_ts) || 0;
    const activeSec = created ? Math.max(0, nowSec - created) : Number(card.active_sec) || 0;
    const thumb = cardThumbSrc(card);

    return `
      <article class="trade-card" data-card-id="${escapeHtml(card.id)}"
        data-created-ts="${created}">
        <div class="trade-card-top">
          <div class="trade-card-pair-row">
            <a class="trade-card-pair" href="${escapeHtml(card.show_url || "#")}" data-stop-card="1">${escapeHtml(
              card.symbol || card.instrument
            )}</a>
            <span class="muted">ТФ ${escapeHtml(card.timeframe || "")}</span>
            <span class="trade-card-price mono">${escapeHtml(
              card.current_price || card.entry_price || "—"
            )}</span>
          </div>
          ${sideBadge(card)}
        </div>
        <div class="trade-card-meta">
          <span class="trade-card-active">● активна ${escapeHtml(formatActiveSec(activeSec))}</span>
          <span>PnL <span class="trade-card-pnl ${
            (card.pnl_pct || 0) >= 0 ? "up" : "down"
          }">${escapeHtml(card.pnl_pct_label || "—")}</span></span>
        </div>
        <!-- Уровни: вход (id) / BE / SL / TP (BE = Bybit-style fee×2, цвет #c084fc). -->
        <div class="trade-card-levels mono" aria-label="Уровни сделки">
          <span class="lvl-entry"><a class="card-entry-label" data-stop-card="1" title="Открыть в истории сделок" href="${escapeHtml(
            tradeHistoryUrl(card)
          )}">${escapeHtml(entryLabelWithId(card))}</a> <b class="card-entry">${escapeHtml(
            card.entry_price || "—"
          )}</b>${
            card.entry_time_label
              ? ` <time class="card-entry-time">${escapeHtml(card.entry_time_label)}</time>`
              : ""
          }</span>
          <span class="lvl-be">BE <b class="card-be">${escapeHtml(card.be || "—")}</b></span>
          <span class="lvl-sl">SL <b class="card-sl">${escapeHtml(card.sl || "—")}</b>${
            card.sl_protect_label
              ? ` <em class="card-sl-protect">${escapeHtml(card.sl_protect_label)}</em>`
              : ""
          }</span>
          <span class="lvl-tp">TP <b class="card-tp">${escapeHtml(card.tp || "—")}</b></span>
        </div>
        ${
          thumb
            ? `<div class="trade-card-chart"><img class="card-chart-thumb" src="${attrUrl(
                thumb
              )}" alt="chart" loading="lazy" /></div>`
            : `<div class="trade-card-chart missing">График…</div>`
        }
        <div class="trade-card-strategy">
          <div class="card-strategy-title">${escapeHtml(card.strategy_title || "")}</div>
          <p class="card-strategy-narrative">${escapeHtml(card.strategy_teaser || card.strategy_narrative || "")}</p>
        </div>
        <div class="trade-card-actions">
          <button type="button" class="btn secondary btn-sm" data-stop-card="1" data-close-trade="${escapeHtml(
            card.id
          )}">Закрыть</button>
        </div>
      </article>`;
  }

  function updateCardElement(el, card) {
    el.dataset.createdTs = String(card.created_ts || card.entry_ts || "");

    const priceEl = el.querySelector(".trade-card-price");
    if (priceEl) priceEl.textContent = card.current_price || card.entry_price || "—";

    const pnlEl = el.querySelector(".trade-card-pnl");
    if (pnlEl) {
      pnlEl.textContent = card.pnl_pct_label || "—";
      pnlEl.classList.toggle("up", (card.pnl_pct || 0) >= 0);
      pnlEl.classList.toggle("down", (card.pnl_pct || 0) < 0);
    }

    // Уровни SL/TP + часы входа (где на мини-графике стартует заливка)
    const entryLabelEl = el.querySelector(".card-entry-label");
    if (entryLabelEl) {
      entryLabelEl.textContent = entryLabelWithId(card);
      if (entryLabelEl.tagName === "A") {
        entryLabelEl.setAttribute("href", tradeHistoryUrl(card));
        entryLabelEl.setAttribute("title", "Открыть в истории сделок");
      }
    }
    const entryEl = el.querySelector(".card-entry");
    if (entryEl) entryEl.textContent = card.entry_price || "—";
    let timeEl = el.querySelector(".card-entry-time");
    if (card.entry_time_label) {
      if (!timeEl) {
        const wrap = el.querySelector(".lvl-entry");
        if (wrap) {
          timeEl = document.createElement("time");
          timeEl.className = "card-entry-time";
          wrap.appendChild(document.createTextNode(" "));
          wrap.appendChild(timeEl);
        }
      }
      if (timeEl) timeEl.textContent = card.entry_time_label;
    } else if (timeEl) {
      timeEl.remove();
    }
    const beEl = el.querySelector(".card-be");
    if (beEl) beEl.textContent = card.be || "—";
    const slEl = el.querySelector(".card-sl");
    if (slEl) slEl.textContent = card.sl || "—";
    const lvlSl = el.querySelector(".lvl-sl");
    if (lvlSl) {
      let tag = lvlSl.querySelector(".card-sl-protect");
      if (card.sl_protect_label) {
        if (!tag) {
          tag = document.createElement("em");
          tag.className = "card-sl-protect";
          lvlSl.appendChild(document.createTextNode(" "));
          lvlSl.appendChild(tag);
        }
        tag.textContent = card.sl_protect_label;
      } else if (tag) {
        tag.remove();
      }
    }
    const tpEl = el.querySelector(".card-tp");
    if (tpEl) tpEl.textContent = card.tp || "—";

    const titleEl = el.querySelector(".card-strategy-title");
    if (titleEl) titleEl.textContent = card.strategy_title || "";
    const narEl = el.querySelector(".card-strategy-narrative");
    if (narEl) narEl.textContent = card.strategy_teaser || card.strategy_narrative || "";

    // thumbs=0 → пустой URI: не трогаем уже показанный график (иначе мигание + скачок скролла).
    const thumbSrc = cardThumbSrc(card);
    let thumbEl = el.querySelector(".card-chart-thumb");
    if (thumbSrc) {
      if (!thumbEl) {
        const box = el.querySelector(".trade-card-chart");
        if (box) {
          box.classList.remove("missing");
          box.innerHTML = "";
          thumbEl = document.createElement("img");
          thumbEl.className = "card-chart-thumb";
          thumbEl.loading = "lazy";
          thumbEl.alt = "chart";
          box.appendChild(thumbEl);
        }
      }
      if (thumbEl && thumbEl.getAttribute("src") !== thumbSrc) {
        thumbEl.src = thumbSrc;
      }
    }

    cardsById.set(card.id, card);
  }

  /** Якорь: первая карточка в зоне видимости + её offsetTop в viewport — устойчивее голого scrollY. */
  function captureScrollAnchor() {
    const y = window.scrollY || window.pageYOffset || 0;
    const nodes = grid.querySelectorAll("article.trade-card");
    for (let i = 0; i < nodes.length; i++) {
      const el = nodes[i];
      const r = el.getBoundingClientRect();
      // Чуть ниже хедера: карточка, которая реально «в кадре».
      if (r.bottom > 72 && r.top < window.innerHeight) {
        return { id: el.getAttribute("data-card-id") || "", top: r.top, y };
      }
    }
    return { id: "", top: 0, y };
  }

  function restoreScrollAnchor(anchor) {
    if (!anchor) return;
    if (anchor.id) {
      const el = grid.querySelector(
        `article.trade-card[data-card-id="${CSS.escape(anchor.id)}"]`
      );
      if (el) {
        const r = el.getBoundingClientRect();
        const dy = r.top - anchor.top;
        if (Math.abs(dy) > 1) window.scrollBy(0, dy);
        return;
      }
    }
    window.scrollTo(0, anchor.y);
  }

  /** Только «активна N» — без таймера/полоски hold. */
  function tickLive() {
    const nowSec = serverUnixNow();
    grid.querySelectorAll("article.trade-card").forEach((el) => {
      const created = Number(el.dataset.createdTs) || 0;
      const activeSec = created > 0 ? Math.max(0, nowSec - created) : 0;
      const activeEl = el.querySelector(".trade-card-active");
      if (activeEl) activeEl.textContent = "● активна " + formatActiveSec(activeSec);
    });
  }

  function syncGrid(cards) {
    // Отключаем scroll anchoring браузера на время DOM-патча — иначе двойная
    // компенсация (Chrome + наш restore) уносит страницу вниз.
    const anchor = captureScrollAnchor();
    grid.style.overflowAnchor = "none";

    if (!cards.length) {
      grid.innerHTML = '<div class="cards-empty">Нет открытых сделок.</div>';
      grid.style.overflowAnchor = "";
      window.scrollTo(0, 0);
      return;
    }

    cards.forEach((c) => cardsById.set(c.id, c));

    // Первый рендер: API уже отдаёт entry_ts DESC — новые сверху.
    if (!grid.querySelector("article.trade-card")) {
      grid.innerHTML = cards.map(renderCard).join("");
      bindCardClicks();
      tickLive();
      grid.style.overflowAnchor = "";
      restoreScrollAnchor(anchor);
      return;
    }

    const nextIds = new Set(cards.map((c) => c.id));
    let removed = 0;
    grid.querySelectorAll("article.trade-card").forEach((el) => {
      const id = el.getAttribute("data-card-id");
      if (!nextIds.has(id)) {
        el.remove();
        removed += 1;
      }
    });

    // Собираем узлы в порядке API (DESC): новые первые; appendChild двигает существующие.
    const ordered = document.createDocumentFragment();
    let added = 0;
    cards.forEach((card) => {
      let el = grid.querySelector(`article.trade-card[data-card-id="${CSS.escape(card.id)}"]`);
      if (el) {
        updateCardElement(el, card);
        ordered.appendChild(el);
      } else {
        const wrap = document.createElement("div");
        wrap.innerHTML = renderCard(card);
        const article = wrap.firstElementChild;
        if (article) {
          ordered.appendChild(article);
          added += 1;
        }
      }
    });
    grid.appendChild(ordered);
    bindCardClicks();
    tickLive();

    grid.style.overflowAnchor = "";
    // Восстанавливаем скролл при структурном изменении (новая/закрытая сделка).
    if (added > 0 || removed > 0) {
      restoreScrollAnchor(anchor);
      requestAnimationFrame(() => restoreScrollAnchor(anchor));
    } else {
      restoreScrollAnchor(anchor);
    }
  }

  function bindCardClicks() {
    grid.querySelectorAll("article.trade-card").forEach((el) => {
      if (el.dataset.clickBound === "1") return;
      el.dataset.clickBound = "1";
      el.addEventListener("click", (e) => {
        if (e.target.closest("[data-stop-card]")) return;
        const id = el.getAttribute("data-card-id");
        const card = cardsById.get(id);
        if (card) openModal(card);
      });
    });
  }

  // Делегирование: закрытие с карточки без открытия модалки
  grid.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-close-trade]");
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    const id = btn.getAttribute("data-close-trade");
    closeTrade(id);
  });

  function openModal(card) {
    currentModalCard = card;
    const nowSec = serverUnixNow();
    const created = Number(card.created_ts || card.entry_ts) || 0;
    const activeSec = created ? Math.max(0, nowSec - created) : Number(card.active_sec) || 0;

    $("card-modal-title").textContent = `${card.symbol || card.instrument} · ${card.side_ru} · ${
      card.mode || ""
    }`;
    const pair = $("card-modal-pair");
    pair.textContent = card.symbol || card.instrument;
    pair.href = card.show_url || `#`;

    const sideEl = $("card-modal-side");
    sideEl.textContent = card.side_ru;
    sideEl.className = card.is_up ? "up" : "down";

    $("card-modal-mode").textContent = card.mode || "—";
    $("card-modal-tf").textContent = card.timeframe || "—";
    // dt: «Вход (trade.id)» — клик ведёт в историю этой сделки.
    const entryDt = $("card-modal-entry-dt");
    if (entryDt) {
      entryDt.textContent = "";
      const a = document.createElement("a");
      a.href = tradeHistoryUrl(card);
      a.textContent = entryLabelWithId(card);
      a.title = "Открыть в истории сделок";
      a.className = "card-entry-label";
      entryDt.appendChild(a);
    }
    $("card-modal-entry").textContent = card.entry_time_label
      ? `${card.entry_price || "—"} · ${card.entry_time_label}`
      : card.entry_price || "—";
    $("card-modal-current").textContent = card.current_price || "—";
    $("card-modal-pnl").textContent = card.pnl_pct_label || "—";
    $("card-modal-pnl").className = (card.pnl_pct || 0) >= 0 ? "up" : "down";
    $("card-modal-sltp").textContent = `BE ${card.be || "—"} · SL ${card.sl || "—"} · TP ${
      card.tp || "—"
    }`;
    $("card-modal-active").textContent = formatActiveSec(activeSec);
    // hold/timer убран: закрытие только по SL/TP или вручную
    $("card-modal-status").textContent = card.status_label || "Активна";
    $("card-modal-strategy-title").textContent = card.strategy_title || "";
    $("card-modal-strategy-text").textContent = card.strategy_narrative || "";
    $("card-modal-technical").textContent = card.technical_details || "";
    $("card-modal-goto").href = card.show_url || `/bots/${botId}`;

    const img = $("card-modal-chart-img");
    if (img) {
      const preview = card.chart_thumb_data_uri || "";
      const full = card.chart_url || "";
      if (preview) img.src = preview;
      if (full) {
        const loader = new Image();
        loader.onload = () => {
          img.src = full + (full.includes("?") ? "&" : "?") + "t=" + Date.now();
        };
        loader.onerror = () => {
          /* оставить preview */
        };
        loader.src = full + (full.includes("?") ? "&" : "?") + "t=" + Date.now();
      } else if (!preview) {
        img.removeAttribute("src");
        img.alt = "График недоступен";
      }
    }
    // Стакан с аннотациями триггера (отдельный PNG)
    const bookImg = $("card-modal-book-img");
    const bookCap = $("card-modal-book-cap");
    const bookUrl = card.orderbook_url || "";
    if (bookImg) {
      if (bookUrl) {
        bookImg.hidden = false;
        if (bookCap) bookCap.hidden = false;
        bookImg.alt = "Стакан и триггер";
        bookImg.onerror = () => {
          bookImg.hidden = true;
          if (bookCap) bookCap.hidden = true;
        };
        bookImg.src = bookUrl + (bookUrl.includes("?") ? "&" : "?") + "t=" + Date.now();
      } else {
        bookImg.hidden = true;
        bookImg.removeAttribute("src");
        if (bookCap) bookCap.hidden = true;
      }
    }

    modal.hidden = false;
    modal.setAttribute("aria-hidden", "false");
  }

  function closeModal() {
    modal.hidden = true;
    modal.setAttribute("aria-hidden", "true");
    currentModalCard = null;
  }

  async function closeTrade(tradeId) {
    if (!tradeId) return;
    if (!confirm("Закрыть позицию по рынку?")) return;
    try {
      const res = await fetch(`/api/bots/${botId}/trades/${tradeId}/close`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      if (!res.ok) throw new Error(await res.text());
      if (currentModalCard && currentModalCard.id === tradeId) closeModal();
      await pollOnce();
    } catch (e) {
      alert(e.message || e);
    }
  }

  async function pollOnce() {
    // Пропуск тика, пока предыдущий fetch ещё висит — иначе очередь /cards душит UI.
    if (pollInFlight) return;
    pollInFlight = true;
    try {
      const now = Date.now();
      const wantThumbs = firstLoad || now - lastThumbFetchAt >= THUMB_REFRESH_MS;
      const url = wantThumbs ? DATA_URL : `${DATA_URL}?thumbs=0`;
      const res = await fetch(url);
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      if (wantThumbs) lastThumbFetchAt = Date.now();
      if (data.server_ts) {
        serverSkewMs = Date.now() - Number(data.server_ts) * 1000;
      }
      const botName = data.bot_name || botId;
      if ($("bot-name").textContent !== botName) $("bot-name").textContent = botName;
      const title = `Карточки — ${botName}`;
      if ($("cards-title").textContent !== title) $("cards-title").textContent = title;
      const docTitle = `${title} · Trading`;
      if (document.title !== docTitle) document.title = docTitle;

      // Режим бота — отдельным лёгким запросом только на первом load
      if (firstLoad) {
        try {
          const b = await (await fetch(`/api/bots/${botId}`)).json();
          $("bot-mode").textContent = (b.settings && b.settings.trading_mode) || "—";
        } catch (_) {
          /* ignore */
        }
      }

      const cards = data.cards || [];
      const ids = new Set(cards.map((c) => c.id));
      if (!firstLoad) {
        cards.forEach((c) => {
          if (!knownIds.has(c.id)) playNewCardSound();
        });
      }
      knownIds = ids;
      firstLoad = false;

      syncGrid(cards);
      const t = new Date();
      // Текст meta без aria-атомарной перезаписи всего блока: только хвост времени/счётчика.
      meta.textContent = `Обновление: ${t.toLocaleTimeString("ru-RU")} · ${data.count || 0} откр.`;
    } catch (e) {
      meta.textContent = `Ошибка: ${e.message || e}`;
      if (firstLoad) {
        grid.innerHTML = `<div class="cards-empty">Не удалось загрузить: ${escapeHtml(
          e.message || e
        )}</div>`;
      }
    } finally {
      pollInFlight = false;
    }
  }

  $("card-modal-backdrop").onclick = closeModal;
  $("card-modal-close").onclick = closeModal;
  $("card-modal-close-trade").onclick = () => {
    if (currentModalCard) closeTrade(currentModalCard.id);
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !modal.hidden) closeModal();
  });

  pollOnce();
  pollTimer = setInterval(pollOnce, POLL_MS);
  tickTimer = setInterval(tickLive, 1000);
  window.addEventListener("beforeunload", () => {
    if (pollTimer) clearInterval(pollTimer);
    if (tickTimer) clearInterval(tickTimer);
  });
})();
