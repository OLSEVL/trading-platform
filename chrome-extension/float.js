/**
 * Плавающее окно / side panel: владеет WebSocket к /extension-live.
 * Без Pocket Option — клик открывает страницу бота на trading-platform.
 */
const statusEl = document.getElementById('status');
const statusText = document.getElementById('status-text');
const rowsEl = document.getElementById('rows');
const settingsEl = document.getElementById('settings');
const soundEnabledEl = document.getElementById('soundEnabled');
const showReasonLineEl = document.getElementById('showReasonLine');
const serverHostEl = document.getElementById('serverHost');
const botFilterEl = document.getElementById('bot-filter');
const botsPanelEl = document.getElementById('bots-panel');
const btnBotsEl = document.getElementById('btn-bots');

const WS_PATH = '/extension-live';
const MAX_SIGNALS = 2000;
const PING_MS = 15000;
const RECONNECT_MS = 2000;
const PONG_STALE_MS = 45000;

/** @type {Array<object>} */
let signals = [];
/** @type {WebSocket|null} */
let socket = null;
/** @type {ReturnType<typeof setInterval>|null} */
let pingTimer = null;
/** @type {ReturnType<typeof setTimeout>|null} */
let reconnectTimer = null;
/** @type {ReturnType<typeof setTimeout>|null} */
let helloTimer = null;
let connGen = 0;
/** @type {'lan'|'wan'} */
let networkMode = 'lan';
let serverHost = resolveServerHost('lan');
let liveReady = false;
let soundEnabled = true;
let showReasonLine = true;
let lastPongAt = 0;
/** @type {string[]} bot_id */
let filterBotIds = [];
/** @type {Array<{id:string,name:string,status:string,strategy:string}>} */
let knownBots = [];
let botFilterSignature = '';
/** @type {AudioContext|null} */
let audioCtx = null;

init();

async function init() {
  const cfg = await chrome.storage.sync.get({
    serverHost: EXT_ENDPOINTS.wan,
    networkMode: 'wan',
    uiMode: 'sidepanel',
    soundEnabled: true,
    showReasonLine: true,
    filterBotIds: [],
  });
  networkMode = inferNetworkMode(cfg.serverHost, cfg.networkMode);
  // Если host ещё дефолтный/пустой — подставляем пресет выбранной сети
  const rawHost = String(cfg.serverHost || '').trim();
  const presetHosts = new Set([EXT_ENDPOINTS.lan, EXT_ENDPOINTS.wan, '127.0.0.1:8090', '']);
  serverHost = (!rawHost || presetHosts.has(rawHost))
    ? resolveServerHost(networkMode)
    : rawHost;
  soundEnabled = cfg.soundEnabled !== false;
  showReasonLine = cfg.showReasonLine !== false;
  filterBotIds = Array.isArray(cfg.filterBotIds)
    ? cfg.filterBotIds.map(String)
    : [];

  document.querySelectorAll('input[name="networkMode"]').forEach((el) => {
    el.checked = el.value === networkMode;
    el.onchange = () => {
      const m = el.value === 'lan' ? 'lan' : 'wan';
      const cur = String(serverHostEl && serverHostEl.value || '').trim();
      const presets = new Set([EXT_ENDPOINTS.lan, EXT_ENDPOINTS.wan, '127.0.0.1:8090', '']);
      if (serverHostEl && (!cur || presets.has(cur))) {
        serverHostEl.value = resolveServerHost(m);
      }
    };
  });
  document.querySelectorAll('input[name="uiMode"]').forEach((el) => {
    el.checked = el.value === (cfg.uiMode === 'float' ? 'float' : 'sidepanel');
  });
  if (serverHostEl) serverHostEl.value = serverHost;
  if (soundEnabledEl) soundEnabledEl.checked = soundEnabled;
  if (showReasonLineEl) showReasonLineEl.checked = showReasonLine;

  const stored = await chrome.storage.local.get({ signals: [] });
  if (Array.isArray(stored.signals)) {
    signals = stored.signals.map(normalize).filter(Boolean).slice(0, MAX_SIGNALS);
  }
  renderBotFilter();
  render();

  document.getElementById('btn-settings').onclick = () => {
    settingsEl.classList.toggle('hidden');
    botsPanelEl.classList.add('hidden');
  };
  document.getElementById('btn-clear').onclick = async () => {
    signals = [];
    await chrome.storage.local.set({ signals: [] });
    render();
  };
  btnBotsEl.onclick = () => {
    botsPanelEl.classList.toggle('hidden');
    settingsEl.classList.add('hidden');
    btnBotsEl.classList.toggle('open', !botsPanelEl.classList.contains('hidden'));
  };
  document.getElementById('btn-filter-all').onclick = async () => {
    filterBotIds = [];
    await chrome.storage.sync.set({ filterBotIds });
    renderBotFilter();
    render();
  };
  document.getElementById('btn-save').onclick = saveSettings;
  document.getElementById('btn-sound-test').onclick = () => playSignalSound(true);
  if (soundEnabledEl) {
    soundEnabledEl.onchange = () => {
      soundEnabled = !!soundEnabledEl.checked;
      chrome.storage.sync.set({ soundEnabled });
    };
  }
  if (showReasonLineEl) {
    showReasonLineEl.onchange = () => {
      showReasonLine = !!showReasonLineEl.checked;
      chrome.storage.sync.set({ showReasonLine });
      render();
    };
  }

  connectWs();
  // После первой отрисовки snapshot с сервера можно пищать на новые
  setTimeout(() => {
    liveReady = true;
  }, 1500);
}

