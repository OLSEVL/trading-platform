/**
 * Подписи времени Lightweight Charts в Europe/Kyiv.
 *
 * История сделок пишет entry_time через ZoneInfo("Europe/Kyiv").
 * Ось LWC 4.2 без своего форматтера печатает getUTCHours(): при системных
 * 15:43 под свечой оказывается 13:43. Здесь меняется только текст подписи.
 * Unix-время свечей и сделок не сдвигается — иначе зона входа (entry_ts)
 * уедет относительно бара.
 *
 * TickMarkType 4.2: 0 год, 1 месяц, 2 день, 3 часы:минуты, 4 с секундами.
 */
(function (g) {
  const TZ = "Europe/Kyiv";

  // Форматтеры создаём один раз: ось зовёт их на каждый тик и на кроссхейр.
  const fmtHm = new Intl.DateTimeFormat("ru-RU", {
    timeZone: TZ,
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  const fmtHms = new Intl.DateTimeFormat("ru-RU", {
    timeZone: TZ,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
  const fmtDay = new Intl.DateTimeFormat("ru-RU", {
    timeZone: TZ,
    day: "numeric",
    month: "short",
  });
  const fmtMonth = new Intl.DateTimeFormat("ru-RU", {
    timeZone: TZ,
    month: "short",
    year: "2-digit",
  });
  const fmtYear = new Intl.DateTimeFormat("ru-RU", {
    timeZone: TZ,
    year: "numeric",
  });
  const fmtOhlc = new Intl.DateTimeFormat("ru-RU", {
    timeZone: TZ,
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });

  /** Unix-секунды, 'YYYY-MM-DD' или BusinessDay → миллисекунды. */
  function toMs(time) {
    if (typeof time === "number" && Number.isFinite(time)) return time * 1000;
    if (typeof time === "string") {
      const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(time);
      if (m) return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
      const parsed = Date.parse(time);
      return Number.isFinite(parsed) ? parsed : 0;
    }
    if (time && typeof time === "object" && time.year) {
      return Date.UTC(Number(time.year), Number(time.month || 1) - 1, Number(time.day || 1));
    }
    return 0;
  }

  /** Подпись деления оси. Пустая строка, если время не разобрать. */
  function tickMarkFormatter(time, tickMarkType) {
    const ms = toMs(time);
    if (!ms) return "";
    const date = new Date(ms);
    if (tickMarkType === 0) return fmtYear.format(date);
    if (tickMarkType === 1) return fmtMonth.format(date);
    if (tickMarkType === 2) return fmtDay.format(date);
    if (tickMarkType === 4) return fmtHms.format(date);
    return fmtHm.format(date);
  }

  /** Подпись кроссхейра на шкале времени: дата и часы Киева. */
  function timeFormatter(time) {
    const ms = toMs(time);
    if (!ms) return "";
    return fmtOhlc.format(new Date(ms));
  }

  /** Плашка O/H/L/C — та же зона, что ось и страница истории. */
  function formatOhlc(unixSec) {
    const n = Number(unixSec);
    if (!n) return "—";
    return fmtOhlc.format(new Date(n * 1000));
  }

  g.ImpulseChartTime = {
    TZ: TZ,
    tickMarkFormatter: tickMarkFormatter,
    timeFormatter: timeFormatter,
    formatOhlc: formatOhlc,
  };
})(window);
