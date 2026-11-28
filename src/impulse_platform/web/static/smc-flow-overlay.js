/**
 * SMC Flow → Canvas2D оверлей поверх LWC (как PlatformSmcFlowOverlay на platform).
 *
 * Зоны (FVG/OB/Sessions) рисуются прямоугольниками; лейблы — у левого края полосы.
 * При зуме/пане/ресайзе вызывающий код снова вызывает paint() — координаты
 * берутся из timeToCoordinate / priceToCoordinate, размер шрифта от px/бар.
 *
 * API: ImpulseSmcFlowOverlay.paint(host, payload, api)
 */
(function (global) {
  "use strict";

  function cssColor(raw, fallback) {
    const s = String(raw || "").trim();
    if (!s) return fallback || "rgba(255,255,255,0.85)";
    if (s.startsWith("#") || s.startsWith("rgb") || s.startsWith("hsl")) return s;
    return fallback || s;
  }

  function ensureCanvas(host) {
    let canvas = host.querySelector('canvas[data-smc-flow-canvas="1"]');
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvas.dataset.smcFlowCanvas = "1";
      canvas.style.cssText =
        "position:absolute;inset:0;width:100%;height:100%;pointer-events:none;display:block;z-index:4;";
      host.appendChild(canvas);
    }
    return canvas;
  }

  function fitCanvas(canvas, cssW, cssH) {
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.max(1, Math.floor(cssW * dpr));
    const h = Math.max(1, Math.floor(cssH * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return ctx;
  }

  /**
   * Лейбл у точки (x,y). position: above | below | left | center.
   * По умолчанию — над полосой (above).
   */
  function drawLabel(ctx, text, x, y, opts) {
    const t = String(text || "");
    if (!t || ![x, y].every(Number.isFinite)) return;
    const fontSize = Math.max(9, Math.min(18, opts.fontSize || 11));
    const fontWeight = opts.fontWeight || "600";
    ctx.font = `${fontWeight} ${fontSize}px ui-sans-serif, system-ui, sans-serif`;
    ctx.textBaseline = "middle";
    const tw = ctx.measureText(t).width;
    const th = fontSize + 4;
    let ax = x;
    let ay = y;
    const pos = String(opts.position || "above");
    if (pos === "below") {
      ay = y + th / 2 + 5;
      ctx.textAlign = "center";
    } else if (pos === "center") {
      ctx.textAlign = "center";
    } else if (pos === "left") {
      ax = x + 6;
      ctx.textAlign = "left";
    } else {
      // above — над своей полосой/точкой, не справа от маркера LWC
      ay = y - th / 2 - 5;
      ctx.textAlign = "center";
    }
    if (opts.background) {
      const padX = 4;
      const padY = 2;
      const bx = ctx.textAlign === "left" ? ax : ax - tw / 2;
      ctx.fillStyle = opts.background;
      ctx.beginPath();
      if (typeof ctx.roundRect === "function") {
        ctx.roundRect(bx - padX, ay - th / 2 - padY, tw + padX * 2, th + padY * 2, 3);
      } else {
        ctx.rect(bx - padX, ay - th / 2 - padY, tw + padX * 2, th + padY * 2);
      }
      ctx.fill();
    }
    if (opts.shadow) {
      ctx.shadowColor = "rgba(0,0,0,0.85)";
      ctx.shadowBlur = 3;
    }
    ctx.fillStyle = opts.color || "#fff";
    ctx.fillText(t, ax, ay);
    ctx.shadowBlur = 0;
  }

  /**
   * @param {HTMLElement} host
   * @param {object|null} payload { areas, labels, label_size?, px_per_bar? }
   * @param {object} api timeToCoordinate, priceToCoordinate, viewportW/H, enabled
   */
  /**
   * Рисует зоны в переданный context (кадр LWC). clearRect не делаем:
   * холст панели уже чистый, а следом в том же кадре рисуются SL/TP.
   */
  function paintInto(ctx, cssW, cssH, payload, api) {
    if (!ctx || !api || !api.enabled || !payload) return { drawn: 0 };

    const areas = Array.isArray(payload.areas) ? payload.areas : [];
    const labels = Array.isArray(payload.labels) ? payload.labels : [];
    const t2x = api.timeToCoordinate;
    const p2y = api.priceToCoordinate;
    const pad = 80;
    let drawn = 0;

    // Масштаб шрифта от ширины бара (зума): чем шире бар — крупнее подпись
    const pxBar = Number(payload.px_per_bar) || 8;
    const baseSize =
      payload.label_size === "large" ? 13 : payload.label_size === "small" ? 10 : 11;
    const scaledSize = Math.max(9, Math.min(16, baseSize * Math.min(1.6, Math.max(0.7, pxBar / 10))));

    // 1) Заливка зон (FVG / OB / Sessions)
    for (let i = 0; i < areas.length; i++) {
      const ar = areas[i];
      if (!ar) continue;
      const x1 = t2x(Number(ar.time_start));
      const x2 = t2x(Number(ar.time_end));
      const y1 = p2y(Number(ar.price_high));
      const y2 = p2y(Number(ar.price_low));
      if (![x1, x2, y1, y2].every(Number.isFinite)) continue;
      if (Math.max(x1, x2) < -pad || Math.min(x1, x2) > cssW + pad) continue;
      const left = Math.min(x1, x2);
      const top = Math.min(y1, y2);
      const w = Math.max(1, Math.abs(x2 - x1));
      const h = Math.max(1, Math.abs(y2 - y1));
      ctx.fillStyle = cssColor(ar.fill, "rgba(41,98,255,0.22)");
      ctx.fillRect(left, top, w, h);
      if (ar.border && ar.border !== "none") {
        ctx.strokeStyle = cssColor(ar.border, "rgba(255,255,255,0.35)");
        ctx.lineWidth = 1;
        ctx.strokeRect(left + 0.5, top + 0.5, w - 1, h - 1);
      }
      drawn++;

      // Подпись типа у СВОЕЙ полосы: левый край, по вертикали центр зоны
      // (не справа от свечи, как у LWC setMarkers)
      const title = String(ar.label || ar.kind || "").trim();
      if (title) {
        const labelY = top + h / 2;
        // Если зона узкая по высоте — чуть выше верхнего края, чтобы не сжималась
        const posY = h < scaledSize + 6 ? top - 2 : labelY;
        drawLabel(ctx, title, left + 4, posY, {
          position: h < scaledSize + 6 ? "above" : "left",
          color: "#f8fafc",
          background: "rgba(15, 23, 42, 0.78)",
          fontSize: scaledSize,
          fontWeight: "700",
        });
      }
    }

    // 2) Точечные лейблы (BoS / HH / UT…) — по time+price, позиция above/below
    for (let i = 0; i < labels.length; i++) {
      const lb = labels[i];
      if (!lb || !lb.text) continue;
      const x = t2x(Number(lb.time));
      const y = p2y(Number(lb.price));
      if (![x, y].every(Number.isFinite)) continue;
      if (x < -pad || x > cssW + pad) continue;
      const posRaw = String(lb.position || "above");
      const pos =
        posRaw === "belowBar" || posRaw === "below"
          ? "below"
          : posRaw === "aboveBar" || posRaw === "above"
            ? "above"
            : posRaw === "left"
              ? "left"
              : "above";
      drawLabel(ctx, lb.text, x, y, {
        position: pos,
        color: cssColor(lb.color, "#ffffff"),
        background: lb.background
          ? cssColor(lb.background, "rgba(15,23,42,0.75)")
          : "rgba(15, 23, 42, 0.75)",
        fontSize: scaledSize,
        fontWeight: "700",
        shadow: true,
      });
      drawn++;
    }

    return { drawn };
  }

  function paint(host, payload, api) {
    if (!host) return { drawn: 0 };
    if (!api || !api.enabled || !payload) {
      const old = host.querySelector('canvas[data-smc-flow-canvas="1"]');
      if (old) {
        const ctx = old.getContext("2d");
        if (ctx) ctx.clearRect(0, 0, old.width, old.height);
      }
      return { drawn: 0 };
    }

    const cssW = Math.max(1, Number(api.viewportW) || host.clientWidth || 1);
    const cssH = Math.max(1, Number(api.viewportH) || host.clientHeight || 1);
    const canvas = ensureCanvas(host);
    const ctx = fitCanvas(canvas, cssW, cssH);
    ctx.clearRect(0, 0, cssW, cssH);
    return paintInto(ctx, cssW, cssH, payload, api);
  }

  function clear(host) {
    if (!host) return;
    const canvas = host.querySelector('canvas[data-smc-flow-canvas="1"]');
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (ctx) ctx.clearRect(0, 0, canvas.width, canvas.height);
  }

  global.ImpulseSmcFlowOverlay = { paint, paintInto, clear };
})(window);
