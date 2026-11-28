/**
 * Аналитика пар — /bots/{id}/analytics/pairs.
 */
(function () {
  const $ = (id) => document.getElementById(id);
  const m = location.pathname.match(/^\/bots\/([^/]+)\/analytics\/pairs\/?$/);
  let botId = m ? m[1] : "";
  const params = new URLSearchParams(location.search);
  let hours = Number(params.get("hours") || 24);
  let interval = params.get("interval") ? Number(params.get("interval")) : 0;
  const charts = [];

  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }

  function fmtPnl(v) {
    const n = Number(v || 0);
    return (n > 0 ? "+" : "") + n.toFixed(2) + " USDT";
  }

  function syncUrl() {
    const q = new URLSearchParams();
    q.set("hours", String(hours));
    if (interval) q.set("interval", String(interval));
    history.replaceState(null, "", `/bots/${botId}/analytics/pairs?${q}`);
    $("link-bot").href = `/bots/${botId}`;
    $("bot-name-link").href = `/bots/${botId}`;
    $("link-analytics").href = `/bots/analytics?hours=${hours}&interval=${interval || ""}`;
  }

  function fillSelect(el, presets, selected) {
    el.innerHTML = Object.entries(presets)
      .map(
        ([k, label]) =>
          `<option value="${k}" ${String(k) === String(selected) ? "selected" : ""}>${esc(label)}</option>`
      )
      .join("");
  }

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
      try {
        charts.pop().destroy();
      } catch (_) {
        /* ignore */
      }
    }
  }

  function renderChart(canvas, labels, series) {
    const grid = "rgba(82, 82, 91, 0.45)";
    const text = "rgb(161, 161, 170)";
    charts.push(
      new Chart(canvas.getContext("2d"), {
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
              borderColor: "rgb(125, 211, 252)",
              backgroundColor: "rgba(125, 211, 252, 0.08)",
              borderWidth: 2,
              tension: 0.35,
              fill: false,
              pointRadius: 3,
              pointHoverRadius: 5,
              pointBackgroundColor: "rgb(125, 211, 252)",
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
                  if (total === 0 || v == null) return "Winrate: нет данных";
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
              grid: { color: grid },
            },
          },
        },
        plugins: [wlPointLabelsPlugin],
      })
    );
  }

  function paint(data) {
    botId = data.bot_id;
    $("bot-name-link").textContent = data.bot_name;
    document.title = `Аналитика пар — ${data.bot_name} · Trading`;

    fillSelect(
      $("f-bot"),
      Object.fromEntries((data.bots || []).map((b) => [b.id, b.name])),
      data.bot_id
    );
    fillSelect($("f-hours"), data.period_presets, data.hours);
    fillSelect($("f-interval"), data.interval_presets, data.interval);
    hours = data.hours;
    interval = data.interval;
    syncUrl();

    const overall = $("overall");
    if (data.overall_wins + data.overall_losses > 0) {
      overall.hidden = false;
      const wr =
        data.overall_winrate != null ? Number(data.overall_winrate).toFixed(2) + "%" : "нет данных";
      overall.innerHTML = `
        <span class="analytics-badge">
          Winrate бота (все пары): <strong class="wr-good">${wr}</strong>
          W <span class="wr-w">${data.overall_wins}</span> / L <span class="wr-l">${data.overall_losses}</span>
          · ${esc(fmtPnl(data.overall_pnl_usdt))}
        </span>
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
        card.innerHTML = `
          <div class="analytics-chart-head">
            <h2>${esc(series.instrument)}</h2>
          </div>
          <div class="analytics-chart-meta">
            <span class="analytics-badge">
              Winrate <strong>${wr}</strong>
              W <span class="wr-w">${series.wins}</span> / L <span class="wr-l">${series.losses}</span>
              · ${esc(fmtPnl(series.pnl_usdt))}
            </span>
          </div>
          <div class="analytics-chart-row">
            <div class="analytics-yaxis" aria-hidden="true">
              <span class="wr-good">Winrate<br>100%</span>
              <span>0%</span>
            </div>
            <div class="analytics-canvas-wrap">
              <canvas id="pair-chart-${esc(series.slug)}" aria-label="Winrate ${esc(series.instrument)}"></canvas>
            </div>
          </div>
        `;
        root.appendChild(card);
        const canvas = card.querySelector("canvas");
        if (canvas && typeof Chart !== "undefined") {
          renderChart(canvas, data.chart_labels || [], series);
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
          <td>${esc(r.instrument)}</td>
          <td>${r.trades_total}</td>
          <td class="wr-w">${r.wins}</td>
          <td class="wr-l">${r.losses}</td>
          <td>${r.winrate}%</td>
        </tr>`
        )
        .join("");
    }
  }

  async function load() {
    const q = new URLSearchParams({ hours: String(hours) });
    if (interval) q.set("interval", String(interval));
    const data = await (await fetch(`/api/bots/${botId}/analytics/pairs?${q}`)).json();
    paint(data);
  }

  $("f-bot").addEventListener("change", () => {
    botId = $("f-bot").value;
    syncUrl();
    load();
  });
  $("f-hours").addEventListener("change", () => {
    hours = Number($("f-hours").value);
    load();
  });
  $("f-interval").addEventListener("change", () => {
    interval = Number($("f-interval").value);
    load();
  });

  syncUrl();
  load().catch((e) => {
    $("empty").hidden = false;
    $("empty").textContent = "Ошибка: " + e;
  });
})();
