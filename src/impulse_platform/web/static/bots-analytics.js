/**
 * Аналитика ботов — /bots/analytics.
 * Тянет /api/bots/analytics?hours=&interval= и рисует два Chart.js на бота:
 * winrate по бакетам и реализованный баланс (депозит + накопленный PnL).
 */
(function () {
  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  let hours = Number(params.get("hours") || 24);
  let interval = params.get("interval") ? Number(params.get("interval")) : 0;
  /** @type {import('chart.js').Chart[]} */
  const charts = [];

  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }

  function fmtPnl(v) {
    const n = Number(v || 0);
    const sign = n > 0 ? "+" : "";
    return sign + n.toFixed(2) + " USDT";
  }

  /** Баланс без знака «+»: это уровень, а не дельта. */
  function fmtBal(v) {
    return Number(v || 0).toFixed(2) + " USDT";
  }

  /** Комиссия — всегда расход: показываем со знаком минус. */
  function fmtFee(v) {
    return "−" + Math.abs(Number(v || 0)).toFixed(2) + " USDT";
  }

  /** Средний выигрыш/проигрыш со знаком; null → «—». */
  function fmtSigned(v, digits = 3) {
    if (v === null || typeof v === "undefined") return "—";
    const n = Number(v);
    return (n > 0 ? "+" : "") + n.toFixed(digits);
  }

  function fmtNum(v, digits = 2) {
    return v === null || typeof v === "undefined" ? "—" : Number(v).toFixed(digits);
  }

  /**
   * Бейдж качества сделок: avg win/loss, R:R, profit factor и порог
   * безубыточного winrate. Показывает, почему winrate>50% не равен плюсу:
   * PF<1 или фактический WR ниже порога → минус. Ждёт поля из API.
   */
  function metricsBadge(m) {
    const fields = m || {};
    const pf = fields.profit_factor;
    const pfCls = pf === null || typeof pf === "undefined" ? "" : pf >= 1 ? "met-good" : "met-bad";
    const beWr =
      fields.breakeven_winrate === null || typeof fields.breakeven_winrate === "undefined"
        ? "—"
        : Number(fields.breakeven_winrate).toFixed(1) + "%";
    return `
      <span class="analytics-badge analytics-metrics" title="Все значения — с учётом комиссии (taker ×2)">
        Net avg <span class="wr-w">${fmtSigned(fields.avg_win)}</span> /
        <span class="wr-l">${fmtSigned(fields.avg_loss)}</span>
        · R:R <strong>${fmtNum(fields.rr)}</strong>
        · PF <strong class="${pfCls}">${fmtNum(pf)}</strong>
        · нужен WR ≥ <strong>${beWr}</strong>
      </span>`;
  }

  function syncUrl() {
    const q = new URLSearchParams();
    q.set("hours", String(hours));
    if (interval) q.set("interval", String(interval));
    history.replaceState(null, "", `/bots/analytics?${q}`);
  }

  function fillSelect(el, presets, selected) {
    el.innerHTML = Object.entries(presets)
      .map(
        ([k, label]) =>
          `<option value="${k}" ${Number(k) === Number(selected) ? "selected" : ""}>${esc(label)}</option>`
      )
      .join("");
  }

  /** Плагин подписей wN/lN у точек (как на platform). */
  const wlPointLabelsPlugin = {
    id: "wlPointLabels",
    afterDatasetsDraw(chart) {
      const ctx = chart.ctx;
      chart.data.datasets.forEach((dataset, datasetIndex) => {
        const meta = chart.getDatasetMeta(datasetIndex);
        if (!meta || meta.hidden) return;
        meta.data.forEach((el, i) => {
          const v = dataset.data[i];
          if (v === null || typeof v === "undefined") return;
          const w = (dataset.bucketWins && dataset.bucketWins[i]) || 0;
          const l = (dataset.bucketLosses && dataset.bucketLosses[i]) || 0;
          if (w + l === 0) return;
          const pos = el.getProps(["x", "y"], true);
          ctx.save();
          ctx.font = "bold 9px ui-sans-serif, system-ui, sans-serif";
          ctx.fillStyle = dataset.borderColor || "rgb(161,161,170)";
          ctx.textAlign = "center";
          ctx.textBaseline = "bottom";
          ctx.fillText("w" + w + "/l" + l, pos.x, pos.y - 7);
          ctx.restore();
        });
      });
    },
  };

  function destroyCharts() {
    while (charts.length) {
      const c = charts.pop();
      try {
        c.destroy();
      } catch (_) {
        /* ignore */
      }
    }
  }

  function renderChart(canvas, labels, series) {
    const grid = "rgba(82, 82, 91, 0.45)";
    const text = "rgb(161, 161, 170)";
    const chart = new Chart(canvas.getContext("2d"), {
      type: "line",
      data: {
        labels,
        datasets: [
          {
            label: "Winrate",
            data: series.values,
            bucketWins: series.bucket_wins,
            bucketLosses: series.bucket_losses,
            spanGaps: true,
            borderColor: "rgb(244, 244, 245)",
            backgroundColor: "rgba(244, 244, 245, 0.08)",
            borderWidth: 2,
            tension: 0.35,
            fill: false,
            pointRadius: 3,
            pointHoverRadius: 5,
            pointBackgroundColor: "rgb(244, 244, 245)",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        layout: { padding: { top: 14, bottom: 10 } },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label(ctx) {
                const idx = ctx.dataIndex;
                const wins = ctx.dataset.bucketWins[idx] ?? 0;
                const losses = ctx.dataset.bucketLosses[idx] ?? 0;
                const total = wins + losses;
                const v = ctx.parsed.y;
                if (total === 0 || v === null || typeof v === "undefined") {
                  return "Winrate: нет данных";
                }
                return `Winrate: ${v}% (W ${wins} / L ${losses})`;
              },
            },
          },
        },
        scales: {
          x: {
            ticks: {
              color: text,
              maxRotation: 45,
              minRotation: 45,
              autoSkip: true,
              autoSkipPadding: 4,
              maxTicksLimit: Math.min(Math.max(labels.length, 12), 48),
              font: { size: 10 },
            },
            grid: { color: grid },
          },
          y: {
            min: 0,
            max: 100,
            ticks: {
              color: text,
              callback(value) {
                return value + "%";
              },
            },
            grid: {
              color(ctx) {
                const v = ctx.tick.value;
                if (v === 0 || (typeof v === "number" && Math.abs(v) < 1e-9)) {
                  return "rgba(244, 244, 245, 0.35)";
                }
                return grid;
              },
            },
          },
        },
      },
      plugins: [wlPointLabelsPlugin],
    });
    charts.push(chart);
  }

  /**
   * Кривая баланса. tension=0: прямые отрезки, без сглаживания,
   * которое рисует баланс выше или ниже фактических точек.
   * На длинной шкале точки не рисуем — меньше работы canvas, hover остаётся.
   */
  function renderBalanceChart(canvas, labels, series) {
    const grid = "rgba(82, 82, 91, 0.45)";
    const text = "rgb(161, 161, 170)";
    const open = Number(series.balance_open || 0);
    const close = Number(series.balance_close || 0);
    const up = close + 1e-9 >= open;
    const stroke = up ? "rgb(52, 211, 153)" : "rgb(251, 113, 133)";
    const fill = up ? "rgba(52, 211, 153, 0.16)" : "rgba(251, 113, 133, 0.16)";
    const dense = labels.length > 90;
    const chart = new Chart(canvas.getContext("2d"), {
      type: "line",
      data: {
        labels,
        datasets: [
          {
            label: "Баланс",
            data: series.balance || [],
            borderColor: stroke,
            backgroundColor: fill,
            borderWidth: 2,
            tension: 0,
            fill: true,
            pointRadius: dense ? 0 : 2,
            pointHoverRadius: 4,
            pointHitRadius: 8,
            pointBackgroundColor: stroke,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        layout: { padding: { top: 8, bottom: 4 } },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label(ctx) {
                const y = ctx.parsed.y;
                if (y === null || typeof y === "undefined") return "Баланс: нет данных";
                const delta = y - open;
                const sign = delta > 0 ? "+" : "";
                return `Баланс: ${y.toFixed(2)} USDT (${sign}${delta.toFixed(2)} от начала периода)`;
              },
            },
          },
        },
        scales: {
          x: {
            ticks: {
              color: text,
              maxRotation: 45,
              minRotation: 45,
              autoSkip: true,
              autoSkipPadding: 4,
              maxTicksLimit: Math.min(Math.max(labels.length, 12), 48),
              font: { size: 10 },
            },
            grid: { color: grid },
          },
          y: {
            grace: "8%",
            ticks: {
              color: text,
              maxTicksLimit: 6,
              callback(value) {
                return Number(value).toFixed(2);
              },
            },
            grid: { color: grid },
          },
        },
      },
    });
    charts.push(chart);
  }

  function paint(data) {
    fillSelect($("f-hours"), data.period_presets, data.hours);
    fillSelect($("f-interval"), data.interval_presets, data.interval);
    hours = data.hours;
    interval = data.interval;
    syncUrl();

    const best = data.best_bot_in_interval;
    const bestEl = $("best-bot");
    if (best) {
      bestEl.hidden = false;
      bestEl.innerHTML = `
        <div class="analytics-best-head">
          <span class="analytics-best-label">Лучший бот за интервал</span>
          <span class="muted">(${esc(best.interval_label)}: ${esc(best.bucket_from)}–${esc(best.bucket_to)})</span>
          <a class="link-pairs" href="/bots/${esc(best.bot_id)}/analytics/pairs?hours=${hours}&interval=${interval}">Аналитика пар →</a>
        </div>
        <div class="analytics-best-body">
          <strong>${esc(best.name)}</strong>
          <span>Winrate <span class="wr-good">${Number(best.winrate).toFixed(2)}%</span>
            W <span class="wr-w">${best.wins}</span> / L <span class="wr-l">${best.losses}</span>
            · ${esc(fmtPnl(best.pnl_usdt))}
          </span>
        </div>
        <p class="hint">Минимум ${best.min_trades} сделок win/loss в этом интервале.</p>
      `;
    } else {
      bestEl.hidden = false;
      bestEl.className = "analytics-best muted";
      bestEl.textContent = "Нет бота с достаточным числом сделок в текущем интервале.";
    }

    const overall = $("overall");
    if (data.overall_wins + data.overall_losses > 0) {
      overall.hidden = false;
      const wr =
        data.overall_winrate != null ? Number(data.overall_winrate).toFixed(2) + "%" : "нет данных";
      const grossWr =
        data.overall_gross_winrate != null
          ? Number(data.overall_gross_winrate).toFixed(2) + "%"
          : null;
      const wrNote = grossWr && grossWr !== wr ? ` <span class="muted">(gross ${grossWr})</span>` : "";
      overall.innerHTML = `
        <span class="analytics-badge">
          Все боты (нетто): <strong>${wr}</strong>${wrNote}
          W <span class="wr-w">${data.overall_wins}</span> / L <span class="wr-l">${data.overall_losses}</span>
          · ${esc(fmtPnl(data.overall_pnl_usdt))}
          · комиссия ${esc(fmtFee(data.overall_fee_usdt))}
        </span>
        ${metricsBadge(data.overall_metrics)}
      `;
    } else {
      overall.hidden = true;
    }

    destroyCharts();
    const root = $("charts");
    root.innerHTML = "";
    const seriesList = data.chart_series || [];
    if (!seriesList.length) {
      $("empty").hidden = false;
    } else {
      $("empty").hidden = true;
      seriesList.forEach((series) => {
        const card = document.createElement("section");
        card.className = "panel analytics-chart-card";
        const wr =
          series.winrate != null ? Number(series.winrate).toFixed(2) + "%" : "нет данных";
        const grossWr =
          series.gross_winrate != null ? Number(series.gross_winrate).toFixed(2) + "%" : null;
        const wrNote = grossWr && grossWr !== wr ? ` <span class="muted">(gross ${grossWr})</span>` : "";
        card.innerHTML = `
          <div class="analytics-chart-head">
            <h2>${esc(series.name)}</h2>
            <a class="link-pairs" href="/bots/${esc(series.bot_id)}/analytics/pairs?hours=${hours}&interval=${interval}">Аналитика пар →</a>
          </div>
          <div class="analytics-chart-meta">
            <span class="analytics-badge">
              Winrate (нетто) <strong>${wr}</strong>${wrNote}
              W <span class="wr-w">${series.wins}</span> / L <span class="wr-l">${series.losses}</span>
              · ${esc(fmtPnl(series.pnl_usdt))}
              · комиссия ${esc(fmtFee(series.fee_usdt))}
            </span>
            <span class="analytics-badge">
              Баланс <strong>${esc(fmtBal(series.balance_open))} → ${esc(fmtBal(series.balance_close))}</strong>
              · ${esc(fmtPnl((Number(series.balance_close) || 0) - (Number(series.balance_open) || 0)))}
            </span>
            ${metricsBadge(series)}
          </div>
          <div class="analytics-chart-block">
            <p class="analytics-chart-kicker">Winrate</p>
            <div class="analytics-chart-row">
              <div class="analytics-yaxis" aria-hidden="true">
                <span class="wr-good">Winrate<br>100%</span>
                <span>0%</span>
              </div>
              <div class="analytics-canvas-wrap">
                <canvas id="bot-chart-${esc(series.bot_id)}" aria-label="График winrate ${esc(series.name)}"></canvas>
              </div>
            </div>
          </div>
          <div class="analytics-chart-block">
            <p class="analytics-chart-kicker">Баланс, USDT</p>
            <div class="analytics-canvas-wrap analytics-canvas-balance">
              <canvas id="bot-balance-${esc(series.bot_id)}" aria-label="График баланса ${esc(series.name)}"></canvas>
            </div>
            <p class="analytics-balance-note">Стартовый депозит плюс реализованный PnL закрытых сделок за вычетом комиссии (taker ×2). Открытые позиции сюда не входят.</p>
          </div>
        `;
        root.appendChild(card);
        const labels = data.chart_labels || [];
        const winCanvas = card.querySelector("canvas[id^='bot-chart-']");
        const balCanvas = card.querySelector("canvas[id^='bot-balance-']");
        if (typeof Chart !== "undefined") {
          if (winCanvas) renderChart(winCanvas, labels, series);
          if (balCanvas && (series.balance || []).length) {
            renderBalanceChart(balCanvas, labels, series);
          }
        }
      });
    }

    const rows = data.rows || [];
    const wrap = $("table-wrap");
    const tbody = $("tbl").querySelector("tbody");
    if (!rows.length) {
      wrap.hidden = true;
      tbody.innerHTML = "";
    } else {
      wrap.hidden = false;
      tbody.innerHTML = rows
        .map(
          (r) => `
        <tr>
          <td>${esc(r.time_label)}</td>
          <td>${esc(r.bot_name)}</td>
          <td>${r.trades_total}</td>
          <td class="wr-w">${r.wins}</td>
          <td class="wr-l">${r.losses}</td>
          <td>${r.winrate}%</td>
          <td>${esc(fmtPnl(r.pnl_usdt))}</td>
        </tr>`
        )
        .join("");
    }
  }

  async function load() {
    const q = new URLSearchParams({ hours: String(hours) });
    if (interval) q.set("interval", String(interval));
    const t0 = performance.now();
    const data = await (await fetch(`/api/bots/analytics?${q}`)).json();
    const ms = Math.round(performance.now() - t0);
    paint(data);
    console.info(`[analytics] load ${ms}ms · series=${(data.chart_series || []).length}`);
  }

  $("f-hours").addEventListener("change", () => {
    hours = Number($("f-hours").value);
    load();
  });
  $("f-interval").addEventListener("change", () => {
    interval = Number($("f-interval").value);
    load();
  });

  // Плейсхолдеры до первого ответа API
  fillSelect(
    $("f-hours"),
    { 1: "…", 3: "…", 6: "…", 24: "…", 72: "…", 168: "…" },
    hours
  );
  fillSelect(
    $("f-interval"),
    { 60: "…", 300: "…", 900: "…", 1800: "…", 3600: "…" },
    interval || 3600
  );
  load().catch((e) => {
    $("empty").hidden = false;
    $("empty").textContent = "Ошибка загрузки аналитики: " + e;
  });
})();
