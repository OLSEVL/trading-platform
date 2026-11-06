/**
 * Онлайн-обновление свечей с публичного Bybit WebSocket.
 *
 * Зачем: REST даёт историю; этот модуль дописывает текущий/новый бар в LWC.
 * Endpoint: wss://stream.bybit.com/v5/public/linear
 * Topic:    kline.{interval}.{symbol}  (например kline.5.ETHUSDT)
 *
 * API: ImpulseLiveKline.create({ getSeries, onBar?, onStatus? })
 *      → { subscribe(symbol, interval), unsubscribe() }
 */
(function (global) {
  const WS_URL = "wss://stream.bybit.com/v5/public/linear";

  /**
   * @param {{
   *   getSeries: () => any,
   *   onBar?: (bar: {time:number,open:number,high:number,low:number,close:number,volume:number}) => void,
   *   onStatus?: (text: string) => void,
   * }} opts
   */
  function createLiveKline(opts) {
    let ws = null;
    let topic = null; // текущий подписанный topic
    let reconnectTimer = null;
    let wanted = null; // желаемая пара { symbol, interval }
    let intentionalClose = false; // true → не реконнектиться после close

    function status(text) {
      if (typeof opts.onStatus === "function") opts.onStatus(text);
    }

    function topicOf(symbol, interval) {
      return `kline.${interval}.${symbol}`;
    }

    /** Парсит kline Bybit → series.update + опциональный onBar (для объёма/тултипа). */
    function applyBar(k) {
      const series = opts.getSeries && opts.getSeries();
      if (!k) return;
      // start приходит в мс → LWC ждёт unix-секунды
      const bar = {
        time: Math.floor(Number(k.start) / 1000),
        open: Number(k.open),
        high: Number(k.high),
        low: Number(k.low),
        close: Number(k.close),
        volume: Number(k.volume || 0),
      };
      if (series) {
        try {
          // Обновляем/дописываем бар на графике без полной перезагрузки
          series.update({
            time: bar.time,
            open: bar.open,
            high: bar.high,
            low: bar.low,
            close: bar.close,
          });
        } catch (err) {
          console.warn("[live-kline] update failed", err);
        }
      }
      if (typeof opts.onBar === "function") opts.onBar(bar);
    }

    /** Подписка на пару/ТФ; при смене topic — переподключение. */
    function subscribe(symbol, interval) {
      wanted = { symbol: String(symbol).toUpperCase(), interval: String(interval) };
      intentionalClose = false;
      const nextTopic = topicOf(wanted.symbol, wanted.interval);
      if (ws && ws.readyState === WebSocket.OPEN && topic === nextTopic) {
        status("live");
        return;
      }
      connect();
    }

    /** Отписка и закрытие сокета (смена пары / уход со страницы). */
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
      ws = new WebSocket(WS_URL);

      ws.onopen = () => {
        topic = nextTopic;
        ws.send(JSON.stringify({ op: "subscribe", args: [topic] }));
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

    return { subscribe, unsubscribe };
  }

  // Глобальный фасад для dashboard.js / bot.js
  global.ImpulseLiveKline = { create: createLiveKline };
})(window);
