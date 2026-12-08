/**
 * Адреса API trading-platform (host:port без схемы).
 *
 * Как на старой platform:
 *   lan — Wi‑Fi/LAN дома (локальный IP ПК)
 *   wan — снаружи по белому IP (роутер: TCP 8090 → этот ПК)
 *
 * При смене IP дома/у провайдера поправь значения здесь и перезагрузи расширение.
 */
const EXT_ENDPOINTS = {
  lan: '192.168.1.139:8090',
  wan: '178.136.102.77:8090',
};

/**
 * @param {'lan'|'wan'|string|undefined} networkMode
 * @returns {'lan'|'wan'}
 */
function normalizeNetworkMode(networkMode) {
  // По умолчанию — внешняя (телефон вне дома); lan только явно.
  return networkMode === 'lan' ? 'lan' : 'wan';
}

/**
 * @param {'lan'|'wan'|string|undefined} networkMode
 * @returns {string} host:port
 */
function resolveServerHost(networkMode) {
  return normalizeNetworkMode(networkMode) === 'wan' ? EXT_ENDPOINTS.wan : EXT_ENDPOINTS.lan;
}

/**
 * Миграция: свободный serverHost → lan/wan.
 * @param {string|undefined} serverHost
 * @param {string|undefined} networkMode
 * @returns {'lan'|'wan'}
 */
function inferNetworkMode(serverHost, networkMode) {
  if (networkMode === 'wan' || networkMode === 'lan') {
    return networkMode;
  }
  const h = String(serverHost || '');
  if (/^192\.168\.|^10\.|^127\.0\.0\.1/i.test(h)) {
    return 'lan';
  }
  return 'wan';
}
