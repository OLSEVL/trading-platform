/** Страница настроек расширения Impulse Signals. */

async function load() {
  const cfg = await chrome.storage.sync.get({
    networkMode: 'wan',
    serverHost: EXT_ENDPOINTS.wan,
    uiMode: 'sidepanel',
    soundEnabled: true,
    showReasonLine: true,
  });
  const mode = inferNetworkMode(cfg.serverHost, cfg.networkMode);
  document.querySelectorAll('input[name="networkMode"]').forEach((el) => {
    el.checked = el.value === mode;
  });
  document.querySelectorAll('input[name="uiMode"]').forEach((el) => {
    el.checked = el.value === (cfg.uiMode === 'float' ? 'float' : 'sidepanel');
  });
  const raw = String(cfg.serverHost || '').trim();
  const presets = new Set([EXT_ENDPOINTS.lan, EXT_ENDPOINTS.wan, '127.0.0.1:8090', '']);
  document.getElementById('serverHost').value =
    (!raw || presets.has(raw)) ? resolveServerHost(mode) : raw;

  // При смене сети подставляем пресет, если host не кастомный
  document.querySelectorAll('input[name="networkMode"]').forEach((el) => {
    el.onchange = () => {
      const m = el.value === 'lan' ? 'lan' : 'wan';
      const cur = String(document.getElementById('serverHost').value || '').trim();
      if (!cur || presets.has(cur)) {
        document.getElementById('serverHost').value = resolveServerHost(m);
      }
    };
  });
  document.getElementById('soundEnabled').checked = cfg.soundEnabled !== false;
  document.getElementById('showReasonLine').checked = cfg.showReasonLine !== false;
}

document.getElementById('btn-save').onclick = async () => {
  const modeEl = document.querySelector('input[name="networkMode"]:checked');
  const uiEl = document.querySelector('input[name="uiMode"]:checked');
  const networkMode = modeEl && modeEl.value === 'wan' ? 'wan' : 'lan';
  const typed = String(document.getElementById('serverHost').value || '').trim();
  const presets = new Set([EXT_ENDPOINTS.lan, EXT_ENDPOINTS.wan, '127.0.0.1:8090', '']);
  const serverHost = typed && !presets.has(typed) ? typed : resolveServerHost(networkMode);
  document.getElementById('serverHost').value = serverHost;
  const uiMode = uiEl && uiEl.value === 'float' ? 'float' : 'sidepanel';
  await chrome.storage.sync.set({
    networkMode,
    serverHost,
    uiMode,
    soundEnabled: document.getElementById('soundEnabled').checked,
    showReasonLine: document.getElementById('showReasonLine').checked,
  });
  await chrome.runtime.sendMessage({ type: 'ext:apply-ui-mode', mode: uiMode }).catch(() => {});
  document.getElementById('msg').textContent = `Сохранено · ws://${serverHost}/extension-live`;
};

document.getElementById('btn-open').onclick = async () => {
  await chrome.runtime.sendMessage({ type: 'ext:open-ui' }).catch(() => {});
};

load();
