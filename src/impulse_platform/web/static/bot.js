/**
 * Рабочая страница бота — /bots/{id} (bot.html).
 * Start поднимает фоновый scanner; лог тянется polling'ом /api/bots/{id}/log.
 */
(function () {
  const parts = location.pathname.split("/").filter(Boolean);
  const botId = parts[0] === "bots" ? parts[1] : null;
  if (!botId) {
    alert("Некорректный URL бота");
    return;
  }

  let bot = null;
  let chart = null;
  let candleSeries = null;
  let volumeSeries = null; // как на главной: histogram внизу
  let historyCount = 0;
  let drawnFrom = 0;
  let loadingMore = false;
  // setData / setVisibleRange сами двигают шкалу. Пока счётчик > 0, подписка
  // visible range не считает это пан пользователя и не грузит историю влево.
  let viewportSuppress = 0;
  // Как часто перерисовывать SL/TP на живом баре (шкала цены едет за close).
  let lastLevelPaintAt = 0;
  let candleTimes = []; // unix-sec открытий баров текущего графика (для клипа маркеров)
  let lastOhlc = null; // запасной OHLC-тултип
  let logCursor = 0; // последний seq из /log (лёгкий poll статуса на странице бота)
  let logTimer = null;
  let chartFocusTs = null; // последний focus при смене ТФ / клике сигнала
  /** Какую сделку рисовать, если по символу их несколько. Клик по позиции. */
  let focusedTradeId = null;
  /** Перерисовать окно вокруг сделки, когда список сделок пришёл позже свечей. */
  let alignChartToTrades = null;
  /** Тикеры Bybit: symbol → {last_price, turnover24h, price24h_pcnt} — вторая строка сайдбара */
  let tickerBySym = {};
  let indLayer = null; // OsEngine + TV SMC (chart-indicators.js)
  let priceFmt = { precision: 4, minMove: 0.0001 }; // Bybit tickSize текущей пары
  /** Клик пользователя; GET/poll не имеют права откатить подсветку на старый selected_symbol. */
  let uiSelected = null;
  let selectGen = 0;
  /** Смена пары отменяет прошлый догон Bybit, чтобы он не занимал сеть. */
  let chartAbort = null;
  let lastTrades = []; // сделки бота для зоны Вход/SL/TP на графике

  // Палитра как на главной / Bybit
  const COL_UP = "#0ecb81";
  const COL_DOWN = "#f6465d";

  const $ = (id) => document.getElementById(id);
  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }
  /** Клик по тикеру или строке позиции: график ЭТОГО бота, окно на баре сделки. */
  function openInstrumentChart(sym, ts, tradeId) {
    if (!sym) return;
    selectSymbol(
      String(sym).toUpperCase(),
      ts != null && Number.isFinite(Number(ts)) ? Number(ts) : null,
      tradeId || null
    ).catch((e) => alert(e.message));
  }
  function sigSymBtn(sym) {
    const s = String(sym || "");
    return `<button type="button" class="sig-sym" data-sym="${esc(s)}" title="График ${esc(s)}">${esc(s)}</button>`;
  }
  $("link-settings").href = `/bots/${botId}/settings`;
  if ($("link-log")) $("link-log").href = `/bots/${botId}/log`;
  if ($("link-cards")) $("link-cards").href = `/bots/${botId}/cards`;
  if ($("link-backtest")) $("link-backtest").href = `/bots/${botId}/backtest`;

  // Меню «⋯»: второстепенные ссылки не раздувают шапку
  (function wireMoreMenu() {
    const btn = $("btn-more");
    const menu = $("bot-more-menu");
    const root = $("bot-more");
    if (!btn || !menu || !root) return;
    const close = () => {
      menu.hidden = true;
      btn.setAttribute("aria-expanded", "false");
    };
    btn.onclick = (e) => {
      e.stopPropagation();
      const open = menu.hidden;
      menu.hidden = !open;
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    };
    document.addEventListener("click", (e) => {
      if (!root.contains(e.target)) close();
    });
  })();

  /** Текущий interval графика из селектора (#chart-tf). */
  function chartInterval() {
    const el = $("chart-tf");
    const v = el && el.value ? String(el.value) : "1";
    // Секундные ТФ убраны: WS их не отдаёт, REST-poll запрещён
    if (/^\d+s$/i.test(v)) return "1";
    return v;
  }

  /** Bybit interval → секунды бара: "5"→300, "D"→86400. */
  function intervalToSeconds(iv) {
    const s = String(iv || "1");
    if (s === "D") return 86400;
    if (s === "W") return 604800;
    if (s === "M") return 2592000; // ~30d, достаточно для snap маркера
    const n = parseInt(s, 10);
    return (Number.isFinite(n) && n > 0 ? n : 1) * 60;
  }

  /** Deep-link с карточки: /bots/{id}?symbol=MAVUSDT&focus=entry_bar_time */
  function chartDeepLink() {
    const q = new URLSearchParams(location.search || "");
    const symbol = String(q.get("symbol") || "").toUpperCase();
    const focusN = Number(q.get("focus"));
    return {
      symbol: symbol || null,
      focus: Number.isFinite(focusN) && focusN > 0 ? focusN : null,
    };
  }

  /** Держим URL в синхроне с графиком, чтобы F5/шаринг открывали ту же пару. */
  function writeChartDeepLink(symbol, focusTs) {
    try {
      const u = new URL(location.href);
      if (symbol) u.searchParams.set("symbol", String(symbol).toUpperCase());
      else u.searchParams.delete("symbol");
      if (focusTs != null && Number.isFinite(Number(focusTs)) && Number(focusTs) > 0) {
        u.searchParams.set("focus", String(Math.floor(Number(focusTs))));
      } else {
        u.searchParams.delete("focus");
      }
      history.replaceState(null, "", u);
    } catch (_) {
      /* ignore */
    }
  }

  function intervalLabel(iv) {
    const s = String(iv || "1");
    if (s === "D") return "1D";
    if (s === "W") return "1W";
    if (s === "M") return "1M";
    const n = parseInt(s, 10);
    if (!Number.isFinite(n)) return s;
    if (n < 60) return `${n}m`;
    if (n % 60 === 0) return `${n / 60}h`;
    return `${n}m`;
  }

  // Стакан справа от графика — тот же модуль, что на главной.
  const liveBook =
    window.ImpulseLiveOrderbook &&
    window.ImpulseLiveOrderbook.create({
      host: $("dash-book"),
      getPriceFormat: () => priceFmt,
    });

  const live = window.ImpulseLiveKline.create({
    getSeries: () => candleSeries,
    onBar: (bar) => {
      // Формирующаяся свеча должна быть в шкале — иначе маркер по signal_timestamp
      // не находит бар и LWC «прибивает» его к правому краю / отбрасывает.
      if (!bar || bar.time == null) return;
      const t = Number(bar.time);
      const lastT = candleTimes.length ? candleTimes[candleTimes.length - 1] : null;
      if (lastT == null || t > lastT) {
        candleTimes.push(t);
        historyCount = candleTimes.length;
      }
      if (volumeSeries && Number.isFinite(bar.volume)) {
        try {
          volumeSeries.update({
            time: bar.time,
            value: bar.volume,
            color: bar.close >= bar.open ? "rgba(14, 203, 129, 0.45)" : "rgba(246, 70, 93, 0.45)",
          });
        } catch (_) { /* ignore */ }
      }
      lastOhlc = bar;
      if (window.ImpulseChartHistory) {
        const sym = (bot && bot.selected_symbol) || ($("chart-title") && $("chart-title").textContent);
        if (sym) window.ImpulseChartHistory.patchBar(sym, chartInterval(), bar);
      }
      // SL/TP — canvas поверх свечей. Шкала цены едет за close, линии нужно пересчитать,
      // но не на каждом тике: хватает ~4 раза/с и обязательно на закрытии бара.
      const now = performance.now();
      if (bar.confirm || now - lastLevelPaintAt > 250) {
        lastLevelPaintAt = now;
        syncTradeOverlay();
      }
      if (!bar.confirm) return;
      if (indLayer && indLayer.getActive().length) {
        indLayer.onLiveBar(bar);
      } else if (bot && bot.selected_symbol && candleSeries) {
        try {
          candleSeries.setMarkers(buildTradeMarkers(bot.selected_symbol));
        } catch (_) { /* ignore */ }
      }
    },
    onStatus: (st) => {
      if (!bot || !bot.selected_symbol) return;
      const prev = $("chart-meta").textContent || "";
      const indTail = prev.includes(" · ind ") ? prev.slice(prev.indexOf(" · ind ")) : "";
      $("chart-meta").textContent = `${historyCount} bars · ${intervalLabel(chartInterval())} · ${st}${indTail}`;
    },
  });

  async function api(path, opts) {
    const res = await fetch(path, opts);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  // Подпись и кнопки Запуск/Стоп по статусу бота — статус рядом с действием.
  function syncRunControls(status) {
    const st = String(status || "stopped");
    const run = $("bot-run");
    const label = $("bot-status");
    const startBtn = $("btn-start");
    const stopBtn = $("btn-stop");
    if (run) run.dataset.state = st;
    const titles = {
      running: "Работает",
      stopped: "Остановлен",
      error: "Ошибка",
    };
    if (label) {
      label.textContent = titles[st] || st;
      label.className = "bot-run-state";
    }
    if (startBtn) {
      startBtn.disabled = st === "running";
      startBtn.setAttribute("aria-pressed", st === "running" ? "true" : "false");
    }
    if (stopBtn) {
      stopBtn.disabled = st !== "running";
      stopBtn.setAttribute("aria-pressed", st === "running" ? "true" : "false");
    }
  }

  // Режим исполнения: по-русски и цветом (live заметнее симуляции).
  function modeLabel(mode) {
    const m = String(mode || "dry_run");
    return ({ dry_run: "Симуляция", demo: "Demo", live: "Live" }[m] || m);
  }

  function syncModePill(mode) {
    const el = $("bot-mode");
    if (!el) return;
    const m = String(mode || "dry_run");
    el.textContent = modeLabel(m);
    el.dataset.mode = m;
    el.className = "pill mode-pill mode-" + m;
  }

  // Круг / пар·с / открытые — в шапке, без перехода в лог.
  let lastOpenCount = 0;
  function paintVitals(rs, openCount) {
    const el = $("bot-vitals");
    if (!el) return;
    if (openCount != null) lastOpenCount = Number(openCount) || 0;
    if (!rs) {
      el.textContent = lastOpenCount ? `открытых ${lastOpenCount}` : "—";
      return;
    }
    const round = rs.round != null ? rs.round : "—";
    const pps = rs.live && rs.live_pps != null ? rs.live_pps : rs.pps;
    const ppsTxt = pps != null && Number.isFinite(Number(pps)) ? `${Number(pps).toFixed(1)} пар/с` : "—";
    const live = rs.live ? " · идёт" : "";
    el.textContent = `круг #${round}${live} · ${ppsTxt} · открытых ${lastOpenCount}`;
  }

  function fillHeader(b) {
    $("bot-name").textContent = b.settings.name;
    document.title = `${b.settings.name} · Trading`;
    syncModePill(b.settings.trading_mode);
    syncRunControls(b.status);
    // Подставить символ и дефолты риска в форму ручной сделки
    syncManualTradeForm(b);
  }

  /** Синхронизация полей «Ручная сделка» с выбранной парой и risk. */
  function syncManualTradeForm(b) {
    const symEl = $("mt-symbol");
    if (!symEl) return;
    // Символ следует за выбранной парой на графике
    if (b && b.selected_symbol) symEl.value = b.selected_symbol;
    const risk = (b && b.settings && b.settings.risk) || {};
    const stake = $("mt-stake");
    const sl = $("mt-sl");
    const tp = $("mt-tp");
    if (stake && !stake.value) stake.placeholder = String(risk.stake_usdt ?? "");
    if (sl && !sl.value) sl.placeholder = String(risk.sl_percent ?? "");
    if (tp && !tp.value) tp.placeholder = String(risk.tp_percent ?? "");
  }

  async function manualTrade(side) {
    const msg = $("mt-msg");
    const symbol = (($("mt-symbol") && $("mt-symbol").value) || "").trim().toUpperCase();
    if (!symbol) {
      alert("Укажите символ");
      return;
    }
    const body = { side, symbol };
    const stake = $("mt-stake") && $("mt-stake").value;
    const sl = $("mt-sl") && $("mt-sl").value;
    const tp = $("mt-tp") && $("mt-tp").value;
    if (stake) body.stake_usdt = Number(stake);
    if (sl !== "" && sl != null) body.sl_percent = Number(sl);
    if (tp !== "" && tp != null) body.tp_percent = Number(tp);
    try {
      if (msg) msg.textContent = `${side === "buy" ? "Buy" : "Sell"} ${symbol}…`;
      const res = await api(`/api/bots/${botId}/trades/manual`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const t = res.trade || {};
      if (msg) {
        msg.textContent = `Открыто ${t.side} @ ${t.entry_price} · qty ${t.qty}`;
      }
      await refreshPositions();
      if (bot && bot.selected_symbol) applyMarkers(bot.selected_symbol);
    } catch (e) {
      if (msg) msg.textContent = "";
      alert(e.message);
    }
  }

  async function closeTrade(tradeId, ev) {
    if (ev) {
      ev.preventDefault();
      ev.stopPropagation();
    }
    if (!tradeId) return;
    if (!confirm("Закрыть позицию по рынку?")) return;
    try {
      await api(`/api/bots/${botId}/trades/${tradeId}/close`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      await refreshPositions();
      if (bot && bot.selected_symbol) applyMarkers(bot.selected_symbol);
    } catch (e) {
      alert(e.message);
    }
  }

  /** Подтянуть тикеры для второй строки метрик (как /api/market/tickers на главной). */
  async function refreshTickers() {
    try {
      // top=0 → все linear USDT (universe бота может быть ~800 пар)
      const rows = await api("/api/market/tickers?top=0");
      const map = {};
      for (const t of rows || []) {
        if (t && t.symbol) map[String(t.symbol).toUpperCase()] = t;
      }
      tickerBySym = map;
    } catch (_) {
      /* сеть — список пар всё равно рисуем без метрик */
    }
    if (bot) renderSymbols(bot);
  }

  /**
   * Сайдбар пар — как на главной: две строки.
   * 1) имя пары  2) (оборотM, цена, %) меньшим шрифтом (CSS .bot-side-panel).
   */
  function renderSymbols(b) {
    const root = $("symbols");
    const filterEl = $("sym-filter");
    const q = ((filterEl && filterEl.value) || "").trim().toUpperCase();
    let list = b.scanned_symbols || [];
    if (q) list = list.filter((sym) => String(sym).toUpperCase().includes(q));
    if (!(b.scanned_symbols || []).length) {
      root.innerHTML = '<p class="muted">Нажмите «Обновить universe»</p>';
      return;
    }
    if (!list.length) {
      root.innerHTML = '<p class="muted">Нет пар по фильтру</p>';
      root.dataset.sig = "";
      return;
    }
    // Не пересобирать 200 DOM-узлов, если цены не изменились (как throttle DOM-оверлеев на platform).
    const curSym = uiSelected || (b && b.selected_symbol) || "";
    const sig = curSym + "|" + list.map((sym) => {
      const t = tickerBySym[String(sym).toUpperCase()];
      return t ? `${sym}:${t.last_price}:${t.price24h_pcnt}` : sym;
    }).join(",");
    if (root.dataset.sig === sig) return;
    root.dataset.sig = sig;
    root.innerHTML = list
      .map((sym) => {
        const cur = uiSelected || (b && b.selected_symbol);
        const active = sym === cur ? "active" : "";
        const t = tickerBySym[String(sym).toUpperCase()];
        let meta = "";
        if (t) {
          // Оборот в миллионах USDT; % за сутки всегда (0 → +0.00%)
          const turn = ((t.turnover24h || 0) / 1e6).toFixed(1);
          const price = t.last_price != null ? t.last_price : "—";
          const pcnt = Number(t.price24h_pcnt || 0) * 100;
          const pcntCls = pcnt >= 0 ? "pcnt-up" : "pcnt-down";
          const pcntTxt = `${pcnt >= 0 ? "+" : ""}${pcnt.toFixed(2)}%`;
          meta = `<span class="sym-meta">(${turn}M, ${price}, <span class="${pcntCls}">${pcntTxt}</span>)</span>`;
        }
        return `<div class="sym ${active}" data-sym="${sym}" title="${sym}"><span class="sym-name">${sym}</span>${meta}</div>`;
      })
      .join("");
    root.querySelectorAll(".sym").forEach((el) => {
      el.onclick = () => selectSymbol(el.dataset.sym);
    });
      if (window.ImpulseChartHistory) {
        window.ImpulseChartHistory.bindHoverPrefetch(root, ".sym", chartInterval);
        // Прогрев всего списка — только после первого кадра. Иначе 200 запросов
        // встают в очередь перед свечами той пары, которую открыли.
        if (window.__chartPainted && window.ImpulseChartHistory.warmList) {
          window.ImpulseChartHistory.warmList(list, chartInterval());
        }
      }
  }

  /** Секунды бара ТЕКУЩЕГО ТФ графика (селектор), не сигнального ТФ бота. */
  function barSeconds() {
    return intervalToSeconds(chartInterval());
  }

  // Шаг между соседними барами. true — в срезе есть пропуск, рисовать его нельзя:
  // клик показал бы рваный график, а цельный ряд пришёл бы следом и подменил кадр.
  function candlesHaveGap(candles) {
    const step = barSeconds();
    if (!(step > 0) || !candles || candles.length < 2) return false;
    for (let i = 1; i < candles.length; i++) {
      if (candles[i].time - candles[i - 1].time !== step) return true;
    }
    return false;
  }

  /** Снап unix-time к открытию бара графика — LWC маркер обязан совпасть с time свечи. */
  function snapBarTime(ts) {
    const sec = barSeconds();
    const t = Number(ts);
    if (!Number.isFinite(t) || t <= 0) return null;
    return Math.floor(t / sec) * sec;
  }

  function renderSignals(b) {
    const root = $("signals");
    const items = (b.recent_signals || []).slice().reverse();
    if (!items.length) {
      root.innerHTML = '<p class="muted">Пока нет сигналов</p>';
      return;
    }
    root.innerHTML = items
      .map((s) => {
        const prev = s.is_prev ? ' <span class="pill">prev</span>' : "";
        const conf =
          s.confidence != null ? ` · conf=${Number(s.confidence).toFixed(2)}` : "";
        return `
      <div class="signal ${s.side}" data-sym="${esc(s.symbol)}" data-ts="${esc(s.signal_timestamp)}">
        <div>${sigSymBtn(s.symbol)} · ${esc(s.side).toUpperCase()} · ${esc(s.label || s.strategy_id)}${prev}</div>
        <div class="muted">${esc(s.color)}${conf} · LVL: ${esc((s.lvl_labels || []).join(" ") || "—")} · ${new Date(
          s.signal_timestamp * 1000
        ).toLocaleString()}</div>
      </div>`;
      })
      .join("");
    root.querySelectorAll(".sig-sym, .signal").forEach((el) => {
      el.onclick = (ev) => {
        if (el.classList.contains("signal") && ev.target.closest(".sig-sym")) return;
        const wrap = el.closest("[data-sym]") || el;
        openInstrumentChart(wrap.getAttribute("data-sym"), wrap.getAttribute("data-ts"));
      };
    });
    if (window.ImpulseChartHistory) {
      window.ImpulseChartHistory.bindHoverPrefetch(root, ".sig-sym, .signal", chartInterval);
    }
  }

  /** Шапка + meta: equity = start + realized + unrealized. */
  function renderPaperBalance(pb, dailyPnl, openCount) {
    const eq = $("bot-equity");
    const meta = $("positions-meta");
    if (!pb) {
      if (eq) eq.textContent = "Баланс —";
      return;
    }
    const equity = Number(pb.equity_usdt);
    const pct = Number(pb.equity_pct);
    const start = Number(pb.starting_balance_usdt);
    const unreal = Number(pb.unrealized_pnl_usdt || 0);
    const sign = pct > 0 ? "+" : "";
    if (eq) {
      eq.textContent = `Баланс ${equity.toFixed(2)} USDT (${sign}${pct.toFixed(2)}%)`;
      eq.classList.toggle("up", equity > start);
      eq.classList.toggle("down", equity < start);
      eq.title =
        `Старт ${start.toFixed(2)} · реализовано ${Number(pb.realized_pnl_usdt).toFixed(2)}` +
        ` · открытые ${unreal.toFixed(2)} (эмуляция, не кошелёк Bybit)`;
    }
    if (meta) {
      meta.textContent =
        `open ${openCount || 0} · daily ${Number(dailyPnl || 0).toFixed(2)}` +
        ` · equity ${equity.toFixed(2)} USDT`;
    }
    paintVitals(null, openCount);
  }

  async function refreshPositions() {
    const root = $("positions");
    const meta = $("positions-meta");
    if (!root) return;
    try {
      const data = await api(`/api/bots/${botId}/trades?limit=40`);
      const trades = data.trades || [];
      lastTrades = trades;
      // Свечи могли отрисоваться раньше списка сделок — тогда чужой focus
      // ещё не на что было заменить, и вход остался за правым краем хвоста.
      const title = ($("chart-title") && $("chart-title").textContent) || "";
      const want = title.toUpperCase();
      const trade =
        trades.find((t) => String(t.symbol || "").toUpperCase() === want && t.status === "open") ||
        trades.find((t) => String(t.symbol || "").toUpperCase() === want);
      const entry = trade ? snapBarTime(trade.entry_bar_time || trade.entry_ts) : null;
      if (entry && candleTimes.length && !candleTimes.includes(entry) && alignChartToTrades) {
        alignChartToTrades();
      } else {
        syncTradeOverlay();
      }
      // Эмулируемый баланс в шапке + meta позиций.
      renderPaperBalance(data.paper_balance, data.daily_pnl, data.open_count);
      if (meta && !data.paper_balance) {
        meta.textContent = `open ${data.open_count || 0} · daily PnL ${Number(
          data.daily_pnl || 0
        ).toFixed(2)} USDT`;
      }
      if (!trades.length) {
        root.innerHTML = '<p class="muted">Нет сделок</p>';
        return;
      }
      root.innerHTML = trades
        .map((t) => {
          const pnl =
            t.pnl_usdt != null
              ? ` · pnl ${Number(t.pnl_usdt).toFixed(2)}`
              : t.status === "open"
                ? ` · sl ${t.sl ?? "—"} tp ${t.tp ?? "—"}`
                : "";
          const closeBtn =
            t.status === "open"
              ? `<button type="button" class="btn secondary btn-close-trade" data-trade-id="${t.id}">Закрыть</button>`
              : "";
          return `<div class="signal ${t.side}" data-sym="${esc(t.symbol)}" data-ts="${esc(t.entry_bar_time || t.entry_ts || "")}" data-trade="${esc(t.id)}">
            <div class="row between" style="gap:8px;align-items:flex-start">
              <div>
                <div>${sigSymBtn(t.symbol)} · ${esc(t.side).toUpperCase()} · ${esc(t.status)}${pnl}</div>
                <div class="muted">${esc(t.mode)} · entry ${esc(t.entry_price)} · ${esc(t.signal_label || t.strategy_id || "")}${
                  t.exit_reason ? " · " + esc(t.exit_reason) : ""
                }</div>
              </div>
              ${closeBtn}
            </div>
          </div>`;
        })
        .join("");
      root.querySelectorAll(".sig-sym, .signal").forEach((el) => {
        el.onclick = (ev) => {
          if (ev.target && ev.target.closest && ev.target.closest(".btn-close-trade")) return;
          // И кнопка тикера, и строка: время входа на родителе, иначе график остаётся
          // на живом хвосте и SL/TP прилипают к левому краю как «давняя» сделка.
          ev.stopPropagation();
          const row = el.closest("[data-ts]") || el.closest("[data-sym]") || el;
          const raw = row.getAttribute("data-ts");
          const ts = raw != null && raw !== "" ? Number(raw) : null;
          openInstrumentChart(row.getAttribute("data-sym"), ts, row.getAttribute("data-trade"));
        };
      });
      if (window.ImpulseChartHistory) {
        window.ImpulseChartHistory.bindHoverPrefetch(root, ".sig-sym, .signal", chartInterval);
      }
      root.querySelectorAll(".btn-close-trade").forEach((btn) => {
        btn.onclick = (ev) => closeTrade(btn.getAttribute("data-trade-id"), ev);
      });
    } catch (e) {
      root.innerHTML = `<p class="muted">${e.message}</p>`;
    }
  }

  let eventsAfter = 0;
  async function pollEvents() {
    try {
      const data = await api(`/api/bots/${botId}/events?after=${eventsAfter}&limit=50`);
      const items = data.items || [];
      if (items.length) {
        eventsAfter = data.next || eventsAfter;
        // Обновить bot/signals/positions при новых событиях
        const snap = await api(`/api/bots/${botId}`);
        if (uiSelected) snap.selected_symbol = uiSelected;
        bot = snap;
        renderSignals(bot);
        // Не renderSymbols: полный rebuild ~800 строк откатывает .active на selected из GET.
        markSymbolActive(uiSelected || bot.selected_symbol);
        if (bot.selected_symbol) applyMarkers(bot.selected_symbol);
        await refreshPositions();
      }
    } catch (_) {
      /* ignore */
    }
  }

  /**
   * Привязка маркера строго к signal_timestamp сделки (время бара сигнала),
   * а не к «последней свече графика» и не к правому краю viewport.
   */
  function resolveMarkerTime(signalTs) {
    const raw = Number(signalTs);
    if (!Number.isFinite(raw) || raw <= 0) return null;
    const timeSet = new Set(candleTimes);
    // 1) точный snap к открытию бара выбранного ТФ
    const snapped = snapBarTime(raw);
    if (snapped != null && timeSet.has(snapped)) return snapped;
    // 2) бар, который СОДЕРЖИТ timestamp сделки (важно на 5m/1h: сделка на 1m внутри бара)
    const sec = barSeconds();
    for (let i = candleTimes.length - 1; i >= 0; i--) {
      const bt = candleTimes[i];
      if (raw >= bt && raw < bt + sec) return bt;
    }
    // 3) ближайший бар слева от сделки
    let best = null;
    for (let i = 0; i < candleTimes.length; i++) {
      if (candleTimes[i] <= raw) best = candleTimes[i];
      else break;
    }
    return best;
  }

  /** Если у маркеров time ещё нет в series — добавляем whitespace/заглушку нельзя;
   *  для open-бара достаточно, что REST/WS уже отдали last. Ничего. */
  function buildTradeMarkers(symbol) {
    const markers = (bot.recent_signals || [])
      .filter((s) => s.symbol === symbol)
      .map((s) => {
        const t = resolveMarkerTime(s.signal_timestamp);
        if (t == null) return null;
        const prev = s.is_prev ? " prev" : "";
        return {
          time: t,
          position: s.side === "long" ? "belowBar" : "aboveBar",
          color: s.side === "long" ? COL_UP : COL_DOWN,
          shape: s.side === "long" ? "arrowUp" : "arrowDown",
          text: `${s.label || s.strategy_id}${prev}`,
        };
      })
      .filter(Boolean);
    // Только маркеры, для которых бар реально есть в данных LWC
    const timeSet = new Set(candleTimes);
    const placed = markers.filter((m) => timeSet.has(m.time));
    const O = window.ImpulseTradeOverlay;
    const extra = O ? O.markers() : [];
    const byTime = new Map();
    placed.forEach((m) => byTime.set(`${m.time}|${m.text}`, m));
    extra.forEach((m) => byTime.set(`${m.time}|${m.text}`, m));
    const out = Array.from(byTime.values());
    out.sort((a, b) => a.time - b.time || String(a.text).localeCompare(String(b.text)));
    return out;
  }

  function syncTradeOverlay() {
    const O = window.ImpulseTradeOverlay;
    if (!O || !chart || !candleSeries) return;
    const title = $("chart-title") && $("chart-title").textContent;
    O.bind({ chart, series: candleSeries, host: $("chart") });
    O.setState({
      trades: lastTrades,
      symbol: title,
      times: candleTimes,
      tradeId: focusedTradeId,
      risk: bot && bot.settings && bot.settings.risk,
    });
  }

  /** LVL-зоны сигнала + chart_levels из последнего LLM-анализа. */
  let lvlPriceLines = [];
  let lastChartLevels = null; // кэш ответа /llm/logs/latest для текущего символа
  function clearLvlZones() {
    if (!candleSeries) return;
    lvlPriceLines.forEach((pl) => {
      try {
        candleSeries.removePriceLine(pl);
      } catch (_) {
        /* ignore */
      }
    });
    lvlPriceLines = [];
  }
  function _pushPriceLine(price, color, title, dashed) {
    if (!candleSeries || !Number.isFinite(price)) return;
    lvlPriceLines.push(
      candleSeries.createPriceLine({
        price,
        color,
        lineWidth: dashed ? 1 : 2,
        lineStyle: dashed ? 2 : 0,
        axisLabelVisible: true,
        title: title || "",
      })
    );
  }
  function applyLvlZones(symbol) {
    clearLvlZones();
    if (!candleSeries || !bot) return;
    // 1) Классические LVL-зоны HIT-сигнала
    const sig = [...(bot.recent_signals || [])]
      .reverse()
      .find((s) => s.symbol === symbol && (s.lvl_zones || []).length);
    if (sig) {
      (sig.lvl_zones || []).forEach((z) => {
        const zmin = Number(z.zone_min ?? z.min);
        const zmax = Number(z.zone_max ?? z.max);
        const label = (z.label || z.tf || "LVL").toString();
        if (!Number.isFinite(zmin) || !Number.isFinite(zmax)) return;
        _pushPriceLine(zmin, "#3d9cf0", `${label} lo`, true);
        _pushPriceLine(zmax, "#3d9cf0", `${label} hi`, true);
      });
    }
    // 2) Уровни LLM chart_levels (если уже подтянуты для этого символа)
    applyChartLevelsOverlay(lastChartLevels);
  }
  /** Отрисовать levels/zones/entry из ответа модели на LWC. */
  function applyChartLevelsOverlay(levelsPayload) {
    if (!candleSeries || !levelsPayload) return;
    const levels = levelsPayload.levels || [];
    const zones = levelsPayload.zones || [];
    const entry = levelsPayload.entry;
    zones.forEach((z) => {
      const hi = Number(z.price_high);
      const lo = Number(z.price_low);
      const label = (z.label || z.timeframe || "zone").toString();
      if (!Number.isFinite(hi) || !Number.isFinite(lo)) return;
      _pushPriceLine(hi, "#3d9cf0", `${label} hi`, true);
      _pushPriceLine(lo, "#3d9cf0", `${label} lo`, true);
    });
    levels.forEach((lvl) => {
      const price = Number(lvl.price);
      if (!Number.isFinite(price)) return;
      const kind = String(lvl.kind || "").toLowerCase();
      let color = "#f0b90b";
      if (kind === "support" || kind === "range_low") color = "#3d9cf0";
      if (kind === "resistance" || kind === "range_high") color = "#f6465d";
      if (kind === "entry") color = "#0ecb81";
      const dashed = String(lvl.style || "").toLowerCase() === "dashed";
      _pushPriceLine(price, color, (lvl.label || kind || "lvl").toString().slice(0, 24), dashed);
    });
    if (entry && Number.isFinite(Number(entry.price))) {
      const side = String(entry.side || "").toLowerCase();
      const color = side === "short" ? "#f6465d" : "#0ecb81";
      _pushPriceLine(Number(entry.price), color, (entry.label || "Вход").toString().slice(0, 24), false);
    }
  }
  /** Подтянуть последний LLM-лог с chart_levels для символа (неблокирующе). */
  async function fetchChartLevelsForSymbol(symbol) {
    lastChartLevels = null;
    if (!botId || !symbol) return;
    try {
      const res = await api(
        `/api/bots/${botId}/llm/logs/latest?instrument=${encodeURIComponent(symbol)}`
      );
      const logRow = res && res.log;
      if (logRow && logRow.chart_levels) {
        lastChartLevels = logRow.chart_levels;
        applyLvlZones(symbol);
      }
    } catch (_) {
      /* нет логов / не llm_analyst — молча */
    }
  }

  /**
   * Куда ставить окно.
   * Явный focus из URL/сигнала используем, только если этот бар уже в ряде.
   * Чужой timestamp (та же ?focus= осталась от другой пары) в ряд не попадает:
   * setVisibleRange в пустое время растягивал 1–2 свечи на весь экран, а сделка
   * этой пары оставалась за кадром. Тогда центр — вход сделки, если он в ряде.
   */
  function effectiveFocus(symbol, pack, requested) {
    const candles = (pack && pack.candles) || [];
    if (!candles.length) return null;
    const has = (ts) => {
      const t = snapBarTime(ts);
      return t != null && t >= candles[0].time && t <= candles[candles.length - 1].time;
    };
    if (requested && has(requested)) return snapBarTime(requested);
    if (requested == null) return null;
    const want = String(symbol || "").toUpperCase();
    const rows = (lastTrades || []).filter((t) => String(t.symbol || "").toUpperCase() === want);
    const trade = rows.find((t) => t.status === "open") || rows[0];
    const entry = trade ? Number(trade.entry_bar_time || trade.entry_ts) : NaN;
    if (has(entry)) return snapBarTime(entry);
    return null;
  }

  /**
   * Показать свечу сделки.
   * Только logical range по индексам баров, которые реально лежат в серии.
   * setVisibleRange по unix вне серии LWC рисует как две свечи на всю ширину.
   */
  function revealAroundTime(focusTs, markers) {
    if (!chart || !candleTimes.length) return;
    const sec = barSeconds();
    const last = candleTimes[candleTimes.length - 1];
    let center = focusTs != null ? snapBarTime(focusTs) : null;
    if (center == null && markers && markers.length) {
      center = markers[markers.length - 1].time;
    }
    const idx = center != null ? candleTimes.indexOf(center) : -1;
    // Бара нет в серии — шкалу не трогаем. setVisibleRange по чужому unix
    // (focus от другой пары) растягивал 1–2 свечи на всю ширину.
    if (idx < 0) return;
    const onLiveBar = last != null && center != null && Math.abs(center - last) <= sec;
    if (!onLiveBar) return; // историческое окно уже нарезал viewWindow
    try {
      chart.timeScale().scrollToRealTime();
    } catch (_) {
      /* шкала ещё не готова после setData */
    }
  }

  function applyMarkers(symbol, focusTs) {
    if (!candleSeries || !bot) return [];
    const markers = buildTradeMarkers(symbol);
    // Не затираем маркеры индикаторов: мержим через слой
    if (indLayer && indLayer.getActive().length) {
      indLayer.applyHostMarkers();
    } else {
      candleSeries.setMarkers(markers);
    }
    applyLvlZones(symbol);
    // LLM chart_levels — асинхронно, не блокирует отрисовку маркеров
    fetchChartLevelsForSymbol(symbol);
    syncTradeOverlay();
    revealAroundTime(focusTs, markers);
    return markers;
  }

  function fmtPrice(v) {
    const fmt = window.ImpulsePriceFormat;
    if (fmt) return fmt.format(v, priceFmt);
    if (v == null || !Number.isFinite(v)) return "—";
    return Number(v).toFixed(priceFmt.precision || 4);
  }

  function fmtVol(v) {
    if (v == null || !Number.isFinite(v)) return "—";
    if (v >= 1e6) return (v / 1e6).toFixed(2) + "M";
    if (v >= 1e3) return (v / 1e3).toFixed(2) + "K";
    return v.toFixed(2);
  }

  function fmtOhlcTime(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    return d.toLocaleString("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  /** Плашка O/H/L/C/Vol как на главной. */
  function paintTooltip(bar) {
    const el = $("chart-ohlc");
    if (!el || !bar) return;
    const up = bar.close >= bar.open;
    el.classList.toggle("up", up);
    el.classList.toggle("down", !up);
    // Узлы создаём один раз: innerHTML на каждом движении кроссхейра дёргает layout.
    let nodes = el._ohlcNodes;
    if (!nodes) {
      el.innerHTML =
        '<span class="ohlc-time"></span><span>O <b data-k="o"></b></span><span>H <b data-k="h"></b></span><span>L <b data-k="l"></b></span><span>C <b data-k="c"></b></span><span>Vol <b data-k="v"></b></span>';
      nodes = {
        time: el.querySelector(".ohlc-time"),
        o: el.querySelector('[data-k="o"]'),
        h: el.querySelector('[data-k="h"]'),
        l: el.querySelector('[data-k="l"]'),
        c: el.querySelector('[data-k="c"]'),
        v: el.querySelector('[data-k="v"]'),
      };
      el._ohlcNodes = nodes;
    }
    nodes.time.textContent = fmtOhlcTime(bar.time);
    nodes.o.textContent = fmtPrice(bar.open);
    nodes.h.textContent = fmtPrice(bar.high);
    nodes.l.textContent = fmtPrice(bar.low);
    nodes.c.textContent = fmtPrice(bar.close);
    nodes.v.textContent = fmtVol(bar.volume);
  }

  /**
   * Фон-догон Bybit: если ряд уже тот же — только хвост через update.
   * fullPaint — setData в области видимости loadChart (оверлей SL/TP живёт там).
   * После любого изменения ряда заново рисуем SL/TP: update сдвигает шкалу цены,
   * и старые координаты canvas больше не попадают в свечу.
   */
  function paintTailOrFull(pack, src, fullPaint) {
    const candles = (pack && pack.candles) || [];
    const vols = (pack && pack.volumes) || [];
    const redrawLevels = () => {
      syncTradeOverlay();
      requestAnimationFrame(syncTradeOverlay);
    };
    const full = () => {
      if (typeof fullPaint !== "function") return false;
      // false — срез дырявый, setData не было. Хвост чужой серии трогать нельзя.
      return fullPaint(pack, src) !== false;
    };
    // На экране срез ~110 баров, в RAM пачка длиннее. Сравнивать длины нельзя:
    // каждый догон Bybit заново делал setData всего окна.
    if (!candleSeries || candles.length < 2 || candleTimes.length < 2) {
      return full();
    }
    const first = candleTimes[0];
    let idx = -1;
    for (let i = 0; i < candles.length; i++) {
      if (candles[i].time === first) {
        idx = i;
        break;
      }
    }
    if (idx < 0) {
      return full();
    }
    const step = candles[idx + 1] ? candles[idx + 1].time - candles[idx].time : 0;
    for (let i = 0; i < candleTimes.length; i++) {
      const c = candles[idx + i];
      if (!c || c.time !== candleTimes[i]) {
        return full();
      }
      if (i > 0 && step > 0 && c.time - candles[idx + i - 1].time !== step) {
        return full();
      }
    }
    const lastShown = candleTimes[candleTimes.length - 1];
    const touch = [];
    if (candleTimes.length >= 2) touch.push(idx + candleTimes.length - 2);
    touch.push(idx + candleTimes.length - 1);
    // Один новый бар справа дописываем update, без пересборки ряда.
    for (let i = idx + candleTimes.length; i < candles.length; i++) {
      if (candles[i].time <= lastShown) continue;
      if (step > 0 && candles[i].time - candles[i - 1].time !== step) {
        return full();
      }
      touch.push(i);
    }
    touch.forEach((i) => {
      const c = candles[i];
      if (!c) return;
      const isLast = i === candles.length - 1;
      try {
        if (isLast && live && typeof live.toward === "function") live.toward(c);
        else {
          candleSeries.update({
            time: c.time,
            open: c.open,
            high: c.high,
            low: c.low,
            close: c.close,
          });
        }
      } catch (_) { /* ignore */ }
      if (volumeSeries && vols[i]) {
        try { volumeSeries.update(vols[i]); } catch (_) { /* ignore */ }
      }
      if (c.time > candleTimes[candleTimes.length - 1]) candleTimes.push(c.time);
    });
    redrawLevels();
    const meta = $("chart-meta");
    if (meta) {
      const prev = meta.textContent || "";
      const indTail = prev.includes(" · ind ") ? prev.slice(prev.indexOf(" · ind ")) : "";
      meta.textContent = `${pack.count} bars · ${intervalLabel(chartInterval())} · ${src}${indTail}`;
    }
    return true;
  }

  /** Как platform bot-chart: pan влево → GET before=oldest, limit 1440. */
  async function loadMoreHistory() {
    const H = window.ImpulseChartHistory;
    const iv = chartInterval();
    const symbol = $("chart-title") && $("chart-title").textContent;
    if (!symbol || loadingMore || !candleSeries) return;
    let pack = H.get(symbol, iv);
    if (!pack || !pack.candles.length) return;
    if (pack.candles[0].time <= H.historyFloor() && drawnFrom <= 0) return;
    loadingMore = true;
    const inst = symbol;
    try {
      if (drawnFrom <= 0) {
        const oldest = pack.candles[0].time;
        if (oldest <= H.historyFloor()) {
          loadingMore = false;
          return;
        }
        const beforeCount = pack.count;
        pack = await H.fetchBars(symbol, iv, {
          limit: H.LOAD_MORE,
          before: oldest,
          refresh: true,
        });
        const onChart = $("chart-title") && $("chart-title").textContent === inst;
        if (!onChart) {
          loadingMore = false;
          return;
        }
        if (!pack || pack.count <= beforeCount) {
          loadingMore = false;
          return;
        }
        drawnFrom = pack.count - beforeCount;
      }
      const range = chart.timeScale().getVisibleLogicalRange();
      const add = Math.min(H.LOAD_MORE, drawnFrom);
      const nextFrom = drawnFrom - add;
      viewportSuppress += 1;
      candleSeries.setData(pack.candles.slice(nextFrom));
      if (volumeSeries) volumeSeries.setData(pack.volumes.slice(nextFrom));
      candleTimes = pack.candles.slice(nextFrom).map((c) => c.time);
      syncTradeOverlay();
      if (range) {
        const width = Math.max(1, range.to - range.from);
        const baseFrom = Math.max(0, range.from) + add;
        chart.timeScale().setVisibleLogicalRange({ from: baseFrom, to: baseFrom + width });
      }
      drawnFrom = nextFrom;
      historyCount = pack.count;
      const meta = $("chart-meta");
      if (meta) meta.textContent = meta.textContent.replace(/^\d+ bars/, `${pack.count} bars`);
      requestAnimationFrame(() => {
        viewportSuppress = Math.max(0, viewportSuppress - 1);
        loadingMore = false;
      });
    } catch (_) {
      loadingMore = false;
    }
  }

  /**
   * Раздвигаем шкалу: минимум ~0.4% от цены + SL/TP сделки.
   * Иначе LWC схлопывает диапазон, свечи не видны, overlay получает null-координаты.
   */
  function padAutoscale(original) {
    const res = typeof original === "function" ? original() : null;
    let min = res && res.priceRange ? Number(res.priceRange.minValue) : NaN;
    let max = res && res.priceRange ? Number(res.priceRange.maxValue) : NaN;
    const title = $("chart-title") && $("chart-title").textContent;
    const want = String(title || "").toUpperCase();
    (lastTrades || []).forEach((t) => {
      if (String(t.symbol || "").toUpperCase() !== want) return;
      // entry / SL / TP / BE (комиссии) — чтобы линия безубытка не обрезалась шкалой
      const levels =
        window.ImpulseTradeOverlay && window.ImpulseTradeOverlay.levelPrices
          ? window.ImpulseTradeOverlay.levelPrices(t)
          : [t.entry_price, t.sl, t.tp];
      levels.forEach((p) => {
        const n = Number(p);
        if (!Number.isFinite(n) || n <= 0) return;
        if (!Number.isFinite(min) || n < min) min = n;
        if (!Number.isFinite(max) || n > max) max = n;
      });
    });
    if (!Number.isFinite(min) || !Number.isFinite(max)) return res;
    let span = max - min;
    const floor = Math.max(Math.abs(max) * 0.004, 1e-8);
    if (span < floor) {
      const mid = (max + min) / 2;
      min = mid - floor / 2;
      max = mid + floor / 2;
      span = floor;
    }
    const pad = span * 0.12;
    return Object.assign({}, res || {}, {
      priceRange: { minValue: min - pad, maxValue: max + pad },
    });
  }

  /** Визуал как dashboard.js: Bybit-палитра, magnet-crosshair, объём. */
  function ensureChart() {
    if (chart) return;
    chart = LightweightCharts.createChart($("chart"), {
      autoSize: false,
      layout: {
        background: { color: "#0b0e11" },
        textColor: "#848e9c",
        fontSize: 12,
        fontFamily: "IBM Plex Sans, Segoe UI, system-ui, sans-serif",
        // Скрыть логотип TradingView в углу графика (LWC 4.2+ attributionLogo)
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: "#1e2329", style: 0 },
        horzLines: { color: "#1e2329", style: 0 },
      },
      crosshair: {
        mode: LightweightCharts.CrosshairMode.Magnet,
        vertLine: {
          color: "rgba(132, 142, 156, 0.45)",
          width: 1,
          style: LightweightCharts.LineStyle.Dashed,
          labelBackgroundColor: "#2b3139",
        },
        horzLine: {
          color: "rgba(132, 142, 156, 0.45)",
          width: 1,
          style: LightweightCharts.LineStyle.Dashed,
          labelBackgroundColor: "#2b3139",
        },
      },
      rightPriceScale: {
        borderColor: "#2b3139",
        scaleMargins: { top: 0.08, bottom: 0.22 },
        entireTextOnly: false,
      },
      timeScale: {
        borderColor: "#2b3139",
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 8,
        barSpacing: 8,
        minBarSpacing: 3,
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      handleScale: {
        mouseWheel: true,
        pinch: true,
        axisPressedMouseMove: { time: true, price: true },
        axisDoubleClickReset: true,
      },
    });
    candleSeries = chart.addCandlestickSeries({
      upColor: COL_UP,
      downColor: COL_DOWN,
      borderUpColor: COL_UP,
      borderDownColor: COL_DOWN,
      wickUpColor: COL_UP,
      wickDownColor: COL_DOWN,
      borderVisible: true,
      priceLineVisible: true,
      lastValueVisible: true,
      // У дешёвых пар (MAV ~0.0066) сырой autoScale даёт нулевую высоту свечи — чёрный холст.
      autoscaleInfoProvider: (original) => padAutoscale(original),
    });
    volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.82, bottom: 0 },
    });
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (viewportSuppress > 0 || !range || loadingMore || range.from >= 2) return;
      void loadMoreHistory();
    });
    chart.subscribeCrosshairMove((param) => {
      if (!param || !param.time || !param.seriesData) {
        if (lastOhlc) paintTooltip(lastOhlc);
        return;
      }
      const c = param.seriesData.get(candleSeries);
      if (!c) {
        if (lastOhlc) paintTooltip(lastOhlc);
        return;
      }
      const v = param.seriesData.get(volumeSeries);
      paintTooltip({
        time: typeof param.time === "number" ? param.time : c.time,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
        volume: v && v.value != null ? v.value : undefined,
      });
    });
    new ResizeObserver(() => {
      const el = $("chart");
      chart.applyOptions({
        width: el.clientWidth,
        height: el.clientHeight || 480,
      });
      const O = window.ImpulseTradeOverlay;
      if (O && O.paint) O.paint();
    }).observe($("chart"));

    // OsEngine-модалка + TV SMC поверх свечей бота
    if (window.ImpulseChartIndicators && !indLayer) {
      indLayer = window.ImpulseChartIndicators.create({
        chart,
        getCandleSeries: () => candleSeries,
        getChartEl: () => $("chart"),
        storageKey: `impulse_bot_indicators_${botId}`,
        getExtraMarkers: () => {
          const title = $("chart-title") && $("chart-title").textContent;
          return title ? buildTradeMarkers(title) : [];
        },
        onStatus: (st) => {
          const meta = $("chart-meta");
          if (meta) meta.textContent = `${meta.textContent.split(" · ind")[0]} · ${st}`;
        },
      });
    }
    // Вертикальные объёмы стакана у прайс-оси + viewport → привязка середины стакана
    if (window.ImpulseBookChartVolume) {
      window.ImpulseBookChartVolume.bind({
        chart,
        series: candleSeries,
        host: $("chart"),
        getLastPrice: () => (lastOhlc && Number(lastOhlc.close)) || 0,
      });
    }
  }

  async function loadChart(symbol, focusTs) {
    ensureChart();
    // null — клик по списку пар, старый ?focus= сбрасываем.
    // undefined сюда не приходит: ТФ передаёт chartFocusTs явно.
    if (focusTs === null) chartFocusTs = null;
    else if (focusTs != null) chartFocusTs = focusTs;
    $("chart-title").textContent = symbol;
    if (liveBook) liveBook.subscribe(symbol);

    const H = window.ImpulseChartHistory;
    const gen = H.nextGen();
    const iv = chartInterval();
    let t0 = performance.now();
    const requested = chartFocusTs;
    writeChartDeepLink(symbol, requested);

    // Формат цены не держит первый кадр: из кэша сразу, с Bybit — когда придёт.
    const PF = window.ImpulsePriceFormat;
    if (PF) {
      const known = typeof PF.peek === "function" ? PF.peek(symbol) : null;
      if (known) {
        priceFmt = known;
        if (liveBook && typeof liveBook.reprice === "function") liveBook.reprice();
      } else {
        // Чужой tickSize прошлой пары схлопывает дешёвые свечи. Мелкий шаг до ответа Bybit.
        priceFmt = { precision: 6, minMove: 0.000001 };
        PF.load(symbol)
          .then((fmt) => {
            if (!H.isCurrent(gen)) return;
            priceFmt = fmt;
            PF.apply(candleSeries, fmt);
            if (lastOhlc) paintTooltip(lastOhlc);
            if (liveBook && typeof liveBook.reprice === "function") liveBook.reprice();
            if (window.ImpulseBookChartVolume && window.ImpulseBookChartVolume.publishViewport) {
              window.ImpulseBookChartVolume.publishViewport();
            }
          })
          .catch(() => {});
      }
      PF.apply(candleSeries, priceFmt);
    }

    const paintViewport = (pack, src) => {
      // Чужой focus не в ряде — центр на входе сделки этой пары, не на пустом времени.
      const focus = effectiveFocus(symbol, pack, requested);
      if (focus) {
        chartFocusTs = focus;
        // URL больше не держит чужой timestamp — F5 откроет бар сделки, а не пустоту.
        if (focus !== requested) writeChartDeepLink(symbol, focus);
      }
      const w = H.viewWindow(pack, focus);
      const slice = pack.candles.slice(w.from, w.to);
      // Дырявый срез не рисуем. Иначе клик показывает разрывы, а через 1–2 с
      // цельный ответ Bybit делает второй setData и график «становится нормальным».
      if (candlesHaveGap(slice)) {
        // Пустой кадр, не рваный. suppress — чтобы setData([]) не запустил догрузку 1440.
        viewportSuppress += 1;
        candleSeries.setData([]);
        if (volumeSeries) volumeSeries.setData([]);
        candleTimes = [];
        setTimeout(() => {
          viewportSuppress = Math.max(0, viewportSuppress - 1);
        }, 700);
        const meta = $("chart-meta");
        if (meta) meta.textContent = `${intervalLabel(iv)} · добор`;
        return false;
      }
      drawnFrom = w.from;
      historyCount = pack.count;
      candleTimes = slice.map((c) => c.time);
      viewportSuppress += 1;
      loadingMore = true;
      candleSeries.setData(slice);
      if (volumeSeries) volumeSeries.setData(pack.volumes.slice(w.from, w.to));
      try {
        chart.timeScale().setVisibleLogicalRange({
          from: 0,
          to: Math.max(0, w.to - w.from - 1),
        });
      } catch (_) { /* ignore */ }
      loadingMore = false;
      // Левый край среза — logical from=0. Если отпустить suppress сразу,
      // подписка решит, что пользователь упёрся влево, и скачает ещё 1440 баров.
      setTimeout(() => {
        viewportSuppress = Math.max(0, viewportSuppress - 1);
      }, 700);
      lastOhlc = pack.last;
      if (lastOhlc) paintTooltip(lastOhlc);
      const markers = applyMarkers(symbol, focus);
      const ms = Math.round(performance.now() - t0);
      $("chart-meta").textContent = `${historyCount} bars · ${intervalLabel(iv)} · ${src} ${ms}ms · markers ${
        markers ? markers.length : 0
      }`;
      if (window.ImpulseBookChartVolume && window.ImpulseBookChartVolume.publishViewport) {
        requestAnimationFrame(() => window.ImpulseBookChartVolume.publishViewport());
      }
      return true;
    };

    alignChartToTrades = async () => {
      if (!H.isCurrent(gen)) return;
      let pack = H.get(symbol, iv);
      if (!pack || !pack.count) return;
      // Список сделок часто приходит после первого кадра — добираем левый контекст здесь.
      pack = await withContext(pack);
      if (!H.isCurrent(gen) || !pack) return;
      t0 = performance.now();
      paintViewport(pack, "cache");
    };

    // Вход у левого края быстрого ряда (140 баров). Без левого контекста сделка
    // прилипает к границе. Одна короткая догрузка, не пачка 1440.
    const withContext = async (pack) => {
      if (!pack || !pack.candles || pack.candles.length < 2) return pack;
      let cur = pack;
      const target = snapBarTime(requested);
      // Клик по позиции: вход может быть левее быстрого хвоста (140 баров).
      // Иначе окно остаётся на «сейчас», а SL/TP рисуются точкой у левого края.
      let guard = 0;
      while (
        target &&
        cur.candles.length &&
        cur.candles[0].time > target &&
        cur.candles[0].time > H.historyFloor() &&
        guard < 3
      ) {
        let more = null;
        try {
          more = await H.fetchBars(symbol, iv, {
            limit: 240,
            before: cur.candles[0].time,
            refresh: true,
            signal,
          });
        } catch (_) {
          break;
        }
        if (!H.isCurrent(gen) || !more || more.count <= cur.count) break;
        cur = more;
        guard += 1;
      }
      const focus = effectiveFocus(symbol, cur, requested);
      if (!focus) return cur;
      const i = cur.candles.findIndex((c) => c.time >= focus);
      if (i < 0 || i >= 70 || cur.candles[0].time <= H.historyFloor()) return cur;
      try {
        const more = await H.fetchBars(symbol, iv, {
          limit: 80,
          before: cur.candles[0].time,
          refresh: true,
          signal,
        });
        if (!H.isCurrent(gen)) return cur;
        return more && more.count > cur.count ? more : cur;
      } catch (_) {
        return cur;
      }
    };

    const hit = H.get(symbol, iv);
    const scheduleInd = () => {
      if (!indLayer) return;
      const run = () => indLayer.reload(symbol, iv).catch(() => {});
      if (window.requestIdleCallback) window.requestIdleCallback(run, { timeout: 800 });
      else setTimeout(run, 0);
    };
    // RAM уже есть — свечи в этом же кадре, без ожидания диска и Bybit.
    if (hit && hit.count) {
      // true — ряд уже цельный, свечи в этом же кадре. false — дыры, ждём один добор.
      if (paintViewport(hit, "cache")) {
        live.subscribe(symbol, iv);
        scheduleInd();
      }
    } else {
      $("chart-meta").textContent = "loading…";
    }

    if (chartAbort) chartAbort.abort();
    chartAbort = new AbortController();
    const signal = chartAbort.signal;

    try {
      let pack = hit;
      if (!pack || !pack.count) {
        pack = await H.fetchBars(symbol, iv, { limit: H.FAST_LIMIT, refresh: false, signal });
        if (!H.isCurrent(gen)) return;
        if (pack && pack.count && paintViewport(pack, "disk")) {
          live.subscribe(symbol, iv);
          scheduleInd();
        }
      }
      // Левый контекст сделки — после первого кадра. Клик по списку его не ждёт.
      const focusBar = snapBarTime(requested);
      const needContext =
        focusBar && pack && pack.candles && pack.candles.length && pack.candles[0].time > focusBar;
      if (needContext) {
        const wider = await withContext(pack);
        if (!H.isCurrent(gen)) return;
        if (wider && wider.count > pack.count) {
          t0 = performance.now();
          paintViewport(wider, "disk");
        }
        pack = wider || pack;
      }
      const pullLive = async () => {
        const p = await H.fetchBars(symbol, iv, { limit: H.FAST_LIMIT, refresh: true, signal });
        if (!H.isCurrent(gen) || !p || !p.count) return;
        // Подписка только после кадра этой пары. Иначе тики нового символа
        // пишутся в серию предыдущего, пока добор ещё в пути.
        if (paintTailOrFull(p, "bybit", paintViewport)) {
          live.subscribe(symbol, iv);
          scheduleInd();
        }
      };
      if (!pack || !pack.count) await pullLive();
      else void pullLive().catch((e) => {
        if (e && e.name === "AbortError") return;
      });
    } catch (e) {
      if (e && e.name === "AbortError") return;
      if (!hit) throw e;
    }

    requestAnimationFrame(() => {
      const el = $("chart");
      if (chart && el) {
        chart.applyOptions({
          width: el.clientWidth,
          height: el.clientHeight || 480,
        });
      }
      const O = window.ImpulseTradeOverlay;
      if (O && O.paint) O.paint();
    });

    try {
      localStorage.setItem(`impulse_bot_chart_tf_${botId}`, iv);
    } catch (_) {
      /* ignore */
    }
    window.__chartPainted = true;
    if (bot && window.ImpulseChartHistory && window.ImpulseChartHistory.warmList) {
      window.ImpulseChartHistory.warmList(bot.scanned_symbols || [], iv);
    }
    if (bot && window.ImpulseChartHistory) {
      window.ImpulseChartHistory.prefetchNeighbors(symbol, bot.scanned_symbols || [], iv);
    }
  }

  function markSymbolActive(symbol) {
    if (symbol) uiSelected = String(symbol).toUpperCase();
    const root = $("symbols");
    if (!root) return;
    const cur = uiSelected;
    root.querySelectorAll(".sym").forEach((el) => {
      el.classList.toggle("active", String(el.dataset.sym || "").toUpperCase() === cur);
    });
  }

  async function selectSymbol(symbol, focusTs, tradeId) {
    const want = String(symbol || "").toUpperCase();
    const gen = ++selectGen;
    // Список пар вызывает selectSymbol(sym) без id — не держим чужую сделку.
    focusedTradeId = tradeId || null;
    if (bot) bot.selected_symbol = want;
    markSymbolActive(want);
    // На мобилке после выбора пары сразу открываем график (не оставляем на вкладке «Пары»).
    setMobilePane("chart");
    // Клик по списку без времени сигнала не должен тащить ?focus= предыдущей пары.
    const hasFocus = focusTs != null && Number.isFinite(Number(focusTs)) && Number(focusTs) > 0;
    const focus = hasFocus ? Math.floor(Number(focusTs)) : null;
    writeChartDeepLink(want, focus);
    loadChart(want, focus).catch((e) => alert(e.message));
    const H = window.ImpulseChartHistory;
    if (H && bot) H.prefetchNeighbors(want, bot.scanned_symbols || [], chartInterval());
    try {
      const next = await api(`/api/bots/${botId}/select-symbol`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol: want }),
      });
      if (gen !== selectGen) return;
      if (uiSelected) next.selected_symbol = uiSelected;
      bot = next;
      fillHeader(bot);
      renderSignals(bot);
      markSymbolActive(uiSelected);
    } catch (e) {
      if (gen === selectGen) alert(e.message);
    }
  }

  /**
   * Мобильные вкладки Пары|График|Стакан|Сигналы (≤1100px).
   * body.bot-m-mode + data-mobile-pane на .bot-layout.
   */
  function setMobilePane(pane) {
    const layout = $("bot-layout");
    const tabs = $("bot-mobile-tabs");
    if (!layout) return;
    const want = ["pairs", "chart", "book", "signals"].includes(pane) ? pane : "chart";
    layout.dataset.mobilePane = want;
    if (tabs) {
      tabs.querySelectorAll(".bot-m-tab").forEach((btn) => {
        const on = btn.getAttribute("data-pane") === want;
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-pressed", on ? "true" : "false");
      });
    }
    // После показа панели, скрытой display:none, пересчитать размеры
    requestAnimationFrame(() => {
      try {
        if (want === "chart" && chart && typeof chart.applyOptions === "function") {
          const host = $("chart");
          if (host) {
            chart.applyOptions({
              width: host.clientWidth,
              height: Math.max(120, host.clientHeight),
            });
          }
        }
        // Стакан: пересобрать DOM под новую ширину (был 168px в ms-full)
        if (want === "book" && liveBook && typeof liveBook.reprice === "function") {
          liveBook.reprice();
        }
        window.dispatchEvent(new Event("resize"));
      } catch (_) {
        /* ignore */
      }
    });
  }

  function syncMobileMode() {
    const mql = window.matchMedia("(max-width: 1100px)");
    const on = !!mql.matches;
    document.body.classList.toggle("bot-m-mode", on);
    const tabs = $("bot-mobile-tabs");
    if (tabs) {
      if (on) tabs.removeAttribute("hidden");
      else tabs.setAttribute("hidden", "");
    }
    if (on) {
      const cur = ($("bot-layout") && $("bot-layout").dataset.mobilePane) || "chart";
      setMobilePane(cur);
    } else if ($("bot-layout")) {
      // Десктоп: все колонки видны, data-атрибут не мешает
      $("bot-layout").dataset.mobilePane = "chart";
    }
  }

  function wireMobileTabs() {
    const tabs = $("bot-mobile-tabs");
    if (tabs) {
      tabs.addEventListener("click", (ev) => {
        const btn = ev.target && ev.target.closest && ev.target.closest(".bot-m-tab");
        if (!btn) return;
        setMobilePane(btn.getAttribute("data-pane") || "chart");
      });
    }
    syncMobileMode();
    const mql = window.matchMedia("(max-width: 1100px)");
    if (mql.addEventListener) mql.addEventListener("change", syncMobileMode);
    else if (mql.addListener) mql.addListener(syncMobileMode);
  }

  // Лог скана вынесен на /bots/{id}/log — здесь только события/позиции и лёгкий poll статуса.
  async function pollStatus() {
    try {
      const data = await api(`/api/bots/${botId}/log?after=${logCursor}&limit=1`);
      if (typeof data.next === "number") logCursor = Math.max(logCursor, data.next);
      // Круг / пар·с в шапке — те же метрики, что на странице лога.
      if (data.round_stats) paintVitals(data.round_stats);
      if (data.status) syncRunControls(data.status);
      // HIT в хвосте → обновить сигналы/маркеры
      if (data.items && data.items.some((x) => x.level === "hit")) {
        const snap = await api(`/api/bots/${botId}`);
        if (uiSelected) snap.selected_symbol = uiSelected;
        bot = snap;
        fillHeader(bot);
        renderSignals(bot);
        markSymbolActive(uiSelected || bot.selected_symbol);
        if (bot.selected_symbol && candleSeries) {
          applyMarkers(bot.selected_symbol, null);
        }
      } else if (data.status && bot && data.status !== bot.status) {
        bot = await api(`/api/bots/${botId}`);
        fillHeader(bot);
      }
    } catch (_) {
      /* ignore */
    }
  }

  function startLogPolling() {
    if (logTimer) return;
    pollStatus();
    logTimer = setInterval(pollStatus, 1500);
    refreshPositions();
    setInterval(refreshPositions, 5000);
    setInterval(pollEvents, 1200);
  }

  async function refreshBot() {
    const link = chartDeepLink();
    // Символ уже в URL — свечи не ждут карточку бота и тикеры Bybit.
    if (link.symbol) {
      uiSelected = link.symbol;
      loadChart(link.symbol, link.focus).catch((e) => alert(e.message));
    }
    bot = await api(`/api/bots/${botId}`);
    // Карточка сделки: ?symbol=&focus= имеют приоритет над selected_symbol бота.
    if (link.symbol) {
      uiSelected = link.symbol;
      bot.selected_symbol = link.symbol;
    }
    if (!uiSelected && bot.selected_symbol) uiSelected = bot.selected_symbol;
    fillHeader(bot);
    renderSignals(bot);
    renderSymbols(bot);
    if (!link.symbol && bot.selected_symbol) {
      await loadChart(bot.selected_symbol, link.focus);
    }
    // Цены сайдбара после кадра. top=0 ходит на Bybit за все пары и не должен
    // стоять впереди свечей.
    refreshTickers().catch(() => {});
    refreshPositions().catch(() => {});
  }

  async function doRefreshUniverse() {
    bot = await api(`/api/bots/${botId}/refresh-universe`, { method: "POST" });
    fillHeader(bot);
    renderSymbols(bot);
    await refreshTickers();
    if (bot.selected_symbol) await loadChart(bot.selected_symbol);
  }
  $("btn-universe").onclick = async () => {
    try {
      await doRefreshUniverse();
    } catch (e) {
      alert(e.message);
    }
  };
  if ($("btn-universe-more")) {
    $("btn-universe-more").onclick = async () => {
      try {
        await doRefreshUniverse();
      } catch (e) {
        alert(e.message);
      }
    };
  }

  // Фильтр + Обновить — как на главной (/)
  $("sym-filter").oninput = () => {
    if (bot) renderSymbols(bot);
  };
  $("btn-refresh-tickers").onclick = () => {
    refreshTickers().catch((e) => alert(e.message));
  };

  // Ручная покупка / продажа — панель hidden, пока не нажмут «Сделка» у индикаторов
  function bindManualTradeToggle() {
    const btn = $("btn-toggle-mt");
    const section = $("sec-manual-trade");
    if (!btn || !section) return;
    const apply = (open) => {
      if (open) section.removeAttribute("hidden");
      else section.setAttribute("hidden", "");
      btn.setAttribute("aria-expanded", open ? "true" : "false");
      btn.classList.toggle("is-on", open);
    };
    apply(false);
    btn.onclick = () => apply(section.hasAttribute("hidden"));
  }
  bindManualTradeToggle();
  if ($("btn-mt-buy")) $("btn-mt-buy").onclick = () => manualTrade("buy");
  if ($("btn-mt-sell")) $("btn-mt-sell").onclick = () => manualTrade("sell");

  async function doScanOnce() {
    const out = await api(`/api/bots/${botId}/scan-once`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    bot = out.bot;
    fillHeader(bot);
    renderSignals(bot);
    if (bot.selected_symbol) await loadChart(bot.selected_symbol);
    await pollStatus();
  }
  $("btn-scan").onclick = async () => {
    try {
      await doScanOnce();
    } catch (e) {
      alert(e.message);
    }
  };
  if ($("btn-scan-more")) {
    $("btn-scan-more").onclick = async () => {
      try {
        await doScanOnce();
      } catch (e) {
        alert(e.message);
      }
    };
  }

  // Start: поднимает фоновый scanner (раньше только status=running).
  $("btn-start").onclick = async () => {
    try {
      bot = await api(`/api/bots/${botId}/start`, { method: "POST" });
      fillHeader(bot);
      renderSymbols(bot);
      await pollStatus();
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-stop").onclick = async () => {
    try {
      bot = await api(`/api/bots/${botId}/stop`, { method: "POST" });
      fillHeader(bot);
      await pollStatus();
    } catch (e) {
      alert(e.message);
    }
  };

  // Смена ТФ графика → перезагрузка свечей + маркеры (скан бота не трогаем)
  $("chart-tf").onchange = () => {
    const sym = bot && bot.selected_symbol;
    if (!sym) return;
    loadChart(sym, chartFocusTs).catch((e) => alert(e.message));
  };

  const btnInd = $("btn-ind");
  if (btnInd) {
    btnInd.onclick = () => {
      ensureChart();
      if (indLayer) indLayer.openModal();
    };
  }

  window.addEventListener("beforeunload", () => {
    live.unsubscribe();
    if (liveBook) liveBook.unsubscribe();
    if (logTimer) clearInterval(logTimer);
  });

  // Восстановить последний ТФ графика для этого бота (только WS-совместимые)
  try {
    const savedTf = localStorage.getItem(`impulse_bot_chart_tf_${botId}`);
    if (savedTf && !/^\d+s$/i.test(savedTf)) {
      const opt = [...$("chart-tf").options].find((o) => o.value === savedTf);
      if (opt) $("chart-tf").value = savedTf;
    } else if (savedTf && /^\d+s$/i.test(savedTf)) {
      localStorage.setItem(`impulse_bot_chart_tf_${botId}`, "1");
      $("chart-tf").value = "1";
    }
  } catch (_) {
    /* ignore */
  }

  // Шестерёнка на тулбаре: вкл/выкл линии BE (общий localStorage с главной).
  if (window.ImpulseTradeOverlay && window.ImpulseTradeOverlay.wireDisplaySettings) {
    window.ImpulseTradeOverlay.wireDisplaySettings();
  }

  // Мобильные вкладки до первой загрузки — чтобы layout не мигал стопкой
  wireMobileTabs();

  refreshBot()
    .then(() => startLogPolling())
    .catch((err) => alert(err.message));
})();