async function saveSettings() {
  const modeEl = document.querySelector('input[name="networkMode"]:checked');
  const uiEl = document.querySelector('input[name="uiMode"]:checked');
  networkMode = modeEl && modeEl.value === 'wan' ? 'wan' : 'lan';
  // Переключение lan/wan без ручного IP — всегда берём пресет сети,
  // если пользователь не вбил свой host вручную (отличный от обоих пресетов).
  const typed = String(serverHostEl && serverHostEl.value || '').trim();
  const presets = new Set([EXT_ENDPOINTS.lan, EXT_ENDPOINTS.wan, '127.0.0.1:8090', '']);
  serverHost = typed && !presets.has(typed) ? typed : resolveServerHost(networkMode);
  if (serverHostEl) serverHostEl.value = serverHost;
  const uiMode = uiEl && uiEl.value === 'float' ? 'float' : 'sidepanel';
  soundEnabled = !!(soundEnabledEl && soundEnabledEl.checked);
  showReasonLine = !!(showReasonLineEl && showReasonLineEl.checked);
  await chrome.storage.sync.set({
    networkMode,
    serverHost,
    uiMode,
    soundEnabled,
    showReasonLine,
  });
  await chrome.runtime.sendMessage({ type: 'ext:apply-ui-mode', mode: uiMode }).catch(() => {});
  settingsEl.classList.add('hidden');
  connectWs(true);
}

/**
 * @param {string} host
 */
