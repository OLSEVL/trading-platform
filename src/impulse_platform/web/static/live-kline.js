/**
 * Онлайн-обновление свечей с публичного Bybit WebSocket.
 *
 * Зачем: REST даёт историю; этот модуль дописывает текущий/новый бар в LWC.
 * Endpoint: wss://stream.bybit.com/v5/public/linear
 * Topic:    kline.{interval}.{symbol}  (например kline.5.ETHUSDT)
 *
 * API: ImpulseLiveKline.create({ getSeries, onBar?, onStatus? })
 *      → { subscribe(symbol, interval), unsubscribe() }
 *
 * onBar получает confirm: true, когда Bybit закрыл бар — индикаторы
 * могут сразу пересчитаться, а не ждать throttle формирующейся свечи.
 */
(function (global) {
  const WS_URL = "wss://stream.bybit.com/v5/public/linear";

  /**
   * @param {{
   *   getSeries: () => any,
   *   onBar?: (bar: {time:number,open:number,high:number,low:number,close:number,volume:number,confirm:boolean}) => void,
   *   onStatus?: (text: string) => void,
   * }} opts
   */
  function createLiveKline(opts) {
    let ws = null;
    let topic = null; // текущий подписанный topic
    let reconnectTimer = null;
    let wanted = null; // желаемая пара { symbol, interval }
    let intentionalClose = false; // true → не реконнектиться после close
    // WS-тик только двигает цель. На экран close/high/low выходят через chase ниже,
    // иначе свеча ступенькой прыгает на каждом сообщении Bybit (как было до Binodex-сглаживания).
    let pendingK = null;
    let raf = 0;
    let lastKey = "";
    const smooth = createCandleSmooth(() => opts.getSeries && opts.getSeries());

    function status(text) {
      if (typeof opts.onStatus === "function") opts.onStatus(text);
    }

    function topicOf(symbol, interval) {
      return `kline.${interval}.${symbol}`;
    }

    /** Парсит kline Bybit → series.update + опциональный onBar (для объёма/индикаторов). */
    function flushBar(k) {
      if (!k) return;
      // start приходит в мс → LWC ждёт unix-секунды
      const bar = {
        time: Math.floor(Number(k.start) / 1000),
        open: Number(k.open),
        high: Number(k.high),
        low: Number(k.low),
        close: Number(k.close),
        volume: Number(k.volume || 0),
        // Bybit: confirm=true → бар закрыт (новая свеча уже началась / эта финальна)
        confirm: k.confirm === true || k.confirm === "true" || k.confirm === 1,
      };
      const key = `${bar.time}|${bar.open}|${bar.high}|${bar.low}|${bar.close}|${bar.volume}|${bar.confirm ? 1 : 0}`;
      if (key === lastKey) return;
      lastKey = key;
      // Серверный OHLC — цель. Кадр графика сам догоняет её, без мгновенного update.
      smooth.toward(bar);
      if (typeof opts.onBar === "function") opts.onBar(bar);
    }

    function applyBar(k) {
      pendingK = k;
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        const next = pendingK;
        pendingK = null;
        flushBar(next);
      });
    }

    /** Подписка на пару/ТФ: живой сокет не рвём — только смена topic. */
    function subscribe(symbol, interval) {
      const nextWanted = { symbol: String(symbol).toUpperCase(), interval: String(interval) };
      const switched =
        !wanted || wanted.symbol !== nextWanted.symbol || wanted.interval !== nextWanted.interval;
      wanted = nextWanted;
      intentionalClose = false;
      if (switched) {
        lastKey = "";
        pendingK = null;
        // Новая пара/ТФ: не дотягивать close прошлого инструмента.
        smooth.reset();
      }
      const nextTopic = topicOf(wanted.symbol, wanted.interval);
      if (ws && ws.readyState === WebSocket.OPEN && topic === nextTopic) {
        status("live");
        return;
      }
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          if (topic) ws.send(JSON.stringify({ op: "unsubscribe", args: [topic] }));
          ws.send(JSON.stringify({ op: "subscribe", args: [nextTopic] }));
          topic = nextTopic;
          status("live");
          return;
        } catch (_) {
          /* reconnect ниже */
        }
      }
      connect();
    }

    /** Полное закрытие сокета — только уход со страницы, не смена пары. */
    function unsubscribe() {
      wanted = null;
      intentionalClose = true;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (ws) {
        try {
          if (topic && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ op: "unsubscribe", args: [topic] }));
          }
          ws.close();
        } catch (_) { /* ignore */ }
        ws = null;
      }
      topic = null;
      status("offline");
    }

    /** Открывает WS и шлёт op:subscribe на нужный kline-topic. */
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
        } catch (_) { /* ignore */ }
        ws = null;
      }
      intentionalClose = false;
      status("connecting…");
      const nextTopic = topicOf(wanted.symbol, wanted.interval);
      const socket = new WebSocket(WS_URL);
      ws = socket;

      ws.onopen = () => {
        // Смена пары закрывает сокет: onopen старого не должен слать в null.
        if (ws !== socket || !wanted || socket.readyState !== WebSocket.OPEN) return;
        topic = nextTopic;
        try {
          socket.send(JSON.stringify({ op: "subscribe", args: [topic] }));
        } catch (_) {
          return;
        }
        status("live");
      };

      ws.onmessage = (ev) => {
        let msg;
        try {
          msg = JSON.parse(ev.data);
        } catch (_) {
          return;
        }
        // Ответ на ping — игнор
        if (msg.op === "pong" || msg.ret_msg === "pong") return;
        if (msg.topic !== topic || !msg.data) return;
        const rows = Array.isArray(msg.data) ? msg.data : [msg.data];
        // В пакете может быть несколько баров — берём последний
        const k = rows[rows.length - 1];
        applyBar(k);
      };

      ws.onerror = () => {
        status("ws error");
      };

      // Авто-reconnect, если обрыв не по нашей отписке
      ws.onclose = () => {
        ws = null;
        topic = null;
        if (intentionalClose || !wanted) {
          status("offline");
          return;
        }
        status("reconnect…");
        reconnectTimer = setTimeout(connect, 1500);
      };
    }

    // Keepalive: Bybit рвёт сокет без периодического ping
    setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ op: "ping" }));
        } catch (_) { /* ignore */ }
      }
    }, 20000);

    const api = {
      subscribe,
      unsubscribe,
      /**
       * REST-хвост формирующейся свечи. Прямой series.update здесь оборвал бы chase
       * и свеча снова дёрнулась бы на фоновом refresh.
       */
      toward(bar) {
        smooth.toward(bar);
      },
      stats() {
        return smooth.stats();
      },
    };
    createLiveKline.latest = api;
    return api;
  }

  /**
   * Плавный close последней свечи, как на Binodex и в platform candle-smooth-helper.
   * target — цена с сервера, display — то, что уже нарисовано.
   * Каждый кадр display догоняет target экспоненциально (tau ~160 мс):
   * новый тик не перезапускает анимацию, скорость не рвётся.
   * open не трогаем. Смена time — мгновенный snap (новая свеча).
   */
  function createCandleSmooth(getSeries) {
    const tauMs = 160;
    let animRaf = 0;
    let barTime = null;
    let target = null;
    let displayClose = null;
    let displayHigh = null;
    let displayLow = null;
    let lastFramePerf = 0;
    let pushes = 0;
    let targets = 0;

    function series() {
      try {
        return getSeries();
      } catch (_) {
        return null;
      }
    }

    function cancel() {
      if (animRaf) {
        cancelAnimationFrame(animRaf);
        animRaf = 0;
      }
    }

    function settleEps() {
      const px = Math.abs(Number(target && target.close) || 1);
      return Math.max(1e-10, px * 1e-7);
    }

    function push(bar) {
      const s = series();
      if (!s || !bar) return;
      try {
        s.update(bar);
        pushes += 1;
      } catch (err) {
        console.warn("[live-kline] update failed", err);
      }
    }

    function compose() {
      const close = displayClose != null ? displayClose : target.close;
      const highRaw = displayHigh != null ? displayHigh : target.high;
      const lowRaw = displayLow != null ? displayLow : target.low;
      // Фитиль всегда покрывает open и текущий (ещё едущий) close.
      return {
        time: target.time,
        open: target.open,
        high: Math.max(highRaw, target.open, close),
        low: Math.min(lowRaw, target.open, close),
        close: close,
      };
    }

    function frame(now) {
      animRaf = 0;
      if (!target) return;
      const dt = Math.max(0, Math.min(48, now - (lastFramePerf || now)));
      lastFramePerf = now;
      const alpha = 1 - Math.exp(-dt / tauMs);

      const prevClose = displayClose != null ? displayClose : target.close;
      displayClose = prevClose + (target.close - prevClose) * alpha;

      const wantHigh = Math.max(target.high, target.open, target.close);
      const wantLow = Math.min(target.low, target.open, target.close);
      const prevHigh = displayHigh != null ? displayHigh : wantHigh;
      const prevLow = displayLow != null ? displayLow : wantLow;
      displayHigh = prevHigh + (wantHigh - prevHigh) * alpha;
      displayLow = prevLow + (wantLow - prevLow) * alpha;

      const eps = settleEps();
      const settled =
        Math.abs(target.close - displayClose) <= eps &&
        Math.abs(wantHigh - displayHigh) <= eps &&
        Math.abs(wantLow - displayLow) <= eps;
      if (settled) {
        displayClose = target.close;
        displayHigh = wantHigh;
        displayLow = wantLow;
        push({
          time: target.time,
          open: target.open,
          high: wantHigh,
          low: wantLow,
          close: target.close,
        });
        return;
      }
      push(compose());
      animRaf = requestAnimationFrame(frame);
    }

    function ensureLoop() {
      if (!animRaf) {
        lastFramePerf = performance.now();
        animRaf = requestAnimationFrame(frame);
      }
    }

    function snap(bar) {
      cancel();
      barTime = bar.time;
      target = {
        time: bar.time,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      };
      displayClose = bar.close;
      displayHigh = Math.max(bar.high, bar.open, bar.close);
      displayLow = Math.min(bar.low, bar.open, bar.close);
      push({
        time: bar.time,
        open: bar.open,
        high: displayHigh,
        low: displayLow,
        close: bar.close,
      });
    }

    function toward(bar) {
      if (!bar || bar.time == null) return;
      targets += 1;
      const open = Number(bar.open);
      const high = Number(bar.high);
      const low = Number(bar.low);
      const close = Number(bar.close);
      if (![open, high, low, close].every(Number.isFinite)) return;
      const next = { time: bar.time, open, high, low, close };
      if (barTime == null || next.time !== barTime) {
        snap(next);
        return;
      }
      target = next;
      if (displayClose == null) displayClose = close;
      if (displayHigh == null) displayHigh = Math.max(high, open, close);
      if (displayLow == null) displayLow = Math.min(low, open, close);
      const eps = settleEps();
      const wantHigh = Math.max(high, open, close);
      const wantLow = Math.min(low, open, close);
      if (
        Math.abs(displayClose - close) <= eps &&
        Math.abs(displayHigh - wantHigh) <= eps &&
        Math.abs(displayLow - wantLow) <= eps
      ) {
        displayClose = close;
        displayHigh = wantHigh;
        displayLow = wantLow;
        cancel();
        push({ time: next.time, open, high: wantHigh, low: wantLow, close });
        return;
      }
      ensureLoop();
    }

    function reset() {
      cancel();
      barTime = null;
      target = null;
      displayClose = null;
      displayHigh = null;
      displayLow = null;
    }

    return {
      toward,
      reset,
      stats() {
        return {
          pushes,
          targets,
          animating: animRaf !== 0,
          barTime,
          displayClose,
          targetClose: target ? target.close : null,
        };
      },
    };
  }

  // Глобальный фасад для dashboard.js / bot.js
  global.ImpulseLiveKline = { create: createLiveKline };
})(window);
