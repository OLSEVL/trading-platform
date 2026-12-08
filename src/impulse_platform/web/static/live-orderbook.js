/**
 * Стакан linear USDT: REST-снимок + Bybit public WS.
 * Topics: orderbook.200.{symbol}, publicTrade.{symbol} (режимы ms / ms-full).
 *
 * Режимы (настройка «Режим»):
 *  1 classic  — прежний вид (гистограмма + группировка)
 *  2 ms       — MetaScalp-визуал: плотности 1–4, USD/coin, линейка %
 *  3 ms-full  — полный блок: кластера | стакан (лента цен справа убрана — дубль)
 *
 * API: ImpulseLiveOrderbook.create({ host, getPriceFormat? }) → { subscribe, unsubscribe }
 */
(function (global) {
  "use strict";

  const WS_URL = "wss://stream.bybit.com/v5/public/linear";
  /* 200 уровней: на XAU/тонких рынках .50 после группировки почти пусто */
  const DEPTH = 200;
  const DEFAULT_SHOW = 20;
  const GROUP_MULT = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000];
  const TAPE_MAX = 80;
  /* Макс. колонок ТФ; пустые слева отбрасываем, чтобы в первом столбике были цифры */
  const CLUSTER_COLS = 8;
  /* Свой таймфрейм стакана (кластера). Не связан с ТФ свечей. */
  const CLUSTER_TF_SEC = [5, 15, 30, 60, 300];
  /* Длительность вспышки тика на строке стакана (как print в MetaScalp) */
  const TICK_FLASH_MS = 420;
  /* Цвета порогов плотностей (как уровни 1–4 в MS) */
  const TIER_COLORS = [
    "rgba(226, 184, 60, 0.55)",
    "rgba(232, 128, 48, 0.65)",
    "rgba(220, 64, 140, 0.72)",
    "rgba(168, 96, 255, 0.78)",
  ];

  function tickDecimals(step) {
    const n = Number(step);
    if (!Number.isFinite(n) || n <= 0) return 4;
    const s = n.toFixed(12).replace(/0+$/, "").replace(/\.$/, "");
    const i = s.indexOf(".");
    return i < 0 ? 0 : s.length - i - 1;
  }

  function fmtStep(step) {
    return Number(step).toFixed(tickDecimals(step));
  }

  function roundToStep(n, step) {
    const d = tickDecimals(step);
    const f = Math.pow(10, d);
    return Math.round(n * f) / f;
  }

  /** Bid: пол вниз; ask: потолок вверх — спред не схлопывается. */
  function bucketPrice(price, step, side) {
    const q = price / step;
    const raw = side === "bid" ? Math.floor(q + 1e-9) * step : Math.ceil(q - 1e-9) * step;
    return roundToStep(raw, step);
  }

  function topicBook(symbol) {
    return `orderbook.${DEPTH}.${String(symbol || "").toUpperCase()}`;
  }

  function topicTrade(symbol) {
    return `publicTrade.${String(symbol || "").toUpperCase()}`;
  }

  function fmtSize(n) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    if (v >= 1e6) return (v / 1e6).toFixed(2) + "M";
    if (v >= 1000) return (v / 1000).toFixed(2) + "K";
    if (v >= 1) return v.toFixed(3);
    return v.toFixed(4);
  }

  function fmtUsd(n) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    if (v >= 1e6) return "$" + (v / 1e6).toFixed(2) + "M";
    if (v >= 1000) return "$" + (v / 1000).toFixed(1) + "K";
    if (v >= 10) return "$" + v.toFixed(0);
    return "$" + v.toFixed(2);
  }

  function createLiveOrderbook(opts) {
    const host = opts && opts.host;
    let ws = null;
    let bookTopic = null;
    let tradeTopic = null;
    let wanted = null;
    let intentionalClose = false;
    let reconnectTimer = null;
    let bids = new Map();
    let asks = new Map();
    let lastSeq = 0;
    let raf = 0;
    let lastPaintAt = 0;
    let lastAskHtml = "";
    let lastBidHtml = "";
    let lastTapeHtml = "";
    let lastClusterHtml = "";
    let seedGen = 0;
    let ready = false;
    let groupStep = 0;
    let showLevels = DEFAULT_SHOW;
    let densityOn = true;
    let layoutMode = "ms-full"; // classic | ms | ms-full
    let unitMode = "usd"; // coin | usd
    let rulerOn = true;
    let clusterTfSec = 15;
    /** Вспышки тиков на строках (MetaScalp prints); выкл = старый вид без вспышек */
    let tickFlashOn = true;
    /* Дефолт = палитра скрина MS; переопределяются в ⚙ → «Цвета вспышек» */
    let tickFlashBuy = "#6ad66a";
    let tickFlashSell = "#f07a7d";
    /** Колесо/drag стакана: выкл = жёсткая фиксация окна (⚙ → «Прокрутка стакана») */
    let scrollEnabled = true;
    /** Вертикальные объёмы стакана на графике (DOM histogram у прайс-оси) */
    let chartVolOn = true;
    /**
     * Привязка к графику (чекбокс):
     *  - chartSyncOn: все Y уровней = priceToCoordinate / viewport (масштаб графика)
     *  - chartSyncPaused: ручной скролл — якорь не следует за last, НО масштаб остаётся
     *  - выкл: обычный flex + translateY лестницы
     * dblclick снимает pause и снова клеит mid к last на графике.
     */
    let chartSyncOn = true;
    let chartSyncPaused = false;
    let lastChartViewport = null; // { top, bottom, last, mid, screenLast, pxPerPrice, ... }
    let midPrice = 0;
    let uiBound = false;
    let tape = []; // {t, side, price, size}
    /* clusters: Map bucketTs → Map price → {buy, sell} */
    let clusters = new Map();
    /**
     * Якорь видимого окна (абсолютная цена у линии спреда).
     * null = следовать за mid (live); число = замок: окно НЕ двигается само
     * при смене BBO / кластеров / вспышках — только колесо, drag или dblclick.
     */
    let scrollAnchorPx = null;
    let panDrag = null; // { y0, anchor0 } при перетаскивании у спреда
    /* Кратковременные вспышки тиков на .book-row: Map price → { side, until } */
    let tickFlashes = new Map();
    let tickFlashTimer = 0;
    /* После смены уровней — поставить mid в центр видимой области */
    let pendingScrollToMid = false;

    function layoutParent() {
      return (host && (host.closest(".dash") || host.closest(".bot-layout"))) || null;
    }

    function meta(text) {
      const el = host && host.querySelector("#book-meta");
      if (el) el.textContent = text;
    }

    function tickSize() {
      const fmt = opts.getPriceFormat ? opts.getPriceFormat() : null;
      const t = fmt && Number(fmt.minMove);
      return Number.isFinite(t) && t > 0 ? t : 0.0001;
    }

    function activeStep() {
      const tick = tickSize();
      return groupStep > 0 ? Math.max(groupStep, tick) : tick;
    }

    function fmtPx(p) {
      const n = Number(p);
      if (!Number.isFinite(n)) return "—";
      const step = activeStep();
      const tick = tickSize();
      if (step > tick * 1.001) return n.toFixed(tickDecimals(step));
      const fmtMod = global.ImpulsePriceFormat;
      const fmt = opts.getPriceFormat ? opts.getPriceFormat() : null;
      if (fmtMod && fmt) return fmtMod.format(n, fmt);
      return n.toFixed(tickDecimals(tick));
    }

    function storeKey(symbol) {
      return "impulse_book_group_" + String(symbol || "").toUpperCase();
    }

    function loadSavedStep(symbol) {
      try {
        const raw = localStorage.getItem(storeKey(symbol));
        const n = Number(raw);
        return Number.isFinite(n) && n > 0 ? n : 0;
      } catch (_) {
        return 0;
      }
    }

    function saveStep(symbol, step) {
      try {
        localStorage.setItem(storeKey(symbol), String(step));
      } catch (_) {
        /* ignore */
      }
    }

    function loadDisplayPrefs() {
      try {
        const n = Number(localStorage.getItem("impulse_book_show"));
        if (Number.isFinite(n) && n >= 5) showLevels = Math.min(DEPTH, Math.max(5, Math.round(n)));
        const d = localStorage.getItem("impulse_book_density");
        if (d === "0") densityOn = false;
        if (d === "1") densityOn = true;
        const lay = localStorage.getItem("impulse_book_layout");
        if (lay === "classic" || lay === "ms" || lay === "ms-full") layoutMode = lay;
        const u = localStorage.getItem("impulse_book_unit");
        if (u === "coin" || u === "usd") unitMode = u;
        const r = localStorage.getItem("impulse_book_ruler");
        if (r === "0") rulerOn = false;
        if (r === "1") rulerOn = true;
        const ctf = Number(localStorage.getItem("impulse_book_cluster_tf"));
        if (CLUSTER_TF_SEC.indexOf(ctf) >= 0) clusterTfSec = ctf;
        const tf = localStorage.getItem("impulse_book_tick_flash");
        if (tf === "0") tickFlashOn = false;
        if (tf === "1") tickFlashOn = true;
        const tfBuy = localStorage.getItem("impulse_book_tick_flash_buy");
        const tfSell = localStorage.getItem("impulse_book_tick_flash_sell");
        if (tfBuy && /^#[0-9a-fA-F]{6}$/.test(tfBuy)) tickFlashBuy = tfBuy.toLowerCase();
        if (tfSell && /^#[0-9a-fA-F]{6}$/.test(tfSell)) tickFlashSell = tfSell.toLowerCase();
        const scrl = localStorage.getItem("impulse_book_scroll");
        if (scrl === "0") scrollEnabled = false;
        if (scrl === "1") scrollEnabled = true;
        // Вертикальные объёмы на графике — по умолчанию вкл.
        const cv = localStorage.getItem("impulse_book_chart_vol");
        if (cv === "0") chartVolOn = false;
        if (cv === "1") chartVolOn = true;
        // Привязка середины/масштаба стакана к графику — по умолчанию вкл.
        const cs = localStorage.getItem("impulse_book_chart_sync");
        if (cs === "0") chartSyncOn = false;
        if (cs === "1") chartSyncOn = true;
      } catch (_) {
        /* ignore */
      }
    }

    function saveDisplayPrefs() {
      try {
        localStorage.setItem("impulse_book_show", String(showLevels));
        localStorage.setItem("impulse_book_density", densityOn ? "1" : "0");
        localStorage.setItem("impulse_book_layout", layoutMode);
        localStorage.setItem("impulse_book_unit", unitMode);
        localStorage.setItem("impulse_book_ruler", rulerOn ? "1" : "0");
        localStorage.setItem("impulse_book_cluster_tf", String(clusterTfSec));
        localStorage.setItem("impulse_book_tick_flash", tickFlashOn ? "1" : "0");
        localStorage.setItem("impulse_book_tick_flash_buy", tickFlashBuy);
        localStorage.setItem("impulse_book_tick_flash_sell", tickFlashSell);
        localStorage.setItem("impulse_book_scroll", scrollEnabled ? "1" : "0");
        localStorage.setItem("impulse_book_chart_vol", chartVolOn ? "1" : "0");
        localStorage.setItem("impulse_book_chart_sync", chartSyncOn ? "1" : "0");
      } catch (_) {
        /* ignore */
      }
    }

    /** Курсор/атрибут: прокрутка выкл → grab не нужен, DOM «прибит». */
    function syncScrollEnabledUi() {
      if (!host) return;
      host.setAttribute("data-scroll-enabled", scrollEnabled ? "1" : "0");
      host.classList.toggle("book-scroll-off", !scrollEnabled);
      const core = host.querySelector(".book-core");
      if (core) {
        core.style.cursor = scrollEnabled ? "" : "default";
        core.title = scrollEnabled
          ? "Колесо или тяни вверх/вниз — сдвиг уровней · двойной клик — к mid"
          : "Прокрутка стакана выключена (⚙)";
      }
    }

    /** Прокинуть цвета вспышек в CSS vars на хосте стакана. */
    function applyTickFlashColors() {
      if (!host) return;
      host.style.setProperty("--tick-flash-buy", tickFlashBuy);
      host.style.setProperty("--tick-flash-sell", tickFlashSell);
    }

    function applyLayoutDom() {
      if (!host) return;
      host.classList.remove("mode-classic", "mode-ms", "mode-ms-full");
      host.classList.add("mode-" + layoutMode);
      const parent = layoutParent();
      if (parent) {
        parent.classList.toggle("book-layout-ms-full", layoutMode === "ms-full");
        parent.classList.toggle("book-layout-ms", layoutMode === "ms");
      }
      const clustersEl = host.querySelector("#book-clusters");
      const printsEl = host.querySelector("#book-prints");
      const tapeEl = host.querySelector("#book-tape");
      const msFull = layoutMode === "ms-full";
      if (clustersEl) {
        clustersEl.hidden = !msFull;
        // Вне MS-full чистим DOM, иначе leftover кластеров крадёт высоту у .book-core
        if (!msFull) {
          clustersEl.innerHTML = "";
          lastClusterHtml = "";
        }
      }
      // Центр как в MetaScalp: полоса принтов (пузыри), не колонка цен
      if (printsEl) {
        printsEl.hidden = !msFull;
        if (!msFull) printsEl.innerHTML = "";
      }
      // Старая лента цен справа — всегда скрыта
      if (tapeEl) tapeEl.hidden = true;
      const volLabel = host.querySelector(".book-vol-label");
      if (volLabel) volLabel.textContent = unitMode === "usd" && layoutMode !== "classic" ? "USD" : "Объём";
      // Показать/скрыть MS-only поля настроек
      host.querySelectorAll(".book-set-ms-only").forEach((el) => {
        el.style.display = layoutMode === "classic" ? "none" : "";
      });
      host.querySelectorAll(".book-set-ms-full-only").forEach((el) => {
        el.style.display = layoutMode === "ms-full" ? "" : "none";
      });
      host.classList.toggle("tick-flash-off", !tickFlashOn || layoutMode === "classic");
      // Переподписка на ленту при смене режима
      syncWsTopics();
      lastAskHtml = "";
      lastBidHtml = "";
      lastTapeHtml = "";
      lastClusterHtml = "";
      // Сброс абсолютных leftover + transform после смены раскладки
      clearPriceAlign();
      const ladder = host.querySelector("#book-ladder");
      if (ladder) ladder.style.transform = "";
      const cl = host.querySelector(".cluster-ladder");
      if (cl) cl.style.transform = "";
      schedulePaint();
    }

    function groupOptions(tick) {
      const seen = new Set();
      const out = [];
      GROUP_MULT.forEach((m) => {
        const step = roundToStep(tick * m, tick);
        if (!(step > 0) || seen.has(step)) return;
        seen.add(step);
        out.push(step);
      });
      return out;
    }

    function syncGroupSelect() {
      const sel = host && host.querySelector("#book-group");
      if (!sel) return;
      const tick = tickSize();
      const optsList = groupOptions(tick);
      if (!groupStep || groupStep < tick) groupStep = tick;
      if (optsList.length && optsList.indexOf(groupStep) < 0) {
        let best = optsList[0];
        optsList.forEach((s) => {
          if (Math.abs(s - groupStep) < Math.abs(best - groupStep)) best = s;
        });
        groupStep = best;
      }
      const html = optsList
        .map((s) => {
          const v = String(s);
          const selAttr = Math.abs(s - groupStep) < s * 1e-9 ? " selected" : "";
          return `<option value="${v}"${selAttr}>${fmtStep(s)}</option>`;
        })
        .join("");
      if (sel.innerHTML !== html) sel.innerHTML = html;
      sel.value = String(groupStep);
    }

    function setSettingsOpen(open) {
      const panel = host && host.querySelector("#book-settings");
      const gear = host && host.querySelector("#book-gear");
      if (panel) panel.hidden = !open;
      if (gear) {
        gear.classList.toggle("is-on", open);
        gear.setAttribute("aria-expanded", open ? "true" : "false");
      }
    }

    function bindSettings() {
      if (!host || uiBound) return;
      uiBound = true;
      loadDisplayPrefs();
      const gear = host.querySelector("#book-gear");
      const panel = host.querySelector("#book-settings");
      const groupSel = host.querySelector("#book-group");
      const levelSel = host.querySelector("#book-levels");
      const dens = host.querySelector("#book-density");
      const layoutSel = host.querySelector("#book-layout");
      const unitSel = host.querySelector("#book-unit");
      const rulerChk = host.querySelector("#book-ruler-on");
      const clusterSel = host.querySelector("#book-cluster-tf");
      const headTfSel = host.querySelector("#book-tf");
      const tickFlashChk = host.querySelector("#book-tick-flash");
      const tickFlashBuyIn = host.querySelector("#book-tick-flash-buy");
      const tickFlashSellIn = host.querySelector("#book-tick-flash-sell");
      const scrollChk = host.querySelector("#book-scroll-on");
      const chartVolChk = host.querySelector("#book-chart-vol");
      const chartSyncChk = host.querySelector("#book-chart-sync");
      if (levelSel) levelSel.value = String(showLevels);
      if (dens) dens.checked = densityOn;
      if (layoutSel) layoutSel.value = layoutMode;
      if (unitSel) unitSel.value = unitMode;
      if (rulerChk) rulerChk.checked = rulerOn;
      // Шапка и шестерёнка показывают один и тот же ТФ стакана
      if (clusterSel) clusterSel.value = String(clusterTfSec);
      if (headTfSel) headTfSel.value = String(clusterTfSec);
      if (tickFlashChk) tickFlashChk.checked = tickFlashOn;
      if (tickFlashBuyIn) tickFlashBuyIn.value = tickFlashBuy;
      if (tickFlashSellIn) tickFlashSellIn.value = tickFlashSell;
      if (scrollChk) scrollChk.checked = scrollEnabled;
      if (chartVolChk) chartVolChk.checked = chartVolOn;
      if (chartSyncChk) chartSyncChk.checked = chartSyncOn;
      applyTickFlashColors();
      syncScrollEnabledUi();
      if (gear) {
        gear.addEventListener("click", (ev) => {
          ev.stopPropagation();
          const open = panel && panel.hidden;
          setSettingsOpen(!!open);
        });
      }
      if (groupSel) {
        groupSel.addEventListener("change", () => {
          const n = Number(groupSel.value);
          if (!Number.isFinite(n) || n <= 0) return;
          groupStep = n;
          if (wanted) saveStep(wanted, n);
          // Не сбрасываем к mid: якорь перекладываем в новую сетку шага
          if (scrollAnchorPx != null && scrollAnchorPx > 0) {
            scrollAnchorPx = bucketPrice(scrollAnchorPx, n, "bid");
          }
          lastAskHtml = "";
          lastBidHtml = "";
          lastClusterHtml = "";
          schedulePaint();
        });
      }
      if (levelSel) {
        levelSel.addEventListener("change", () => {
          const n = Number(levelSel.value);
          if (!Number.isFinite(n)) return;
          showLevels = Math.min(DEPTH, Math.max(5, Math.round(n)));
          // Якорь не трогаем — только число строк в окне
          saveDisplayPrefs();
          lastAskHtml = "";
          lastBidHtml = "";
          lastClusterHtml = "";
          pendingScrollToMid = true;
          schedulePaint();
        });
      }
      if (dens) {
        dens.addEventListener("change", () => {
          densityOn = !!dens.checked;
          saveDisplayPrefs();
          schedulePaint();
        });
      }
      if (layoutSel) {
        layoutSel.addEventListener("change", () => {
          const v = layoutSel.value;
          if (v !== "classic" && v !== "ms" && v !== "ms-full") return;
          layoutMode = v;
          saveDisplayPrefs();
          applyLayoutDom();
        });
      }
      if (unitSel) {
        unitSel.addEventListener("change", () => {
          unitMode = unitSel.value === "coin" ? "coin" : "usd";
          saveDisplayPrefs();
          applyLayoutDom();
        });
      }
      if (rulerChk) {
        rulerChk.addEventListener("change", () => {
          rulerOn = !!rulerChk.checked;
          saveDisplayPrefs();
          const tip = host.querySelector("#book-ruler-tip");
          if (tip && !rulerOn) tip.hidden = true;
        });
      }
      // Смена бакета кластеров: сброс накопленных ячеек, оба селекта остаются синхронны
      function onClusterTfChange(ev) {
        const n = Number(ev.target && ev.target.value);
        if (CLUSTER_TF_SEC.indexOf(n) < 0 || n === clusterTfSec) {
          if (clusterSel) clusterSel.value = String(clusterTfSec);
          if (headTfSel) headTfSel.value = String(clusterTfSec);
          return;
        }
        clusterTfSec = n;
        clusters = new Map();
        saveDisplayPrefs();
        lastClusterHtml = "";
        if (clusterSel) clusterSel.value = String(n);
        if (headTfSel) headTfSel.value = String(n);
        schedulePaint();
      }
      if (clusterSel) clusterSel.addEventListener("change", onClusterTfChange);
      if (headTfSel) headTfSel.addEventListener("change", onClusterTfChange);
      if (tickFlashChk) {
        tickFlashChk.addEventListener("change", () => {
          tickFlashOn = !!tickFlashChk.checked;
          if (!tickFlashOn) {
            tickFlashes = new Map();
            applyTickFlashes();
          }
          saveDisplayPrefs();
          host.classList.toggle("tick-flash-off", !tickFlashOn || layoutMode === "classic");
          // ms + вспышки выкл → снять publicTrade; вкл → вернуть
          syncWsTopics();
        });
      }
      // Цвета вспышек Buy/Sell из ⚙
      const onFlashColor = () => {
        const b = tickFlashBuyIn && tickFlashBuyIn.value;
        const s = tickFlashSellIn && tickFlashSellIn.value;
        if (b && /^#[0-9a-fA-F]{6}$/.test(b)) tickFlashBuy = b.toLowerCase();
        if (s && /^#[0-9a-fA-F]{6}$/.test(s)) tickFlashSell = s.toLowerCase();
        applyTickFlashColors();
        saveDisplayPrefs();
      };
      if (tickFlashBuyIn) tickFlashBuyIn.addEventListener("input", onFlashColor);
      if (tickFlashSellIn) tickFlashSellIn.addEventListener("input", onFlashColor);
      // Прокрутка стакана вкл/выкл
      if (scrollChk) {
        scrollChk.addEventListener("change", () => {
          scrollEnabled = !!scrollChk.checked;
          // Выкл → сбросить активный pan, зафиксировать окно
          if (!scrollEnabled) {
            panDrag = null;
            const core = host.querySelector(".book-core");
            if (core) core.classList.remove("is-panning");
          }
          saveDisplayPrefs();
          syncScrollEnabledUi();
        });
      }
      // Вкл/выкл вертикальных объёмов стакана на графике
      if (chartVolChk) {
        chartVolChk.addEventListener("change", () => {
          chartVolOn = !!chartVolChk.checked;
          saveDisplayPrefs();
          // Сразу пушим снимок (или clear), чтобы оверлей не ждал следующий WS-тик
          schedulePaint();
        });
      }
      // Привязка середины стакана и шага к цене/масштабу графика
      if (chartSyncChk) {
        chartSyncChk.addEventListener("change", () => {
          chartSyncOn = !!chartSyncChk.checked;
          chartSyncPaused = false;
          saveDisplayPrefs();
          if (chartSyncOn) {
            // Синхронный getViewport — иначе align ждёт zoom/WS и mid «плывёт»
            if (!pullChartViewport(true) && lastChartViewport) {
              applyChartViewport(lastChartViewport, true);
            }
          } else {
            // Возврат к live mid — как dblclick
            resetScrollToLive();
          }
          syncScrollUi();
        });
      }
      // Viewport графика → якорь/шаг стакана
      window.addEventListener("impulse-chart-viewport", onChartViewportEvent);
      document.addEventListener("click", (ev) => {
        if (!host.contains(ev.target)) setSettingsOpen(false);
      });
      // Линейка % при наведении на строку (MS)
      host.addEventListener("mousemove", onBookHover);
      host.addEventListener("mouseleave", () => {
        const tip = host.querySelector("#book-ruler-tip");
        if (tip) tip.hidden = true;
      });
      // Вертикальный скролл как MetaScalp: колесо по всему блоку, drag по DOM
      const msBody = host.querySelector("#book-ms-body") || host;
      const coreEl = host.querySelector(".book-core");
      msBody.addEventListener("wheel", onBookWheel, { passive: false });
      if (coreEl) {
        coreEl.addEventListener("pointerdown", onBookPanDown);
        coreEl.addEventListener("pointermove", onBookPanMove);
        coreEl.addEventListener("pointerup", onBookPanUp);
        coreEl.addEventListener("pointercancel", onBookPanUp);
        coreEl.addEventListener("dblclick", onSpreadDblClick);
        // Кластера без своего скролла: едут за scrollTop DOM через translateY
        coreEl.addEventListener(
          "scroll",
          () => {
            syncClusterFollow();
          },
          { passive: true }
        );
        coreEl.title = "Колесо — прокрутка уровней · двойной клик — к mid";
      }
      applyLayoutDom();
      // При ресайзе колонки — пересчитать --book-row-h под showLevels
      try {
        if (typeof ResizeObserver !== "undefined") {
          const ladder = host.querySelector("#book-ladder");
          if (ladder) {
            const ro = new ResizeObserver(() => {
              syncRowFitHeight();
            });
            ro.observe(ladder);
          }
        }
      } catch (_) {
        /* ignore */
      }
    }

    function onBookHover(ev) {
      if (layoutMode === "classic" || !rulerOn) return;
      const row = ev.target.closest && ev.target.closest(".book-row");
      const tip = host.querySelector("#book-ruler-tip");
      if (!tip) return;
      if (!row || !midPrice) {
        tip.hidden = true;
        return;
      }
      const px = Number(row.getAttribute("data-px"));
      if (!Number.isFinite(px) || !(midPrice > 0)) {
        tip.hidden = true;
        return;
      }
      const pct = ((px - midPrice) / midPrice) * 100;
      const sign = pct >= 0 ? "+" : "";
      tip.hidden = false;
      tip.textContent = sign + pct.toFixed(3) + "%";
      const core = host.querySelector(".book-core");
      if (!core) return;
      const rect = core.getBoundingClientRect();
      tip.style.top = Math.min(rect.height - 28, Math.max(8, ev.clientY - rect.top - 12)) + "px";
    }

    function applySide(map, rows, replace) {
      if (replace) map.clear();
      (rows || []).forEach((pair) => {
        if (!pair || pair.length < 2) return;
        const px = Number(pair[0]);
        const sz = Number(pair[1]);
        if (!Number.isFinite(px) || px <= 0) return;
        if (!Number.isFinite(sz) || sz <= 0) map.delete(px);
        else map.set(px, { price: px, size: sz });
      });
    }

    function seedFromRest(data) {
      bids = new Map();
      asks = new Map();
      (data.bids || []).forEach((r) => {
        const px = Number(r && r.price);
        const sz = Number(r && r.size);
        if (!(sz > 0) || !Number.isFinite(px) || px <= 0) return;
        bids.set(px, { price: px, size: sz });
      });
      (data.asks || []).forEach((r) => {
        const px = Number(r && r.price);
        const sz = Number(r && r.size);
        if (!(sz > 0) || !Number.isFinite(px) || px <= 0) return;
        asks.set(px, { price: px, size: sz });
      });
      lastSeq = Number(data.seq) || 0;
      ready = true;
      schedulePaint();
    }

    function groupedLevels(map, side) {
      const step = activeStep();
      const acc = new Map();
      map.forEach((row) => {
        if (!row || !(row.size > 0) || !(row.price > 0) || !Number.isFinite(row.price)) return;
        const px = bucketPrice(row.price, step, side);
        if (!(px > 0)) return;
        acc.set(px, (acc.get(px) || 0) + row.size);
      });
      const rows = [];
      acc.forEach((size, price) => rows.push({ price, size }));
      if (side === "bid") rows.sort((a, b) => b.price - a.price);
      else rows.sort((a, b) => a.price - b.price);
      // Полная глубина (до DEPTH) — окно режет visibleBookWindow по якорю
      return rows.slice(0, DEPTH);
    }

    function sortedBids() {
      return groupedLevels(bids, "bid");
    }

    function sortedAsks() {
      return groupedLevels(asks, "ask");
    }

    function isScrollLocked() {
      return scrollAnchorPx != null && Number.isFinite(scrollAnchorPx) && scrollAnchorPx > 0;
    }

    /** Текущий mid из BBO — только для live-follow и первичного лока. */
    function liveMidFromBook(allAsks, allBids) {
      const ba = allAsks && allAsks[0];
      const bb = allBids && allBids[0];
      if (ba && bb) return (ba.price + bb.price) / 2;
      if (ba) return ba.price;
      if (bb) return bb.price;
      return midPrice > 0 ? midPrice : 0;
    }

    /**
     * Видимое окно — до showLevels РЕАЛЬНЫХ уровней (size>0) на сторону.
     * Раньше locked-режим строил сетку anchor±i·step и потом выкидывал пустые →
     * при group>tick на экране оставалось ≪ showLevels (часто ~10–20 вместо 50).
     * Live (якорь null): лучшие ask/bid у BBO.
     * Locked: ближайшие уровни выше/ниже якоря из полной глубины.
     */
    function visibleBookWindow(allAsks, allBids) {
      const asks = allAsks || [];
      const bids = allBids || [];
      const n = Math.max(1, showLevels | 0);
      if (!isScrollLocked()) {
        return {
          askRows: asks.slice(0, n),
          bidRows: bids.slice(0, n),
        };
      }
      const step = activeStep();
      const anchor = roundToStep(scrollAnchorPx, step);
      // asks[] по возрастанию цены → после filter price>anchor первые = ближайшие к mid
      const askRows = asks.filter((r) => r && r.price > anchor && r.size > 0).slice(0, n);
      // bids[] по убыванию → price<anchor первые = ближайшие к mid
      const bidRows = bids.filter((r) => r && r.price < anchor && r.size > 0).slice(0, n);
      return { askRows, bidRows, anchor: anchor };
    }

    /**
     * Фиксированная высота строки. Лестница выше панели — скролл только у .book-core.
     * Кластера не скроллятся сами: syncClusterFollow сдвигает их на тот же scrollTop.
     */
    function syncRowFitHeight() {
      const ROW_PX = 14;
      const FONT_PX = 11.5;
      const ladder = host && host.querySelector("#book-ladder");
      if (!host) return;
      if (host.classList.contains("book-price-align")) {
        host.style.removeProperty("--book-row-h");
        host.style.removeProperty("--book-row-font");
        if (ladder) {
          ladder.style.height = "";
          ladder.style.flex = "";
        }
        return;
      }
      const n = Math.max(1, showLevels | 0);
      host.style.setProperty("--book-row-h", ROW_PX + "px");
      host.style.setProperty("--book-row-font", FONT_PX + "px");
      if (ladder) {
        ladder.style.height = n * ROW_PX * 2 + "px";
        ladder.style.flex = "0 0 auto";
      }
    }

    /** Кластера следуют за скроллом DOM. Своего overflow-скролла у них нет. */
    function syncClusterFollow() {
      const core = host && host.querySelector(".book-core");
      const ladder = host && host.querySelector(".cluster-ladder");
      if (!ladder) return;
      if (!core || host.classList.contains("book-price-align")) {
        ladder.style.transform = "";
        return;
      }
      const y = core.scrollTop || 0;
      ladder.style.transform = y > 0 ? "translateY(" + (-y).toFixed(1) + "px)" : "";
    }

    /** Mid (спред) в центр видимой области после смены числа уровней. */
    function scrollCoreToMid() {
      if (!host || host.classList.contains("book-price-align")) return;
      const core = host.querySelector(".book-core");
      const spr = host.querySelector("#book-spread");
      if (!core || !spr) return;
      if (core.scrollHeight <= core.clientHeight + 2) {
        core.scrollTop = 0;
        syncClusterFollow();
        return;
      }
      const coreRect = core.getBoundingClientRect();
      const sprRect = spr.getBoundingClientRect();
      const delta =
        sprRect.top + sprRect.height / 2 - (coreRect.top + core.clientHeight / 2);
      core.scrollTop += delta;
      syncClusterFollow();
    }

    /** Цена в центре стакана: якорь скролла / sync, иначе live mid. */
    function centerPrice() {
      if (isScrollLocked()) return roundToStep(scrollAnchorPx, activeStep());
      return midPrice > 0 ? roundToStep(midPrice, activeStep()) : 0;
    }

    /**
     * Коридор скролла вокруг live mid — не зависит от дыр в ликвидности,
     * иначе колесо «упёрлось» и казалось, что стакан не скроллится.
     */
    function clampAnchorRange(px) {
      if (!(px > 0)) return px;
      const step = activeStep();
      const mid = liveMidFromBook(sortedAsks(), sortedBids()) || scrollAnchorPx;
      if (!(mid > 0)) return px;
      const span = step * Math.max(DEPTH * 3, showLevels * 8);
      return Math.max(mid - span, Math.min(mid + span, px));
    }

    function ensureScrollLocked() {
      if (isScrollLocked()) return;
      const mid = liveMidFromBook(sortedAsks(), sortedBids());
      const step = activeStep();
      scrollAnchorPx = mid > 0 ? roundToStep(mid, step) : null;
    }

    /**
     * Высота строки стакана (для translateY лестницы).
     */
    function measureRowH() {
      const row = host && host.querySelector("#book-asks .book-row, #book-bids .book-row");
      if (row) {
        const h = row.getBoundingClientRect().height;
        if (h > 2) return h;
      }
      return 14;
    }

    /** Чекбокс «привязка» включён → Y всегда от шкалы графика (даже при ручном скролле). */
    function bindingUsesChartScale() {
      return !!chartSyncOn;
    }

    /** Следовать mid за last на свечах (не в pause после колеса/drag). */
    function bindingFollowsChartLast() {
      return chartSyncOn && !chartSyncPaused;
    }

    /**
     * Viewport графика от другой пары (BTC→XAU): last ~60k при mid золота ~3.5k.
     * Без проверки все строки absolute уходят off-screen → пустой стакан.
     */
    function viewportMatchesBook(vp) {
      if (!vp) return false;
      const last = Number(vp.last) || Number(vp.mid) || 0;
      const bookMid =
        midPrice > 0 ? midPrice : liveMidFromBook(sortedAsks(), sortedBids());
      if (!(bookMid > 0) || !(last > 0)) return true; // ещё нет mid книги — не блокируем
      const rel = Math.abs(bookMid - last) / Math.max(bookMid, last);
      return rel <= 0.25;
    }

    /**
     * Сдвиг всей лестницы (asks + спред + bids) по Y — только когда привязка ВЫКЛ.
     * При chartSyncOn абсолютные Y из applyPriceAlignLayout, transform сбрасываем.
     */
    function syncLadderTransform() {
      if (!host) return;
      const ladder = host.querySelector("#book-ladder");
      const core = host.querySelector(".book-core");
      const clusterLadder = host.querySelector(".cluster-ladder");
      if (!ladder) return;
      // Привязка к графику: никаких translateY — иначе уезжаем от priceToCoordinate
      if (bindingUsesChartScale()) {
        ladder.style.transform = "";
        if (clusterLadder) clusterLadder.style.transform = "";
        if (core) core.classList.remove("is-ladder-scrolled");
        return;
      }
      if (!isScrollLocked() || !(scrollAnchorPx > 0)) {
        ladder.style.transform = "";
        if (clusterLadder) clusterLadder.style.transform = "";
        if (core) core.classList.remove("is-ladder-scrolled");
        return;
      }
      const step = activeStep();
      const live = liveMidFromBook(sortedAsks(), sortedBids()) || midPrice;
      if (!(live > 0) || !(step > 0)) {
        ladder.style.transform = "";
        if (clusterLadder) clusterLadder.style.transform = "";
        return;
      }
      // Якорь выше mid → смотрим выше по цене → лестница едет вниз (спред уходит вверх по экрану)
      const deltaLevels = (scrollAnchorPx - live) / step;
      const dy = deltaLevels * measureRowH();
      const t = "translateY(" + dy.toFixed(1) + "px)";
      ladder.style.transform = t;
      if (clusterLadder) clusterLadder.style.transform = t;
      if (core) core.classList.add("is-ladder-scrolled");
    }

    /**
     * Ручной сдвиг окна на N шагов цены.
     * Привязка ON: pause follow-last, но уровни остаются на Y шкалы графика.
     * Привязка OFF: flex-окно + translateY лестницы.
     */
    function nudgeScroll(deltaLevels) {
      if (!scrollEnabled) return;
      const n = deltaLevels | 0;
      if (!n) return;
      if (chartSyncOn) chartSyncPaused = true;
      ensureScrollLocked();
      if (!isScrollLocked()) return;
      const step = activeStep();
      const next = roundToStep(scrollAnchorPx + n * step, step);
      const clamped = clampAnchorRange(next);
      if (clamped === scrollAnchorPx) {
        syncScrollUi();
        if (!bindingUsesChartScale()) syncLadderTransform();
        else paintNow();
        return;
      }
      scrollAnchorPx = clamped;
      lastAskHtml = "";
      lastBidHtml = "";
      lastClusterHtml = "";
      paintNow();
      syncScrollUi();
    }

    function resetScrollToLive() {
      chartSyncPaused = false;
      if (chartSyncOn && lastChartViewport) {
        applyChartViewport(lastChartViewport, true);
        return;
      }
      if (scrollAnchorPx == null) {
        syncScrollUi();
        return;
      }
      scrollAnchorPx = null;
      lastAskHtml = "";
      lastBidHtml = "";
      lastClusterHtml = "";
      paintNow();
      syncScrollUi();
    }

    function syncScrollUi() {
      if (!host) return;
      const locked = isScrollLocked();
      // ⧉ = follow last; ↕ = ручной якорь при включённой шкале графика
      const following = bindingFollowsChartLast() && locked;
      const scaled = bindingUsesChartScale() && locked;
      const spr = host.querySelector("#book-spread");
      const core = host.querySelector(".book-core");
      if (core) {
        core.classList.toggle("is-scrolled", locked && !following);
        core.classList.toggle("is-chart-synced", following);
      }
      if (spr) {
        spr.classList.toggle("is-scrolled", locked && !following);
        spr.classList.toggle("is-chart-synced", following || scaled);
      }
      host.setAttribute("data-scroll-locked", locked ? "1" : "0");
      host.setAttribute("data-chart-sync", chartSyncOn ? (chartSyncPaused ? "paused" : "1") : "0");
      host.setAttribute(
        "data-scroll-anchor",
        locked ? String(scrollAnchorPx) : ""
      );
    }

    /**
     * Шаг группы под масштаб графика (~14px на строку).
     * Без авто-шага при sync все уровни tick=0.1 схлопываются в одну полоску (~4px).
     * Не укрупняем сильнее ideal*2: иначе на XAU после bucket остаётся 2–3 уровня.
     */
    function pickStepForSpan(halfSpan, pxPerPrice) {
      const tick = tickSize();
      if (!(tick > 0)) return null;
      let ideal;
      if (pxPerPrice > 0) {
        // Цель: читаемая строка ~14px на шкале графика
        ideal = 14 / pxPerPrice;
      } else if (halfSpan > 0 && showLevels > 0) {
        ideal = halfSpan / showLevels;
      } else {
        return null;
      }
      const optsList = groupOptions(tick);
      if (!optsList.length) return null;
      const capped = optsList.filter((s) => s <= Math.max(tick, ideal * 2));
      const pool = capped.length ? capped : optsList;
      let best = pool[0];
      pool.forEach((s) => {
        if (Math.abs(s - ideal) < Math.abs(best - ideal)) best = s;
      });
      return best;
    }

    /**
     * Viewport графика → якорь (follow-last) + перерисовка Y.
     * Шаг группы не трогаем: авто-step=20 на BTC оставлял 2–3 строки.
     * Если pxPer×tick слишком мелкий — applyPriceAlignLayout откатывается на flex.
     * force=true: снять pause и снова клеить mid к last (dblclick / вкл sync).
     */
    function applyChartViewport(vp, force) {
      if (!vp) return;
      // Чужой инструмент в viewport — не кэшируем, иначе paint спрячет все строки
      if (!viewportMatchesBook(vp)) {
        const hadStale =
          lastChartViewport && !viewportMatchesBook(lastChartViewport);
        if (hadStale) lastChartViewport = null;
        // Снять absolute-align, если уже «залипли» на чужом масштабе
        if (
          chartSyncOn &&
          (hadStale || (host && host.classList.contains("book-price-align")))
        ) {
          clearPriceAlign();
          paintNow();
          syncScrollUi();
        }
        return;
      }
      lastChartViewport = vp;
      if (!chartSyncOn) return;
      const last = Number(vp.last) || Number(vp.mid) || 0;
      // Follow-last: обновляем якорь. В pause — только пересчитать абсолютные Y.
      if (bindingFollowsChartLast() || force) {
        if (force) chartSyncPaused = false;
        if (last > 0) {
          const step = activeStep();
          const nextAnchor = roundToStep(last, step);
          const anchorSame = scrollAnchorPx === nextAnchor && isScrollLocked();
          if (!anchorSame) {
            scrollAnchorPx = nextAnchor;
            lastAskHtml = "";
            lastBidHtml = "";
            lastClusterHtml = "";
          }
        }
      } else if (!isScrollLocked() && last > 0) {
        // После смены символа якорь сброшен, а publishViewport мог быть dedup't —
        // всё равно зафиксировать окно, иначе align никогда не включится.
        scrollAnchorPx = roundToStep(last, activeStep());
        lastAskHtml = "";
        lastBidHtml = "";
        lastClusterHtml = "";
      }
      paintNow();
      syncScrollUi();
    }

    function onChartViewportEvent(ev) {
      // Привязка к графику выкл — не гоняем apply/paint на каждый viewport-пульс.
      if (!chartSyncOn) return;
      const d = ev && ev.detail;
      if (!d) return;
      applyChartViewport(d, false);
    }

    /**
     * Подтянуть viewport синхронно через getViewport (без ожидания CustomEvent).
     * forceApply=true: publish + applyChartViewport (чекбокс / смена пары).
     * forceApply=false: только записать lastChartViewport (из paintNow, без реэнтранси).
     */
    function pullChartViewport(forceApply) {
      try {
        const api = global.ImpulseBookChartVolume;
        if (!api || typeof api.getViewport !== "function") return null;
        if (forceApply && typeof api.publishViewport === "function") {
          api.publishViewport();
        }
        const vp = api.getViewport();
        if (!vp) return null;
        if (forceApply) applyChartViewport(vp, true);
        else lastChartViewport = vp;
        return vp;
      } catch (_) {
        return null;
      }
    }

    /** Колесо: прокрутка лестницы DOM. Кластера только повторяют этот сдвиг. */
    function onBookWheel(ev) {
      if (ev.target && ev.target.closest && ev.target.closest("#book-settings")) return;
      if (!scrollEnabled) {
        ev.preventDefault();
        return;
      }
      const dy = ev.deltaY;
      if (!dy) return;
      const core = host && host.querySelector(".book-core");
      if (
        core &&
        !host.classList.contains("book-price-align") &&
        core.scrollHeight > core.clientHeight + 2
      ) {
        ev.preventDefault();
        core.scrollTop += dy;
        syncClusterFollow();
        return;
      }
      ev.preventDefault();
      let pxPerStep = measureRowH();
      if (bindingUsesChartScale() && lastChartViewport && lastChartViewport.pxPerPrice > 0) {
        pxPerStep = Math.max(4, lastChartViewport.pxPerPrice * activeStep());
      }
      const steps = Math.max(1, Math.min(12, Math.round(Math.abs(dy) / Math.max(8, pxPerStep)) || 1));
      nudgeScroll(dy < 0 ? steps : -steps);
    }

    function onBookPanDown(ev) {
      if (!scrollEnabled) return;
      if (ev.button != null && ev.button !== 0) return;
      // Не начинаем drag с интерактивных контролов внутри core
      if (ev.target && ev.target.closest && ev.target.closest("button, a, input, select, label")) return;
      const core = host && host.querySelector(".book-core");
      if (!core || !core.contains(ev.target)) return;
      ev.preventDefault();
      if (chartSyncOn) chartSyncPaused = true;
      ensureScrollLocked();
      if (!isScrollLocked()) return;
      panDrag = { y0: ev.clientY, anchor0: scrollAnchorPx };
      core.classList.add("is-panning");
      try {
        core.setPointerCapture(ev.pointerId);
      } catch (_) {
        /* ignore */
      }
    }

    function onBookPanMove(ev) {
      if (!scrollEnabled || !panDrag || panDrag.anchor0 == null) return;
      if (chartSyncOn) chartSyncPaused = true;
      const step = activeStep();
      // При привязке drag в цене = ΔY / pxPerPrice (масштаб графика)
      let rowH = measureRowH();
      if (bindingUsesChartScale() && lastChartViewport && lastChartViewport.pxPerPrice > 0) {
        rowH = Math.max(4, lastChartViewport.pxPerPrice * step);
      }
      // Тянем вниз → смотрим ниже по цене (как жесты в MS)
      const deltaLevels = Math.round((panDrag.y0 - ev.clientY) / rowH);
      const next = roundToStep(panDrag.anchor0 + deltaLevels * step, step);
      const clamped = clampAnchorRange(next);
      if (clamped === scrollAnchorPx) return;
      scrollAnchorPx = clamped;
      lastAskHtml = "";
      lastBidHtml = "";
      lastClusterHtml = "";
      paintNow();
      syncScrollUi();
    }

    function onBookPanUp(ev) {
      if (!panDrag) return;
      panDrag = null;
      const core = host && host.querySelector(".book-core");
      if (core) {
        core.classList.remove("is-panning");
        try {
          core.releasePointerCapture(ev.pointerId);
        } catch (_) {
          /* ignore */
        }
      }
    }

    function onSpreadDblClick(ev) {
      ev.preventDefault();
      resetScrollToLive();
    }

    /** Объём для отображения: coin или USD (size × mid). */
    function displaySize(level) {
      if (unitMode === "usd" && layoutMode !== "classic" && midPrice > 0) {
        return level.size * midPrice;
      }
      return level.size;
    }

    /**
     * Авто-пороги плотностей как в MS: база = медиана топ-N уровней,
     * tier2=2×, tier3=4×, tier4=8× (в единицах отображения).
     */
    function densityThresholds(allSizes) {
      if (!allSizes.length) return [Infinity, Infinity, Infinity, Infinity];
      const sorted = allSizes.slice().sort((a, b) => b - a);
      const top = sorted.slice(0, Math.min(12, sorted.length));
      const mid = top[Math.floor(top.length / 2)] || top[0] || 1;
      const base = Math.max(mid * 0.85, sorted[Math.min(4, sorted.length - 1)] || mid);
      return [base, base * 2, base * 4, base * 8];
    }

    function tierOf(size, thresholds) {
      if (!densityOn) return -1;
      let t = -1;
      for (let i = 0; i < 4; i += 1) {
        if (size >= thresholds[i]) t = i;
      }
      return t;
    }

    /**
     * @param {string} side ask|bid
     * @param {{price:number,size:number}} level
     * @param {boolean} [isBest] лучший ask/bid у спреда — полная заливка как на скрине MS
     */
    function rowHtml(side, level, maxSz, thresholds, isBest) {
      // Защита: нулевая цена / нулевой объём не должны попадать в DOM
      if (!level || !(level.price > 0) || !(level.size > 0)) return "";
      const shown = displaySize(level);
      if (!(shown > 0)) return "";
      const maxShown = maxSz;
      const ratio = maxShown > 0 ? Math.min(1, shown / maxShown) : 0;
      const pct = ratio * 100;
      const tier = layoutMode === "classic" ? -1 : tierOf(shown, thresholds);
      const alpha = densityOn ? 0.1 + 0.55 * Math.sqrt(ratio) : 0.16;
      // fmtUsd(0) → "$0.00" (truthy) — раньше обходил fallback «·» и рисовал пустой $0
      const szText =
        unitMode === "usd" && layoutMode !== "classic" ? fmtUsd(shown) : fmtSize(level.size);
      const tierAttr = tier >= 0 ? ` data-tier="${tier}"` : "";
      const tierStyle =
        tier >= 0
          ? `--book-tier:${TIER_COLORS[tier]};`
          : "";
      const bestCls = isBest ? (side === "ask" ? " best-ask" : " best-bid") : "";
      // MetaScalp DOM: объём слева, цена справа (одна цена на уровень)
      return `<div class="book-row ${side}${bestCls}" data-px="${level.price}"${tierAttr} style="--book-pct:${pct.toFixed(1)}%;--book-alpha:${alpha.toFixed(3)};${tierStyle}">
        <span class="book-sz">${szText}</span>
        <span class="book-px">${fmtPx(level.price)}</span>
      </div>`;
    }

    function paintTape() {
      const el = host && host.querySelector("#book-tape");
      if (!el || layoutMode !== "ms-full") return;
      const rows = tape
        .slice(0, TAPE_MAX)
        .map((tr) => {
          const cls = tr.side === "Buy" ? "buy" : "sell";
          const sz =
            unitMode === "usd" ? fmtUsd(tr.size * tr.price) : fmtSize(tr.size);
          return `<div class="tape-row ${cls}"><span class="tape-px">${fmtPx(tr.price)}</span><span class="tape-sz">${sz}</span></div>`;
        })
        .join("");
      if (rows !== lastTapeHtml) {
        el.innerHTML = rows || '<div class="tape-empty muted">Лента…</div>';
        lastTapeHtml = rows;
      }
    }

    /** Короткий объём для ячейки кластера (всегда с цифрой, умещается в узкую колонку). */
    function fmtClusterVol(n) {
      const v = Number(n);
      if (!Number.isFinite(v) || !(v > 0)) return "";
      if (unitMode === "usd" && midPrice > 0) {
        const usd = v * midPrice;
        if (usd >= 1e6) return (usd / 1e6).toFixed(1) + "M";
        if (usd >= 1000) return (usd / 1000).toFixed(usd >= 10000 ? 0 : 1) + "K";
        if (usd >= 10) return String(Math.round(usd));
        return usd.toFixed(1);
      }
      if (v >= 1000) return (v / 1000).toFixed(1) + "K";
      if (v >= 10) return v.toFixed(1);
      if (v >= 1) return v.toFixed(2);
      return v.toFixed(3);
    }

    /**
     * Footprint-кластера как в MS: уровни = стакан, в ячейках цифры объёма.
     * Пустые ТФ-колонки слева не рисуем — иначе «первый столбик» выглядит пустым.
     * Слева колонка Σ (сумма по уровню) — всегда с цифрой, если были сделки.
     */
    function paintClusters(askView, bidRows) {
      const el = host && host.querySelector("#book-clusters");
      if (!el || layoutMode !== "ms-full") return;
      const now = Date.now();
      const bucketMs = clusterTfSec * 1000;
      const prices = [];
      (askView || []).forEach((r) => prices.push(r.price));
      (bidRows || []).forEach((r) => prices.push(r.price));

      function cellAt(ts, px) {
        const col = clusters.get(ts);
        return (col && col.get(px)) || { buy: 0, sell: 0 };
      }

      // Кандидаты ТФ от старых к новым
      const rawCols = [];
      for (let i = CLUSTER_COLS - 1; i >= 0; i -= 1) {
        rawCols.push(Math.floor(now / bucketMs) * bucketMs - i * bucketMs);
      }
      // Оставляем колонки, где есть хоть один объём на видимых ценах (+ всегда текущую)
      const liveTs = rawCols[rawCols.length - 1];
      const cols = rawCols.filter((ts) => {
        if (ts === liveTs) return true;
        for (let i = 0; i < prices.length; i += 1) {
          const c = cellAt(ts, prices[i]);
          if (c.buy + c.sell > 0) return true;
        }
        return false;
      });
      // До 4 последних непустых ТФ; если активен только текущий слот —
      // не дублируем его рядом с Σ (первый столбик = крупные цифры суммы).
      let viewCols = cols.length ? cols.slice(-4) : rawCols.slice(-4);
      const showTf = viewCols.length > 1;
      if (!showTf) viewCols = [];
      const nCols = viewCols.length;

      function rowHtml(px, side) {
        let rowTot = 0;
        let rowBuy = 0;
        // Сумма по всем сырым слотам (не только видимым ТФ)
        rawCols.forEach((ts) => {
          const cell = cellAt(ts, px);
          rowTot += cell.buy + cell.sell;
          rowBuy += cell.buy;
        });
        let cells = "";
        viewCols.forEach((ts) => {
          const cell = cellAt(ts, px);
          const tot = cell.buy + cell.sell;
          if (!(tot > 0)) {
            cells += '<span class="cluster-cell empty">·</span>';
            return;
          }
          const cls = cell.buy >= cell.sell ? "buy" : "sell";
          const label = fmtClusterVol(tot);
          cells +=
            `<span class="cluster-cell ${cls}" title="${fmtPx(px)} · ${label}">` +
            label +
            "</span>";
        });
        const totCls =
          rowTot > 0 ? (rowBuy >= rowTot / 2 ? "buy" : "sell") : "";
        const totLabel = rowTot > 0 ? fmtClusterVol(rowTot) : "·";
        return (
          `<div class="cluster-row ${side}" data-px="${px}">` +
          `<span class="cluster-tot ${totCls}">${totLabel}</span>` +
          cells +
          "</div>"
        );
      }

      const headTf = showTf
        ? '<span>кластера · ' +
          (clusterTfSec >= 60 && clusterTfSec % 60 === 0
            ? clusterTfSec / 60 + "м"
            : clusterTfSec + "с") +
          "</span>"
        : "<span>объём</span>";
      let html =
        '<div class="cluster-ladder' +
        (showTf ? "" : " cluster-ladder-sumonly") +
        '" style="--cluster-cols:' +
        Math.max(1, nCols) +
        '">' +
        '<div class="cluster-head"><span class="cluster-tot-h">Σ</span>' +
        headTf +
        "</div>" +
        '<div class="cluster-asks">';
      (askView || []).forEach((r) => {
        html += rowHtml(r.price, "ask");
      });
      html +=
        '</div><div class="cluster-mid" aria-hidden="true"></div><div class="cluster-bids">';
      (bidRows || []).forEach((r) => {
        html += rowHtml(r.price, "bid");
      });
      html += "</div></div>";
      if (html !== lastClusterHtml) {
        el.innerHTML = html;
        lastClusterHtml = html;
      }
    }

    function paintNow() {
      if (!host) return;
      const askEl = host.querySelector("#book-asks");
      const bidEl = host.querySelector("#book-bids");
      const sprEl = host.querySelector("#book-spread");
      if (!askEl || !bidEl) return;

      // Viewport до align (event мог не прийти / dedup после смены пары)
      if (bindingUsesChartScale() && !lastChartViewport) {
        pullChartViewport(false);
      }
      // Чужой viewport (BTC→XAU) — иначе absolute прячет все строки золота
      if (lastChartViewport && !viewportMatchesBook(lastChartViewport)) {
        lastChartViewport = null;
        clearPriceAlign();
      }
      syncGroupSelect();

      const allAsks = sortedAsks();
      const allBids = sortedBids();
      // True BBO для mid / спреда — не зависит от сдвига окна
      const bestBid = allBids[0];
      const bestAsk = allAsks[0];
      if (bestBid && bestAsk) midPrice = (bestBid.price + bestAsk.price) / 2;
      else if (bestBid) midPrice = bestBid.price;
      else if (bestAsk) midPrice = bestAsk.price;

      // Авто-якорь до окна: смена символа обнуляет scrollAnchor, viewport мог быть dedup't
      if (bindingUsesChartScale() && !isScrollLocked()) {
        const vpLast =
          lastChartViewport &&
          (Number(lastChartViewport.last) || Number(lastChartViewport.mid) || 0);
        const fallback = vpLast > 0 ? vpLast : midPrice;
        if (fallback > 0) scrollAnchorPx = roundToStep(fallback, activeStep());
      }
      if (isScrollLocked() && midPrice > 0 && scrollAnchorPx > 0) {
        const rel = Math.abs(scrollAnchorPx - midPrice) / midPrice;
        if (rel > 0.2) {
          const vpLast =
            lastChartViewport &&
            (Number(lastChartViewport.last) || Number(lastChartViewport.mid) || 0);
          const liveOk = !(vpLast > 0) || Math.abs(vpLast - midPrice) / midPrice <= 0.2;
          scrollAnchorPx = roundToStep(liveOk && vpLast > 0 ? vpLast : midPrice, activeStep());
          chartSyncPaused = false;
          lastAskHtml = "";
          lastBidHtml = "";
          lastClusterHtml = "";
        }
      }

      let win = visibleBookWindow(allAsks, allBids);
      let bidRows = win.bidRows;
      let askRows = win.askRows;
      // Страховка: без size/price не рисуем; дыра у якоря → откат к лучшим BBO
      {
        const fa = askRows.filter((r) => r && r.price > 0 && r.size > 0);
        const fb = bidRows.filter((r) => r && r.price > 0 && r.size > 0);
        if (fa.length + fb.length > 0) {
          askRows = fa;
          bidRows = fb;
        } else if (allAsks.length + allBids.length > 0) {
          askRows = allAsks.filter((r) => r && r.price > 0 && r.size > 0).slice(0, showLevels);
          bidRows = allBids.filter((r) => r && r.price > 0 && r.size > 0).slice(0, showLevels);
        } else {
          askRows = [];
          bidRows = [];
        }
      }
      // Подогнать высоту строки под N уровней (иначе DOM=50, на экране ~23)
      syncRowFitHeight();

      const allDisp = [];
      bidRows.concat(askRows).forEach((r) => allDisp.push(displaySize(r)));
      let maxSz = 0;
      allDisp.forEach((s) => {
        if (s > maxSz) maxSz = s;
      });
      const thresholds = densityThresholds(allDisp);

      // askView: сверху далеко, снизу best ask (у спреда). bidRows[0] = best bid.
      const askView = askRows.slice().reverse();
      const bestAskPx = askView.length ? askView[askView.length - 1].price : 0;
      const bestBidPx = bidRows.length ? bidRows[0].price : 0;
      const askHtml = askView
        .map((r) => rowHtml("ask", r, maxSz, thresholds, r.price === bestAskPx))
        .join("");
      const bidHtml = bidRows
        .map((r) => rowHtml("bid", r, maxSz, thresholds, r.price === bestBidPx))
        .join("");
      if (askHtml !== lastAskHtml) {
        askEl.innerHTML = askHtml;
        lastAskHtml = askHtml;
      }
      if (bidHtml !== lastBidHtml) {
        bidEl.innerHTML = bidHtml;
        lastBidHtml = bidHtml;
      }
      lastPaintAt = performance.now();
      // Mid: без линий — только подсветка best-ask / best-bid. Цена mid — в #book-meta.
      if (sprEl) {
        const ctr = centerPrice();
        // Скрытый носитель mid для sync/тестов (визуально height:0)
        const priceLine = ctr > 0 && Number.isFinite(ctr) ? fmtPx(ctr) : "—";
        sprEl.innerHTML = `<span class="book-spread-px">${priceLine}</span>`;
        sprEl.dataset.mid = ctr > 0 ? String(ctr) : "";
        sprEl.setAttribute("aria-hidden", "true");
        const following = bindingFollowsChartLast() && isScrollLocked();
        const scrolled = isScrollLocked() && !following;
        const nearLive =
          midPrice > 0 && ctr > 0 && Math.abs(ctr - midPrice) <= activeStep() * 1.5;
        sprEl.classList.toggle("is-live-mid", nearLive && !scrolled);
        // Шапка: спред BBO (распред. цены ask−bid) + режим (⧉ / ↕)
        let head = layoutMode === "ms-full" ? "MS" : layoutMode === "ms" ? "MS" : "live";
        if (ready) head += " live";
        let bboSpread = null;
        if (bestBid && bestAsk && bestAsk.price > 0 && bestBid.price > 0) {
          const spr = bestAsk.price - bestBid.price;
          if (spr >= 0 && Number.isFinite(spr)) {
            bboSpread = spr;
            const sprPct = midPrice > 0 ? ((spr / midPrice) * 100).toFixed(3) : "";
            head +=
              layoutMode === "classic"
                ? ` · спред ${fmtPx(spr)}`
                : ` · ${fmtPx(spr)}` + (sprPct ? ` · ${sprPct}%` : "");
          }
        }
        if (following) head += " · ⧉";
        else if (scrolled) head += " · ↕";
        meta(head);
        // Для тестов / отладки: BBO-спред в data-атрибуте (не путать с mid-полоской)
        if (bboSpread != null) sprEl.dataset.bboSpread = String(bboSpread);
        else delete sprEl.dataset.bboSpread;
      }
      syncScrollUi();
      if (layoutMode === "ms-full") {
        // Те же askView/bidRows → кластера строго напротив цен стакана
        paintClusters(askView, bidRows);
      }
      // Привязка ON: строки на Y = priceToCoordinate / viewport; OFF: flex + translateY
      applyPriceAlignLayout(centerPrice());
      syncLadderTransform();
      // Вспышки тиков поверх строк (после возможной замены innerHTML)
      applyTickFlashes();
      // На график — уровни по tickSize (не по группе DOM / дефолту 0.0001).
      const chartAskTick = levelsAtTick(asks, "ask").slice().reverse();
      const chartBidTick = levelsAtTick(bids, "bid");
      const chartSizes = [];
      chartAskTick.concat(chartBidTick).forEach((r) => chartSizes.push(displaySize(r)));
      let chartMax = 0;
      chartSizes.forEach((s) => {
        if (s > chartMax) chartMax = s;
      });
      publishChartLevels(
        chartAskTick,
        chartBidTick,
        chartMax,
        densityThresholds(chartSizes)
      );
      if (pendingScrollToMid) {
        pendingScrollToMid = false;
        requestAnimationFrame(() => scrollCoreToMid());
      } else {
        syncClusterFollow();
      }
    }

    /** Группировка строго по tick пары (для вертикальных объёмов на графике). */
    function levelsAtTick(map, side) {
      const step = tickSize();
      const acc = new Map();
      map.forEach((row) => {
        if (!row || !(row.size > 0) || !(row.price > 0) || !Number.isFinite(row.price)) return;
        const px = bucketPrice(row.price, step, side);
        if (!(px > 0)) return;
        acc.set(px, (acc.get(px) || 0) + row.size);
      });
      const rows = [];
      acc.forEach((size, price) => rows.push({ price, size }));
      if (side === "bid") rows.sort((a, b) => b.price - a.price);
      else rows.sort((a, b) => a.price - b.price);
      return rows.slice(0, DEPTH);
    }

    /**
     * Выравнивание строк стакана по Y цены на графике (режим привязки).
     * screenTop/screenBot/screenLast из impulse-chart-viewport.
     * Выкл / pause → обычный flex-ladder.
     */
    function clearPriceAlign() {
      if (!host) return;
      host.classList.remove("book-price-align");
      const nodes = host.querySelectorAll(
        ".book-row, .cluster-row, #book-spread, .cluster-mid, .book-side, .book-clusters, .cluster-asks, .cluster-bids"
      );
      nodes.forEach((el) => {
        el.style.top = "";
        el.style.height = "";
        el.style.position = "";
        el.style.left = "";
        el.style.right = "";
        el.style.transform = "";
        el.style.lineHeight = "";
        // Off-screen строки прятались через hidden — возвращаем только их.
        // Контейнеры (#book-clusters / .book-side / …) НЕ трогаем: иначе
        // clearPriceAlign после applyLayoutDom снова показывает кластера в classic/ms
        // и leftover HTML сжимает .book-core до ~80px.
        if (
          el.classList.contains("book-row") ||
          el.classList.contains("cluster-row") ||
          el.id === "book-spread" ||
          el.classList.contains("cluster-mid")
        ) {
          el.hidden = false;
        }
      });
      // Не сбрасываем translate лестницы здесь — syncLadderTransform решит сам
    }

    function applyPriceAlignLayout(centerPx) {
      // Привязка по чекбоксу: Y всегда от шкалы графика (pause только отключает follow-last)
      const vp = lastChartViewport;
      if (
        !bindingUsesChartScale() ||
        !isScrollLocked() ||
        !vp ||
        !(vp.top > 0) ||
        !(vp.bottom > 0) ||
        vp.top === vp.bottom ||
        !viewportMatchesBook(vp)
      ) {
        clearPriceAlign();
        return;
      }
      const body = host.querySelector("#book-ms-body") || host;
      const bodyRect = body.getBoundingClientRect();
      if (!(bodyRect.height > 20)) {
        clearPriceAlign();
        return;
      }
      const span = vp.top - vp.bottom;
      const screenSpan = (vp.screenBot || 0) - (vp.screenTop || 0);
      if (!(span > 0) || !(screenSpan > 0)) {
        clearPriceAlign();
        return;
      }
      const step = activeStep();
      const pxPer = Number(vp.pxPerPrice) || screenSpan / span;
      // tick=0.1 на zoom-out → ~0.04px/строка; absolute даёт «кашу» как на скринах.
      // Порог 8px: ниже — обычный flex (читаемо); выше — выравнивание по шкале графика.
      if (!(pxPer > 0) || pxPer * step < 8) {
        clearPriceAlign();
        return;
      }
      host.classList.add("book-price-align");
      // Screen-Y цены: линейно по viewport (= priceToCoordinate + fallback из chart-book-volume)
      function screenYForPrice(price) {
        if (!(price > 0)) return null;
        // Точное совпадение с last → используем screenLast (уже с fallback)
        const last = Number(vp.last) || Number(vp.mid) || 0;
        if (last > 0 && Math.abs(price - last) < step * 0.51 && vp.screenLast != null) {
          return vp.screenLast;
        }
        const t = (vp.top - price) / span;
        return vp.screenTop + t * screenSpan;
      }
      // Мин. 10px — иначе шрифт 0.72rem не читается
      const rowH = Math.max(10, Math.min(20, pxPer * step * 0.92));

      /**
       * Ставим элемент на абсолютный screenY.
       * Референс — parentElement (book-side / book-ladder), не offsetParent:
       * после #book-ladder + absolute .book-side offsetParent врал и давал сдвиг ~300px.
       */
      function placeEl(el, screenY, h, isCluster) {
        if (!el || screenY == null || !Number.isFinite(screenY)) return;
        const parent = el.parentElement || host.querySelector("#book-ladder") || body;
        const parentRect = parent.getBoundingClientRect();
        const top = screenY - parentRect.top - h / 2;
        const parentH = parentRect.height || bodyRect.height;
        if (top + h < -2 || top > parentH + 2) {
          el.style.top = "";
          el.hidden = true;
          return;
        }
        el.hidden = false;
        el.style.position = "absolute";
        el.style.left = "0";
        el.style.right = "0";
        el.style.top = top.toFixed(1) + "px";
        el.style.height = h.toFixed(1) + "px";
        if (isCluster) el.style.lineHeight = h.toFixed(1) + "px";
      }

      function placeRows(sel, isCluster) {
        host.querySelectorAll(sel).forEach((row) => {
          const p = Number(row.dataset.px);
          if (!(p > 0)) return;
          placeEl(row, screenYForPrice(p), rowH, isCluster);
        });
      }
      placeRows("#book-asks .book-row, #book-bids .book-row", false);
      placeRows("#book-clusters .cluster-row", true);

      // Mid/спред: при follow-last → screenLast; при ручном якоре → Y якоря на шкале графика
      const follow = bindingFollowsChartLast();
      let midScreen = null;
      if (follow && vp.screenLast != null) midScreen = vp.screenLast;
      else if (centerPx > 0) midScreen = screenYForPrice(centerPx);
      else if (vp.screenLast != null) midScreen = vp.screenLast;
      else midScreen = bodyRect.top + bodyRect.height / 2;
      // Mid-маркер невидим (0px); якорь sync — по screenY best ask/bid строк
      const sprH = 0;
      placeEl(host.querySelector("#book-spread"), midScreen, Math.max(1, sprH) || 1, false);
      const cm = host.querySelector(".cluster-mid");
      if (cm) {
        cm.style.display = "none";
        placeEl(cm, midScreen, 1, false);
      }
    }

    /**
     * Сумма footprint-кластеров на цене (все недавние ТФ-слоты).
     * Нужна для левого «серого» крыла вертикальных объёмов на графике.
     */
    function clusterTotalAt(px) {
      if (!(px > 0) || !clusters.size) return 0;
      const now = Date.now();
      const bucketMs = clusterTfSec * 1000;
      let tot = 0;
      for (let i = 0; i < CLUSTER_COLS; i += 1) {
        const ts = Math.floor(now / bucketMs) * bucketMs - i * bucketMs;
        const col = clusters.get(ts);
        const cell = col && col.get(px);
        if (cell) tot += (cell.buy || 0) + (cell.sell || 0);
      }
      return tot;
    }

    /**
     * Публикуем уровни стакана для оверлея на свечах (CustomEvent).
     * chart-book-volume.js рисует горизонтальные бары у прайс-оси.
     */
    // После выкл. «объёмы на графике» шлём clear один раз, не на каждый paint.
    let chartVolCleared = false;

    function publishChartLevels(askView, bidRows, maxSz, thresholds) {
      if (typeof window === "undefined" || !window.dispatchEvent) return;
      if (!chartVolOn || !wanted) {
        if (chartVolCleared) return;
        chartVolCleared = true;
        try {
          window.dispatchEvent(
            new CustomEvent("impulse-orderbook-chart", {
              detail: { enabled: false, symbol: wanted || "" },
            })
          );
        } catch (_) {
          /* ignore */
        }
        return;
      }
      chartVolCleared = false;
      const asks = [];
      const bids = [];
      let maxCluster = 0;
      (askView || []).forEach((r) => {
        // На график только уровни с ликвидностью (пустые бакеты не рисуем)
        if (!r || !(r.price > 0) || !(r.size > 0)) return;
        const shown = displaySize(r);
        const cl = clusterTotalAt(r.price);
        if (cl > maxCluster) maxCluster = cl;
        asks.push({
          price: r.price,
          size: r.size,
          shown: shown,
          tier: tierOf(shown, thresholds || []),
          cluster: cl,
        });
      });
      (bidRows || []).forEach((r) => {
        if (!r || !(r.price > 0) || !(r.size > 0)) return;
        const shown = displaySize(r);
        const cl = clusterTotalAt(r.price);
        if (cl > maxCluster) maxCluster = cl;
        bids.push({
          price: r.price,
          size: r.size,
          shown: shown,
          tier: tierOf(shown, thresholds || []),
          cluster: cl,
        });
      });
      // Не затираем оверлей пустым кадром между unsubscribe и REST-снимком
      if (!asks.length && !bids.length) {
        if (!ready) return;
      }
      try {
        window.dispatchEvent(
          new CustomEvent("impulse-orderbook-chart", {
            detail: {
              enabled: true,
              symbol: wanted,
              mid: midPrice,
              // step = tick пары: оверлей сам укрупняет под px/цену
              step: tickSize(),
              tick: tickSize(),
              maxShown: maxSz || 0,
              maxCluster: maxCluster,
              densityOn: densityOn,
              unit: unitMode,
              clusterTfSec: clusterTfSec,
              asks: asks,
              bids: bids,
              ts: Date.now(),
            },
          })
        );
      } catch (_) {
        /* ignore */
      }
    }

    function schedulePaint() {
      if (raf) return;
      const wait = Math.max(0, 100 - (performance.now() - lastPaintAt));
      raf = requestAnimationFrame(() => {
        raf = 0;
        if (wait > 16) {
          schedulePaint();
          return;
        }
        paintNow();
      });
    }

    function onBookMsg(msg) {
      const payload = msg.data;
      if (!payload) return;
      const kind = String(msg.type || "").toLowerCase();
      const seq = Number(payload.seq) || 0;
      const u = Number(payload.u) || 0;
      const snap = kind === "snapshot" || u === 1;
      if (!snap && !ready) return;
      if (!snap && lastSeq && seq && seq < lastSeq) {
        void seedRest(wanted);
        return;
      }
      applySide(bids, payload.b, snap);
      applySide(asks, payload.a, snap);
      if (snap) ready = true;
      if (seq) lastSeq = seq;
      // Шапка (спред / ⧉) обновляется в paintNow — не затираем здесь
      schedulePaint();
    }

    /**
     * Ближайшая видимая строка к цене сделки (в пределах 1.5 шага группы).
     * Prefer сторона агрессора: Buy → asks, Sell → bids; иначе весь стакан.
     */
    function findBookRowForTrade(price, side) {
      if (!host || !(price > 0)) return null;
      const step = activeStep();
      const tol = step > 0 ? step * 1.51 : 1e-6;
      const prefer =
        side === "Buy"
          ? host.querySelectorAll("#book-asks .book-row")
          : host.querySelectorAll("#book-bids .book-row");
      const all = host.querySelectorAll("#book-asks .book-row, #book-bids .book-row");
      function nearest(list) {
        let best = null;
        let bestDist = Infinity;
        for (let i = 0; i < list.length; i += 1) {
          const row = list[i];
          const px = Number(row.getAttribute("data-px"));
          if (!Number.isFinite(px)) continue;
          const dist = Math.abs(px - price);
          if (dist < bestDist) {
            best = row;
            bestDist = dist;
          }
        }
        if (best && bestDist <= tol) {
          return { row: best, px: Number(best.getAttribute("data-px")) };
        }
        return null;
      }
      return nearest(prefer) || nearest(all);
    }

    /**
     * Пузырь принта в центральной полосе (как в MetaScalp) — напротив уровня цены.
     * Не колонка цен: только объём сделки, выравнивание по Y строки стакана.
     */
    function spawnPrintBubble(price, side, size) {
      if (layoutMode !== "ms-full" || !tickFlashOn) return;
      const lane = host && host.querySelector("#book-prints");
      if (!lane) return;
      const hit = findBookRowForTrade(price, side);
      if (!hit || !hit.row) return;
      const core = host.querySelector(".book-core");
      if (!core) return;
      const rowRect = hit.row.getBoundingClientRect();
      const laneRect = lane.getBoundingClientRect();
      if (!(laneRect.height > 0)) return;
      const y = rowRect.top + rowRect.height / 2 - laneRect.top;
      const shown =
        unitMode === "usd" && midPrice > 0 ? size * midPrice : size;
      const label =
        unitMode === "usd" ? fmtClusterVol(size) || fmtUsd(shown) : fmtSize(size);
      const el = document.createElement("span");
      el.className = "book-print " + (side === "Buy" ? "buy" : "sell");
      el.textContent = label || "·";
      el.style.top = Math.max(4, Math.min(laneRect.height - 18, y - 9)) + "px";
      lane.appendChild(el);
      // Удаляем после анимации — не копит DOM
      setTimeout(() => {
        if (el.parentNode) el.parentNode.removeChild(el);
      }, 900);
      // Не больше ~12 пузырей одновременно
      while (lane.childNodes.length > 12) {
        lane.removeChild(lane.firstChild);
      }
    }

    /** Ширина вспышки (%) по объёму тика — крупнее тик → шире бар (цена справа свободна). */
    function tickFlashPct(size) {
      const s = Number(size) || 0;
      if (!(s > 0)) return 22;
      // Логарифмическая шкала: мелкие тики ~22%, крупные до ~70% ширины строки
      const pct = 18 + Math.min(52, Math.log10(1 + s * 50) * 22);
      return Math.max(18, Math.min(70, pct));
    }

    /** Запомнить вспышку и наложить класс на DOM (отдельно от кластеров/Σ). */
    function queueTickFlash(price, side, size) {
      if (!tickFlashOn || layoutMode === "classic") return;
      const hit = findBookRowForTrade(price, side);
      if (!hit) return; // цена вне видимого окна — нечего подсвечивать
      const flashSide = side === "Buy" ? "buy" : "sell";
      const prev = tickFlashes.get(hit.px);
      const accSize = (prev && prev.size > 0 ? prev.size : 0) + (Number(size) || 0);
      // Продлеваем / копим объём (ширина бара); сторона = последний тик
      tickFlashes.set(hit.px, {
        side: flashSide,
        size: accSize,
        until: performance.now() + TICK_FLASH_MS,
      });
      applyTickFlashes();
      spawnPrintBubble(price, side, size);
      if (tickFlashTimer) clearTimeout(tickFlashTimer);
      tickFlashTimer = setTimeout(() => {
        tickFlashTimer = 0;
        applyTickFlashes();
      }, TICK_FLASH_MS + 50);
    }

    /**
     * Вспышки buy/sell: зелёный/красный со скрина, ширина --tick-flash-pct.
     * Не перезапускаем анимацию зря — обновляем % и класс.
     */
    function applyTickFlashes() {
      if (!host) return;
      const now = performance.now();
      tickFlashes.forEach((v, px) => {
        if (!v || v.until <= now) tickFlashes.delete(px);
      });
      if (!tickFlashOn || layoutMode === "classic") {
        host.querySelectorAll(".book-row.tick-flash-buy, .book-row.tick-flash-sell").forEach((el) => {
          el.classList.remove("tick-flash-buy", "tick-flash-sell");
          el.style.removeProperty("--tick-flash-pct");
        });
        return;
      }
      const step = activeStep();
      const tol = step > 0 ? step * 0.51 : 1e-8;
      const rows = host.querySelectorAll("#book-asks .book-row, #book-bids .book-row");
      const want = new Set();
      tickFlashes.forEach((v, px) => {
        for (let i = 0; i < rows.length; i += 1) {
          const row = rows[i];
          const p = Number(row.getAttribute("data-px"));
          if (!Number.isFinite(p) || Math.abs(p - px) > tol) continue;
          const cls = v.side === "buy" ? "tick-flash-buy" : "tick-flash-sell";
          const other = cls === "tick-flash-buy" ? "tick-flash-sell" : "tick-flash-buy";
          row.classList.remove(other);
          if (!row.classList.contains(cls)) row.classList.add(cls);
          row.style.setProperty("--tick-flash-pct", tickFlashPct(v.size).toFixed(1) + "%");
          want.add(row);
          break;
        }
      });
      host.querySelectorAll(".book-row.tick-flash-buy, .book-row.tick-flash-sell").forEach((el) => {
        if (!want.has(el)) {
          el.classList.remove("tick-flash-buy", "tick-flash-sell");
          el.style.removeProperty("--tick-flash-pct");
        }
      });
    }

    function ingestTrades(rows) {
      if (!rows || !rows.length) return;
      const step = activeStep();
      const bucketMs = clusterTfSec * 1000;
      rows.forEach((tr) => {
        const price = Number(tr.p);
        const size = Number(tr.v);
        const side = tr.S === "Sell" ? "Sell" : "Buy";
        const t = Number(tr.T) || Date.now();
        if (!(price > 0) || !(size > 0)) return;
        tape.unshift({ t, side, price, size });
        // Кластерная ячейка (без изменений логики Σ / footprint)
        const ts = Math.floor(t / bucketMs) * bucketMs;
        const px = bucketPrice(price, step, side === "Buy" ? "bid" : "ask");
        if (!clusters.has(ts)) clusters.set(ts, new Map());
        const col = clusters.get(ts);
        const cell = col.get(px) || { buy: 0, sell: 0 };
        if (side === "Buy") cell.buy += size;
        else cell.sell += size;
        col.set(px, cell);
        // MetaScalp-style: вспышка на уровне + пузырь в полосе принтов
        queueTickFlash(price, side, size);
      });
      if (tape.length > TAPE_MAX) tape.length = TAPE_MAX;
      // Чистим старые колонки кластеров
      const minTs = Date.now() - CLUSTER_COLS * bucketMs * 2;
      clusters.forEach((_, ts) => {
        if (ts < minTs) clusters.delete(ts);
      });
      schedulePaint();
    }

    function onTradeMsg(msg) {
      const data = msg.data;
      if (!data) return;
      ingestTrades(Array.isArray(data) ? data : [data]);
    }

    async function seedRest(symbol) {
      const gen = ++seedGen;
      try {
        const res = await fetch(
          "/api/market/orderbook/" + encodeURIComponent(symbol) + "?limit=" + DEPTH
        );
        if (!res.ok) throw new Error("orderbook " + res.status);
        const data = await res.json();
        if (gen !== seedGen || wanted !== symbol) return;
        seedFromRest(data);
        meta("snapshot");
      } catch (_) {
        if (gen === seedGen) meta("нет снимка");
      }
    }

    /** Нужен ли publicTrade: только если UI реально потребляет тики. */
    function tradesWanted() {
      // ms-full: лента + footprint-кластера (даже без вспышек)
      if (layoutMode === "ms-full") return true;
      // ms: тики только для вспышек на уровнях
      if (layoutMode === "ms" && tickFlashOn) return true;
      // classic — без ленты/кластеров/вспышек
      return false;
    }

    function desiredTopics() {
      if (!wanted) return [];
      const list = [topicBook(wanted)];
      // Не держим publicTrade «на всякий случай» — это лишний WS-трафик Bybit.
      if (tradesWanted()) list.push(topicTrade(wanted));
      return list;
    }

    function syncWsTopics() {
      if (!ws || ws.readyState !== WebSocket.OPEN || !wanted) return;
      const want = desiredTopics();
      const have = [];
      if (bookTopic) have.push(bookTopic);
      if (tradeTopic) have.push(tradeTopic);
      const toUnsub = have.filter((t) => want.indexOf(t) < 0);
      const toSub = want.filter((t) => have.indexOf(t) < 0);
      try {
        if (toUnsub.length) ws.send(JSON.stringify({ op: "unsubscribe", args: toUnsub }));
        if (toSub.length) ws.send(JSON.stringify({ op: "subscribe", args: toSub }));
      } catch (_) {
        /* ignore */
      }
      bookTopic = want.find((t) => t.indexOf("orderbook.") === 0) || null;
      tradeTopic = want.find((t) => t.indexOf("publicTrade.") === 0) || null;
    }

    function subscribe(symbol) {
      const next = String(symbol || "").toUpperCase();
      if (!next) return;
      const sameSymbol = wanted === next;
      wanted = next;
      intentionalClose = false;
      // Повторный subscribe той же пары (dashboard loadSymbol/cache/bybit)
      // НЕ должен сбрасывать якорь скролла и очищать книгу — иначе окно «прыгает».
      if (!sameSymbol) {
        bids = new Map();
        asks = new Map();
        tape = [];
        clusters = new Map();
        scrollAnchorPx = null; // только смена инструмента → live mid
        midPrice = 0; // иначе viewportMatchesBook сравнивает last новой пары со старым mid
        chartSyncPaused = false; // новая пара — снова follow-last
        // Сброс viewport предыдущей пары — иначе absolute-align прячет все строки
        lastChartViewport = null;
        clearPriceAlign();
        panDrag = null;
        tickFlashes = new Map();
        if (tickFlashTimer) {
          clearTimeout(tickFlashTimer);
          tickFlashTimer = 0;
        }
        lastSeq = 0;
        ready = false;
        lastAskHtml = "";
        lastBidHtml = "";
        lastTapeHtml = "";
        lastClusterHtml = "";
        lastPaintAt = 0;
        groupStep = loadSavedStep(next) || tickSize();
        pendingScrollToMid = true;
      }
      bindSettings();
      syncGroupSelect();
      // После сброса якоря сразу восстановить привязку (синхронный getViewport + force)
      if (!sameSymbol && chartSyncOn) {
        pullChartViewport(true);
      }
      // REST-снимок только при смене пары — повторный subscribe из loadSymbol не долбит API
      if (!sameSymbol) void seedRest(next);
      const nextBook = topicBook(next);
      if (ws && ws.readyState === WebSocket.OPEN && bookTopic === nextBook) {
        syncWsTopics();
        meta(layoutMode === "ms-full" ? "MS live" : "live");
        return;
      }
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          const old = [];
          if (bookTopic) old.push(bookTopic);
          if (tradeTopic) old.push(tradeTopic);
          if (old.length) ws.send(JSON.stringify({ op: "unsubscribe", args: old }));
          const args = desiredTopics();
          ws.send(JSON.stringify({ op: "subscribe", args: args }));
          bookTopic = nextBook;
          tradeTopic = args.find((t) => t.indexOf("publicTrade.") === 0) || null;
          meta("live");
          return;
        } catch (_) {
          /* reconnect */
        }
      }
      connect();
    }

    function unsubscribe() {
      wanted = null;
      intentionalClose = true;
      seedGen += 1;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (ws) {
        try {
          const args = [];
          if (bookTopic) args.push(bookTopic);
          if (tradeTopic) args.push(tradeTopic);
          if (args.length && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ op: "unsubscribe", args: args }));
          }
          ws.close();
        } catch (_) {
          /* ignore */
        }
        ws = null;
      }
      bookTopic = null;
      tradeTopic = null;
      meta("offline");
      // Сбрасываем оверлей вертикальных объёмов на графике
      publishChartLevels([], [], 0, []);
    }

    function connect() {
      if (!wanted) return;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (ws) {
        try {
          intentionalClose = true;
          ws.close();
        } catch (_) {
          /* ignore */
        }
        ws = null;
      }
      intentionalClose = false;
      meta("connecting…");
      const socket = new WebSocket(WS_URL);
      ws = socket;
      ws.onopen = () => {
        if (ws !== socket || !wanted || socket.readyState !== WebSocket.OPEN) return;
        const args = desiredTopics();
        bookTopic = args.find((t) => t.indexOf("orderbook.") === 0) || null;
        tradeTopic = args.find((t) => t.indexOf("publicTrade.") === 0) || null;
        try {
          socket.send(JSON.stringify({ op: "subscribe", args: args }));
        } catch (_) {
          return;
        }
        meta("live");
      };
      ws.onmessage = (ev) => {
        let msg;
        try {
          msg = JSON.parse(ev.data);
        } catch (_) {
          return;
        }
        if (msg.op === "pong" || msg.ret_msg === "pong") return;
        if (!msg.topic) return;
        if (bookTopic && msg.topic === bookTopic) onBookMsg(msg);
        else if (tradeTopic && msg.topic === tradeTopic) onTradeMsg(msg);
      };
      ws.onerror = () => meta("ws error");
      ws.onclose = () => {
        ws = null;
        bookTopic = null;
        tradeTopic = null;
        if (intentionalClose || !wanted) {
          meta("offline");
          return;
        }
        meta("reconnect…");
        reconnectTimer = setTimeout(connect, 1500);
      };
    }

    setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ op: "ping" }));
        } catch (_) {
          /* ignore */
        }
      }
    }, 20000);

    /**
     * После подгрузки tickSize пары (XAU 0.01 и т.п.) — пересобрать группу и DOM.
     * Иначе на главной первый кадр идёт с дефолтным minMove=0.0001.
     */
    function reprice() {
      syncGroupSelect();
      lastAskHtml = "";
      lastBidHtml = "";
      lastClusterHtml = "";
      if (chartSyncOn && lastChartViewport) {
        applyChartViewport(lastChartViewport, true);
      } else {
        schedulePaint();
      }
    }

    bindSettings();
    return { subscribe, unsubscribe, reprice };
  }

  global.ImpulseLiveOrderbook = { create: createLiveOrderbook };
})(window);
