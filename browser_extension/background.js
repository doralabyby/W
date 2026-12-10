const SERVER_BASE = "http://78.154.103.46:11903";
// Точная остановка пользователя по ссылке https://go.2gis.com/OVtvJ («Детская библиотека», ул. Первомайская)
const BUS_STATION_ID = "2393323281055814";
const BUS_PLATFORM_ID = "2393220201841489";
const BUS_PLATFORM_URL =
  "https://2gis.ru/ufa/platform/2393220201841489/56.075855%2C54.817197?m=56.075807%2C54.817246%2F19.65%2Fp%2F0.21";

let pendingBgTabSync = null;

async function postJson(path, payload) {
  const res = await fetch(`${SERVER_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  const text = await res.text();
  let data = null;
  try {
    data = JSON.parse(text);
  } catch (e) {
    data = { raw: text };
  }
  if (!res.ok) {
    throw new Error((data && data.error) || `HTTP ${res.status}`);
  }
  return data;
}

function normalizeTimes(rawList) {
  const set = new Set();
  for (const item of rawList || []) {
    const m = String(item || "").match(/^\s*([01]?\d|2[0-3]):([0-5]\d)\s*$/);
    if (!m) continue;
    const tot = parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
    if (tot >= 360 && tot <= 1410) set.add(tot);
  }
  return Array.from(set)
    .sort((a, b) => a - b)
    .map((t) => `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`);
}

function closeTabSafe(tabId) {
  if (typeof tabId === "number") {
    chrome.tabs.remove(tabId).catch(() => {});
  }
}

function syncViaInactiveBackgroundTab() {
  return new Promise((resolve, reject) => {
    if (pendingBgTabSync) {
      try {
        clearTimeout(pendingBgTabSync.timer);
        closeTabSafe(pendingBgTabSync.tabId);
      } catch (e) {}
      pendingBgTabSync = null;
    }

    // Открываем точную остановку в неактивной фоновой вкладке (active: false),
    // чтобы inject_2gis.js + content_2gis.js забрали ближайшие или полные рейсы маршрута 165
    // для умного слияния (merge) на сервере.
    const targetUrl = `${BUS_PLATFORM_URL}#autosync`;
    chrome.tabs.create({ url: targetUrl, active: false }, (tab) => {
      if (chrome.runtime.lastError || !tab || typeof tab.id !== "number") {
        reject(new Error("Не удалось открыть фоновую вкладку 2ГИС"));
        return;
      }

      const tabId = tab.id;
      const timer = setTimeout(() => {
        if (pendingBgTabSync && pendingBgTabSync.tabId === tabId) {
          pendingBgTabSync = null;
          closeTabSafe(tabId);
          reject(new Error("Таймаут загрузки рейсов из 2ГИС"));
        }
      }, 20000);

      pendingBgTabSync = { tabId, timer, resolve, reject };
    });
  });
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return false;

  if (msg.type === "BG_SYNC_BUS_165") {
    syncViaInactiveBackgroundTab()
      .then(async (res) => {
        const srv = await postJson("/api/bus/sync", {
          weekdays: res.weekdays,
          weekends: res.weekends,
          source: "2gis_extension",
          station_id: BUS_STATION_ID
        });
        sendResponse({
          ok: true,
          bus_165: (srv && srv.bus_165) || null,
          merged: Boolean(srv && srv.merged),
          synced_count: res.weekdays.length,
          count: (srv && srv.bus_165 && srv.bus_165.weekdays && srv.bus_165.weekdays.length) || res.weekdays.length,
          source: "2gis_extension"
        });
      })
      .catch((err) => {
        sendResponse({ ok: false, error: err.message || "Ошибка синхронизации 2ГИС" });
      });
    return true;
  }

  if (msg.type === "SYNC_ALGA") {
    postJson("/api/alga/sync", { balance: msg.balance })
      .then((data) => sendResponse({ ok: true, data }))
      .catch((err) => sendResponse({ ok: false, error: err.message }));
    return true;
  }

  if (msg.type === "SYNC_BUS") {
    const wd = normalizeTimes(msg.weekdays || []);
    const we = normalizeTimes(msg.weekends && msg.weekends.length ? msg.weekends : wd);
    const senderTabId = sender && sender.tab ? sender.tab.id : null;

    // Принимаем от 4 реальных рейсов (ближайшие 6–12 из 2ГИС или полный день) — сервер сделает умное слияние!
    if (wd.length < 4) {
      sendResponse({ ok: false, error: "Недостаточно рейсов из 2ГИС" });
      return false;
    }

    if (pendingBgTabSync && (senderTabId === pendingBgTabSync.tabId || senderTabId != null)) {
      const pending = pendingBgTabSync;
      pendingBgTabSync = null;
      clearTimeout(pending.timer);
      closeTabSafe(pending.tabId);
      pending.resolve({ weekdays: wd, weekends: we, source: "2gis_extension" });
      sendResponse({ ok: true });
      return false;
    }

    postJson("/api/bus/sync", {
      weekdays: wd,
      weekends: we,
      source: "2gis_extension",
      station_id: BUS_STATION_ID
    })
      .then((data) => {
        closeTabSafe(senderTabId);
        sendResponse({ ok: true, data });
      })
      .catch((err) => sendResponse({ ok: false, error: err.message }));
    return true;
  }

  if (msg.type === "CLOSE_TAB") {
    if (sender && sender.tab && typeof sender.tab.id === "number") {
      closeTabSafe(sender.tab.id);
    }
    sendResponse({ ok: true });
    return false;
  }

  return false;
});
