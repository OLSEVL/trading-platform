/**
 * Live-тикеры с нашего бэкенда (не Bybit напрямую).
 *
 * Сервер держит TickerCache (1 REST/s → RAM) и пушит снимок по WS
 * /api/market/tickers-live. UI больше не поллит GET /market/tickers каждую секунду.
 *
 * API: ImpulseLiveTickers.create({ onTickers, onStatus?, top? })
 *      → { start(), stop(), isConnected() }
 *
 * onTickers(rows) — полный список (или top-N, если задан top>0).
 */
(function (global) {
  function wsUrl() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    return proto + "//" + location.host + "/api/market/tickers-live";
  }

  /**
   * @param {{
   *   onTickers: (rows: Array<object>) => void,
   *   onStatus?: (text: string) => void,
   *   top?: number,
   * }} opts
   */
  function createLiveTickers(opts) {
    let ws = null;
    let reconnectTimer = null;
    let intentionalClose = false;
    let lastGen = -1;
    const top = opts && opts.top != null ? Number(opts.top) : 0;

    function status(text) {
      if (opts && typeof opts.onStatus === "function") opts.onStatus(text);
    }

    function sliceRows(rows) {
      const list = Array.isArray(rows) ? rows : [];
      if (top > 0) return list.slice(0, top);
      return list;
    }

    function applyPayload(msg) {
      if (!msg || msg.op !== "tickers") return;
      const gen = Number(msg.generation);
      if (Number.isFinite(gen) && gen === lastGen) return;
      if (Number.isFinite(gen)) lastGen = gen;
      const rows = sliceRows(msg.tickers);
      if (typeof opts.onTickers === "function") opts.onTickers(rows);
      status("live");
    }

    function clearReconnect() {
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
    }

    function scheduleReconnect() {
      clearReconnect();
      if (intentionalClose) return;
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        connect();
      }, 1500);
    }

    function connect() {
      clearReconnect();
      intentionalClose = false;
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
        return;
      }
      try {
        if (ws) {
          try {
            ws.close();
          } catch (_) {
            /* ignore */
          }
        }
      } catch (_) {
        /* ignore */
      }
      status("connecting");
      const socket = new WebSocket(wsUrl());
      ws = socket;
      socket.onopen = () => {
        if (ws !== socket) return;
        status("live");
      };
      socket.onmessage = (ev) => {
        if (ws !== socket) return;
        try {
          applyPayload(JSON.parse(ev.data));
        } catch (_) {
          /* bad frame */
        }
      };
      socket.onerror = () => {
        if (ws === socket) status("error");
      };
      socket.onclose = () => {
        if (ws === socket) ws = null;
        if (!intentionalClose) {
          status("reconnect");
          scheduleReconnect();
        } else {
          status("off");
        }
      };
    }

    function start() {
      connect();
    }

    function stop() {
      intentionalClose = true;
      clearReconnect();
      if (ws) {
        try {
          ws.close();
        } catch (_) {
          /* ignore */
        }
        ws = null;
      }
      status("off");
    }

    function isConnected() {
      return !!(ws && ws.readyState === WebSocket.OPEN);
    }

    return { start, stop, isConnected };
  }

  global.ImpulseLiveTickers = { create: createLiveTickers };
})(window);
