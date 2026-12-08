/**
 * Service worker: режим UI (side panel / плавающее окно).
 * WebSocket живёт в float.html — SW может уснуть.
 */
importScripts('endpoints.js');

const DEFAULTS = {
  // Как раньше: снаружи по умолчанию; дома в настройках выбрать «Внутренняя»
  networkMode: 'wan',
  serverHost: EXT_ENDPOINTS.wan,
  /** @type {'float'|'sidepanel'} */
  uiMode: 'sidepanel',
};

/** @type {number|null} */
let floatWindowId = null;

chrome.runtime.onInstalled.addListener(() => {
  applyUiModeFromStorage();
  void restoreFloatWindowId();
});

chrome.runtime.onStartup.addListener(() => {
  applyUiModeFromStorage();
  void restoreFloatWindowId();
});

applyUiModeFromStorage();
void restoreFloatWindowId();

chrome.action.onClicked.addListener(() => {
  void openOrFocusFloat();
});

chrome.windows.onRemoved.addListener((windowId) => {
  if (windowId === floatWindowId) {
    floatWindowId = null;
    void chrome.storage.session.set({ floatWindowId: null }).catch(() => {});
  }
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'sync' && changes.uiMode) {
    applyUiMode(String(changes.uiMode.newValue || DEFAULTS.uiMode));
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || typeof msg !== 'object') {
    return false;
  }
  if (msg.type === 'ext:open-ui') {
    openUi().then(() => sendResponse({ ok: true })).catch((e) => {
      sendResponse({ ok: false, error: String(e) });
    });
    return true;
  }
  if (msg.type === 'ext:open-float') {
    openOrFocusFloat().then(() => sendResponse({ ok: true }));
    return true;
  }
  if (msg.type === 'ext:apply-ui-mode') {
    const mode = msg.mode === 'sidepanel' ? 'sidepanel' : 'float';
    chrome.storage.sync.set({ uiMode: mode }).then(() => applyUiMode(mode)).then(() => {
      sendResponse({ ok: true, mode });
    });
    return true;
  }
  // Клик по сигналу → страница бота на trading-platform
  if (msg.type === 'ext:open-bot') {
    const path = String(msg.path || '').trim();
    if (!path) {
      sendResponse({ ok: false, error: 'empty_path' });
      return false;
    }
    openBotPage(path)
      .then((r) => sendResponse(r))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  return false;
});

async function applyUiModeFromStorage() {
  const cfg = await chrome.storage.sync.get({ uiMode: DEFAULTS.uiMode });
  await applyUiMode(cfg.uiMode === 'float' ? 'float' : 'sidepanel');
}

/**
 * @param {'float'|'sidepanel'} mode
 */
async function applyUiMode(mode) {
  try {
    await chrome.sidePanel.setPanelBehavior({
      openPanelOnActionClick: mode === 'sidepanel',
    });
  } catch (e) {
    console.warn('[ext] setPanelBehavior', e);
  }
}

async function openUi() {
  const cfg = await chrome.storage.sync.get({ uiMode: DEFAULTS.uiMode });
  if (cfg.uiMode !== 'float') {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (tab && tab.windowId != null) {
      await chrome.sidePanel.open({ windowId: tab.windowId });
    }
    return;
  }
  await openOrFocusFloat();
}

async function restoreFloatWindowId() {
  try {
    const stored = await chrome.storage.session.get({ floatWindowId: null });
    const id = stored.floatWindowId != null ? Number(stored.floatWindowId) : null;
    if (!id) return;
    await chrome.windows.get(id);
    floatWindowId = id;
  } catch (_) {
    floatWindowId = null;
    await chrome.storage.session.set({ floatWindowId: null }).catch(() => {});
  }
}

async function rememberFloatWindowId(id) {
  floatWindowId = id;
  await chrome.storage.session.set({ floatWindowId: id }).catch(() => {});
}

async function openOrFocusFloat() {
  if (floatWindowId != null) {
    try {
      await chrome.windows.update(floatWindowId, { focused: true });
      return;
    } catch (_) {
      floatWindowId = null;
    }
  }
  const win = await chrome.windows.create({
    url: chrome.runtime.getURL('float.html'),
    type: 'popup',
    width: 480,
    height: 640,
    focused: true,
  });
  await rememberFloatWindowId(win.id ?? null);
}

/**
 * Открыть /bots/{id}?symbol=… на том же host, что и WS.
 * @param {string} path например /bots/9b0a979a?symbol=HYPEUSDT
 */
async function openBotPage(path) {
  const cfg = await chrome.storage.sync.get({
    networkMode: DEFAULTS.networkMode,
    serverHost: DEFAULTS.serverHost,
  });
  const mode = inferNetworkMode(cfg.serverHost, cfg.networkMode);
  const host = String(cfg.serverHost || resolveServerHost(mode)).replace(/^https?:\/\//i, '');
  const url = `http://${host}${path.startsWith('/') ? path : `/${path}`}`;
  const tab = await chrome.tabs.create({ url, active: true });
  return { ok: true, tabId: tab.id, url };
}