function buildWsUrl(host) {
  let h = String(host || '').trim();
  if (!h) return '';
  h = h.replace(/^https?:\/\//i, '').replace(/^wss?:\/\//i, '');
  h = h.replace(/\/$/, '').replace(/\/extension-live.*$/i, '');
  return `ws://${h}${WS_PATH}`;
}

/**
 * @param {boolean} [force]
 */
function connectWs(force = false) {
  const url = buildWsUrl(serverHost);
  if (!url) {
    setStatus('disconnected', 'Нет адреса сервера');
    return;
  }
  clearTimeout(reconnectTimer);
  reconnectTimer = null;
  clearTimeout(helloTimer);
  helloTimer = null;
  clearInterval(pingTimer);
  pingTimer = null;

  const gen = ++connGen;
  if (socket) {
    const old = socket;
    socket = null;
    try { old.close(); } catch (_) { /* ignore */ }
  }

  setStatus('connecting');
  console.info('[signals] WS connect', networkMode, url);
  let ws;
  try {
    ws = new WebSocket(url);
  } catch (e) {
    setStatus('error', String(e));
    scheduleReconnect(gen);
    return;
  }
  socket = ws;
  lastPongAt = Date.now();

  helloTimer = setTimeout(() => {
    if (gen !== connGen) return;
    if (!statusEl.classList.contains('status-on')) {
      setStatus('error', 'нет ответа WS (проверьте host:port и что API запущен)');
    }
  }, 8000);

  ws.addEventListener('open', () => {
    if (gen !== connGen) return;
    lastPongAt = Date.now();
    pingTimer = setInterval(() => {
      if (gen !== connGen || !socket || socket.readyState !== WebSocket.OPEN) return;
      if (Date.now() - lastPongAt > PONG_STALE_MS) {
        console.warn('[signals] pong stale → reconnect');
        connectWs(true);
        return;
      }
      try {
        socket.send(JSON.stringify({ op: 'ping', ts: Date.now() }));
      } catch (_) { /* ignore */ }
    }, PING_MS);
  });

  ws.addEventListener('message', async (ev) => {
    if (gen !== connGen) return;
    let data;
    try {
      data = JSON.parse(String(ev.data || ''));
    } catch (_) {
      return;
    }
    if (!data || typeof data !== 'object') return;

    if (data.op === 'hello') {
      clearTimeout(helloTimer);
      helloTimer = null;
      setStatus('connected');
      lastPongAt = Date.now();
      if (Array.isArray(data.bots)) {
        knownBots = data.bots.map((b) => ({
          id: String(b.id),
          name: String(b.name || b.id),
          status: String(b.status || ''),
          strategy: String(b.strategy || ''),
        }));
        renderBotFilter();
      }
      return;
    }
    if (data.op === 'pong') {
      lastPongAt = Date.now();
      return;
    }
    if (data.op === 'err') {
      setStatus('error', String(data.message || 'err'));
      return;
    }
    if (data.op === 'signal') {
      const row = normalize(data);
      if (mergeSignal(row, true)) {
        // Подтянуть бота в фильтр, если hello ещё не знал
        ensureBotKnown(row);
        renderBotFilter();
        render();
        if (liveReady && passesBotFilter(row)) {
          void playSignalSound(false);
        }
        void persist();
      }
    }
  });

  ws.addEventListener('close', () => {
    if (gen !== connGen) return;
    clearTimeout(helloTimer);
    helloTimer = null;
    clearInterval(pingTimer);
    pingTimer = null;
    if (socket === ws) socket = null;
    setStatus('disconnected', 'Переподключение…');
    scheduleReconnect(gen);
  });

  ws.addEventListener('error', () => {
    if (gen !== connGen) return;
    setStatus('error', 'websocket_error');
  });

  void force;
}

function scheduleReconnect(gen) {
  if (gen !== connGen) return;
  clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(() => {
    if (gen !== connGen) return;
    connectWs(true);
  }, RECONNECT_MS);
}

/**
 * @param {object} raw
 */
function normalize(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const symbol = String(raw.symbol || raw.instrument || '').toUpperCase();
  let side = String(raw.side || '').toLowerCase();
  if (side === 'call' || side === 'buy') side = 'long';
  if (side === 'put' || side === 'sell') side = 'short';
  if (!symbol || (side !== 'long' && side !== 'short')) return null;
  const botId = raw.bot_id != null ? String(raw.bot_id) : '';
  const signalId = raw.signal_id != null ? String(raw.signal_id) : '';
  const ts = Number(raw.ts || Math.floor(Date.now() / 1000));
  return {
    id: signalId || `${botId}-${ts}-${symbol}-${side}`,
    signal_id: signalId || null,
    instrument: symbol,
    symbol,
    side,
    confidence: raw.confidence ?? null,
    bot_id: botId || null,
    bot_name: String(raw.bot_name || ''),
    bot_type: String(raw.bot_type || raw.strategy || ''),
    reason: raw.reason ? String(raw.reason) : null,
    label: raw.label ? String(raw.label) : null,
    close: raw.close ?? null,
    sl: raw.sl ?? null,
    tp: raw.tp ?? null,
    ts,
    ui_url: raw.ui_url
      ? String(raw.ui_url)
      : (botId ? `/bots/${botId}?symbol=${encodeURIComponent(symbol)}` : ''),
  };
}

/**
 * @param {object} row
 * @param {boolean} prepend
 */
function mergeSignal(row, prepend) {
  if (!row || !row.id) return false;
  const idx = signals.findIndex((s) => s.id === row.id);
  if (idx >= 0) {
    signals[idx] = { ...signals[idx], ...row };
    return true;
  }
  if (prepend) signals.unshift(row);
  else signals.push(row);
  if (signals.length > MAX_SIGNALS) signals.length = MAX_SIGNALS;
  return true;
}

function ensureBotKnown(row) {
  if (!row.bot_id) return;
  if (knownBots.some((b) => b.id === String(row.bot_id))) return;
  knownBots.push({
    id: String(row.bot_id),
    name: String(row.bot_name || row.bot_id),
    status: '',
    strategy: String(row.bot_type || ''),
  });
}

function passesBotFilter(row) {
  if (!filterBotIds.length) return true;
  return filterBotIds.includes(String(row.bot_id || ''));
}

async function persist() {
  try {
    await chrome.storage.local.set({ signals: signals.slice(0, MAX_SIGNALS) });
  } catch (_) { /* quota */ }
}

/**
 * @param {'connected'|'connecting'|'disconnected'|'error'} kind
 * @param {string} [detail]
 */
function setStatus(kind, detail) {
  statusEl.classList.remove('status-on', 'status-off', 'status-err');
  if (kind === 'connected') {
    statusEl.classList.add('status-on');
    statusText.textContent = `WS · ${serverHost}`;
  } else if (kind === 'connecting') {
    statusEl.classList.add('status-off');
    statusText.textContent = 'Подключение…';
  } else if (kind === 'error') {
    statusEl.classList.add('status-err');
    statusText.textContent = detail || 'Ошибка';
  } else {
    statusEl.classList.add('status-off');
    statusText.textContent = detail || 'Отключено';
  }
}

function renderBotFilter() {
  if (!botFilterEl) return;
  const sig = knownBots.map((b) => b.id).sort().join('|') + '::' + filterBotIds.slice().sort().join(',');
  if (sig === botFilterSignature && botFilterEl.childElementCount) return;
  botFilterSignature = sig;
  if (!knownBots.length) {
    botFilterEl.innerHTML = '<div class="empty-bots">Пока нет ботов (ждём hello)</div>';
    btnBotsEl.classList.toggle('active', filterBotIds.length > 0);
    return;
  }
  botFilterEl.innerHTML = knownBots
    .slice()
    .sort((a, b) => a.name.localeCompare(b.name, 'ru'))
    .map((b) => {
      const checked = !filterBotIds.length || filterBotIds.includes(b.id) ? 'checked' : '';
      const st = b.status === 'running' ? '●' : '○';
      return `<label><input type="checkbox" data-bot-id="${escapeAttr(b.id)}" ${checked} /> ${st} ${escapeHtml(b.name)}</label>`;
    })
    .join('');
  botFilterEl.querySelectorAll('input[data-bot-id]').forEach((inp) => {
    inp.onchange = async () => {
      const boxes = [...botFilterEl.querySelectorAll('input[data-bot-id]')];
      const checked = boxes.filter((x) => x.checked).map((x) => x.getAttribute('data-bot-id'));
      // Все отмечены или никто → фильтр выключен (показываем всех)
      filterBotIds = checked.length === boxes.length || checked.length === 0
        ? []
        : checked;
      await chrome.storage.sync.set({ filterBotIds });
      btnBotsEl.classList.toggle('active', filterBotIds.length > 0);
      render();
    };
  });
  btnBotsEl.classList.toggle('active', filterBotIds.length > 0);
}

function render() {
  const rows = signals.filter(passesBotFilter);
  if (!rows.length) {
    rowsEl.innerHTML = '<tr class="empty"><td colspan="5">Нет сигналов</td></tr>';
    return;
  }
  const html = [];
  for (const s of rows) {
    const conf = s.confidence != null ? `${Math.round(Number(s.confidence) * 100)}%` : '—';
    const sideCls = s.side === 'long' ? 'side-long' : 'side-short';
    const sideTxt = s.side === 'long' ? 'LONG' : 'SHORT';
    const hasReason = showReasonLine && s.reason;
    html.push(`
      <tr class="sig-main${hasReason ? ' has-reason' : ''}" data-id="${escapeAttr(s.id)}">
        <td class="pair">${escapeHtml(s.symbol || s.instrument)}</td>
        <td class="${sideCls}">${sideTxt}</td>
        <td>${escapeHtml(conf)}</td>
        <td class="bot" title="${escapeAttr(s.bot_name)}">${escapeHtml(s.bot_name || '—')}</td>
        <td class="time">${formatTs(s.ts)}</td>
      </tr>
    `);
    if (hasReason) {
      html.push(`
        <tr class="sig-reason" data-id="${escapeAttr(s.id)}">
          <td colspan="5" class="reason-cell">${escapeHtml(s.reason)}</td>
        </tr>
      `);
    }
  }
  rowsEl.innerHTML = html.join('');
  rowsEl.querySelectorAll('tr[data-id]').forEach((tr) => {
    tr.onclick = () => {
      const id = tr.getAttribute('data-id');
      const row = signals.find((x) => x.id === id);
      if (!row || !row.ui_url) return;
      chrome.runtime.sendMessage({ type: 'ext:open-bot', path: row.ui_url }).catch(() => {});
    };
  });
}

function formatTs(ts) {
  const d = new Date(Number(ts) * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

function escapeAttr(s) {
  return escapeHtml(s).replace(/`/g, '');
}

/**
 * @param {boolean} force
 */
async function playSignalSound(force) {
  if (!force && !soundEnabled) return;
  try {
    if (!audioCtx) audioCtx = new AudioContext();
    if (audioCtx.state === 'suspended') await audioCtx.resume();
    const t0 = audioCtx.currentTime;
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(880, t0);
    osc.frequency.exponentialRampToValueAtTime(440, t0 + 0.12);
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.exponentialRampToValueAtTime(0.2, t0 + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.18);
    osc.connect(gain);
    gain.connect(audioCtx.destination);
    osc.start(t0);
    osc.stop(t0 + 0.2);
  } catch (_) { /* autoplay policy */ }
}
