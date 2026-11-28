/**
 * Точность цены как на Bybit: GET /api/market/price-format/{symbol}
 * (priceScale + tickSize из instruments-info).
 */
(function (g) {
  const cache = Object.create(null);

  /** Уже известный формат — без сети. Смена пары не должна ждать Bybit. */
  function peek(symbol) {
    const key = String(symbol || "").toUpperCase();
    return key && cache[key] ? cache[key] : null;
  }

  async function load(symbol) {
    const key = String(symbol || "").toUpperCase();
    if (!key) return { precision: 4, minMove: 0.0001 };
    if (cache[key]) return cache[key];
    const res = await fetch("/api/market/price-format/" + encodeURIComponent(key));
    const data = await res.json().catch(() => ({}));
    const precision = Math.max(0, Math.min(12, Number(data.precision) || 4));
    let minMove = Number(data.min_move);
    if (!Number.isFinite(minMove) || minMove <= 0) minMove = Math.pow(10, -precision);
    const fmt = { precision, minMove };
    cache[key] = fmt;
    return fmt;
  }

  function apply(series, fmt) {
    if (!series || !fmt) return;
    series.applyOptions({
      priceFormat: {
        type: "price",
        precision: fmt.precision,
        minMove: fmt.minMove,
      },
    });
  }

  function format(v, fmt) {
    if (v == null || !Number.isFinite(Number(v))) return "—";
    const p = fmt && fmt.precision != null ? fmt.precision : 4;
    return Number(v).toFixed(p);
  }

  g.ImpulsePriceFormat = { load, peek, apply, format };
})(window);
