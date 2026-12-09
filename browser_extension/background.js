const SERVER_BASE = "http://78.154.103.46:11903";
// Точная остановка пользователя по ссылке https://go.2gis.com/OVtvJ («Детская библиотека», ул. Первомайская)
const BUS_STATION_ID = "2393323281055814";
const BUS_STATION_URL = "https://2gis.ru/ufa/station/2393323281055814";
const BUS_PLATFORM_ID = "2393220201841489";
const BUS_PLATFORM_URL =
  "https://2gis.ru/ufa/platform/2393220201841489/56.075855%2C54.817197?m=56.075807%2C54.817246%2F19.65%2Fp%2F0.21";
const BUS_ROUTE_165_ID = "2393143076755373";
const BUS_DIR_165_YAKUTOVA_ID = "2393684141751580";
const HHMM_RE = /\b([01]?\d|2[0-3]):([0-5]\d)\b/g;
const WEEKDAY_KWS = ["будн", "пн-пт", "пн–пт", "рабоч", "weekday", "workday", "mon"];
const WEEKEND_KWS = ["выходн", "сб-вс", "сб–вс", "суббот", "воскрес", "weekend", "sat", "sun"];
// На этой остановке нужный маршрут 165 в 2ГИС подписан как «Якутова» (едет через Дорогино/Шакшу)
const TARGET_DIR_KWS = ["якутов", "дорогин", "шакш", "иглин"];

// Ожидающий промис для фоновой вкладки синхронизации (active: false)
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
    const m = String(item || "").match(/\b([01]?\d|2[0-3]):([0-5]\d)\b/);
    if (!m) continue;
    const tot = parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
    if (tot >= 300 && tot <= 1435) set.add(tot);
  }
  return Array.from(set)
    .sort((a, b) => a - b)
    .map((t) => `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`);
}

async function fetchTextWithTimeout(url, timeoutMs = 7000) {
  const ctrl = new AbortController();
  const tid = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(url, {
      method: "GET",
      redirect: "follow",
      signal: ctrl.signal,
      headers: {
        Accept: "text/html,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9"
      }
    });
    if (!res.ok) return "";
    const text = await res.text();
    return text.slice(0, 750000);
  } catch (e) {
    return "";
  } finally {
    clearTimeout(tid);
  }
}

function decodeJsSingleQuoted(str) {
  return str
    .replace(/\\'/g, "'")
    .replace(/\\"/g, '"')
    .replace(/\\\\/g, "\\");
}

function extract2GisInitialState(html) {
  if (!html) return null;
  const startMarkerSingle = "initialState = JSON.parse('";
  const sIdx = html.indexOf(startMarkerSingle);
  if (sIdx !== -1) {
    let i = sIdx + startMarkerSingle.length;
    let esc = false;
    while (i < html.length && i < sIdx + 700000) {
      const ch = html[i];
      if (esc) esc = false;
      else if (ch === "\\") esc = true;
      else if (ch === "'") break;
      i++;
    }
    try {
      const rawJson = decodeJsSingleQuoted(html.slice(sIdx + startMarkerSingle.length, i));
      const obj = JSON.parse(rawJson);
      if (obj && typeof obj === "object") return obj;
    } catch (e) {}
  }

  const m = html.match(/initialState\s*=\s*JSON\.parse\("([\s\S]*?)"\)\s*;/);
  if (m) {
    try {
      const inner = JSON.parse(`"${m[1]}"`);
      const obj = JSON.parse(inner);
      if (obj && typeof obj === "object") return obj;
    } catch (e) {}
  }
  return null;
}

function collectSingleBranchTimes(root) {
  const wd = [];
  const we = [];
  const gen = [];
  const seen = new WeakSet();

  function walk(node, bucket, depth) {
    if (depth > 12 || node == null) return;
    if (typeof node === "string") {
      const matches = node.match(HHMM_RE);
      if (matches && matches.length) {
        if (bucket === "weekday") wd.push(...matches);
        else if (bucket === "weekend") we.push(...matches);
        else gen.push(...matches);
      }
      return;
    }
    if (typeof node !== "object" || seen.has(node)) return;
    seen.add(node);
    if (Array.isArray(node)) {
      for (const el of node) walk(el, bucket, depth + 1);
      return;
    }
    let localBucket = bucket;
    const meta = [node.title, node.name, node.label, node.day_type, node.type, node.comment]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    if (WEEKEND_KWS.some((k) => meta.includes(k))) localBucket = "weekend";
    else if (WEEKDAY_KWS.some((k) => meta.includes(k))) localBucket = "weekday";

    for (const [k, v] of Object.entries(node)) {
      const kl = k.toLowerCase();
      if (kl === "updated_at" || kl === "timestamp" || kl === "created_at" || kl === "current_time") continue;
      let childBucket = localBucket;
      if (WEEKEND_KWS.some((w) => kl.includes(w))) childBucket = "weekend";
      else if (WEEKDAY_KWS.some((w) => kl.includes(w))) childBucket = "weekday";
      walk(v, childBucket, depth + 1);
    }
  }

  walk(root, "generic", 0);
  return { wd, we, gen };
}

function isReverseToMarket(destText) {
  const low = String(destText || "").toLowerCase();
  if (!low) return false;
  if (/(?:до|→|->|-|—)\s*колхозн/i.test(low)) return true;
  if (low.includes("колхозн") && !TARGET_DIR_KWS.some((k) => low.includes(k))) return true;
  return false;
}

function parse2GisHtml(html) {
  if (!html || !html.includes("165")) return null;
  const state = extract2GisInitialState(html);
  if (!state) return null;

  const candidates = [];
  const seen = new WeakSet();

  function search(node, depth, insideTarget) {
    if (depth > 14 || !node || typeof node !== "object" || seen.has(node)) return;
    seen.add(node);
    if (Array.isArray(node)) {
      for (const el of node) search(el, depth + 1, insideTarget);
      return;
    }

    const idStr = String(node.id || node.platform_id || node.station_id || "");
    const isTargetStop = insideTarget || idStr.includes(BUS_PLATFORM_ID) || idStr.includes(BUS_STATION_ID);
    const nameVal = String(
      node.name || node.route_name || node.number || node.short_name || node.routeNumber || ""
    ).trim();

    if (/^(?:автобус\s*)?165$/i.test(nameVal) || idStr === BUS_ROUTE_165_ID || idStr === BUS_DIR_165_YAKUTOVA_ID) {
      const subBranches = [];
      for (const key of ["directions", "variants", "branches", "schedules", "items"]) {
        if (Array.isArray(node[key]) && node[key].length > 0 && typeof node[key][0] === "object") {
          subBranches.push(...node[key]);
        }
      }
      const units = subBranches.length > 0 ? subBranches : [node];

      for (const unit of units) {
        const destStr = [
          unit.direction, unit.to_name, unit.destination, unit.target,
          unit.title, unit.subtitle, node.direction, node.to_name, node.destination
        ].filter(Boolean).join(" ");

        if (isReverseToMarket(destStr)) continue;

        const { wd, we, gen } = collectSingleBranchTimes(unit);
        const wdN = normalizeTimes(wd.length >= 4 ? wd : gen);
        const weN = normalizeTimes(we.length >= 4 ? we : (gen.length >= 4 ? gen : wd));
        if (wdN.length < 4 || wdN.length > 65) continue;

        let score = 10;
        const unitBlob = (destStr + " " + JSON.stringify(unit).slice(0, 1400)).toLowerCase();
        if (isTargetStop || unitBlob.includes(BUS_PLATFORM_ID) || unitBlob.includes(BUS_STATION_ID)) score += 60;
        if (unitBlob.includes(BUS_DIR_165_YAKUTOVA_ID) || unitBlob.includes("якутов")) score += 55;
        if (TARGET_DIR_KWS.some((k) => unitBlob.includes(k))) score += 35;
        candidates.push({ score, weekdays: wdN, weekends: weN.length >= 4 ? weN : wdN });
      }
    }

    for (const v of Object.values(node)) {
      if (v && typeof v === "object") search(v, depth + 1, isTargetStop);
    }
  }

  search(state, 0, false);
  if (!candidates.length) return null;
  candidates.sort((a, b) => b.score - a.score);
  return { weekdays: candidates[0].weekdays, weekends: candidates[0].weekends };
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

    // Открываем точную остановку 2ГИС в НЕАКТИВНОЙ фоновой вкладке (active: false),
    // чтобы не перекрывать PWA чёрным экраном в Kiwi Browser!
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
          reject(new Error("2ГИС не отдал расписание (проверьте VPN/сеть)"));
        }
      }, 22000);

      pendingBgTabSync = { tabId, timer, resolve, reject };
    });
  });
}

async function fetchBus165Smart() {
  // 1) Быстрая попытка забрать из SSR initialState 2ГИС (без сдвигов времени)
  for (const url of [BUS_PLATFORM_URL, BUS_STATION_URL]) {
    const html = await fetchTextWithTimeout(url, 6500);
    const parsed = parse2GisHtml(html);
    if (parsed && parsed.weekdays.length >= 4) {
      return { ...parsed, source: "2gis_extension" };
    }
  }

  // 2) Надёжный фоллбэк: неактивная фоновая вкладка 2ГИС (active: false) с перехватом XHR + DOM вкладки «Расписание»
  return await syncViaInactiveBackgroundTab();
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return false;

  if (msg.type === "BG_SYNC_BUS_165") {
    fetchBus165Smart()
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
          count: res.weekdays.length,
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

    // Если это ответ от нашей неактивной фоновой вкладки — резолвим ожидающий BG_SYNC_BUS_165 и закрываем вкладку
    if (pendingBgTabSync && (senderTabId === pendingBgTabSync.tabId || senderTabId != null)) {
      const pending = pendingBgTabSync;
      pendingBgTabSync = null;
      clearTimeout(pending.timer);
      closeTabSafe(pending.tabId);
      if (wd.length >= 4) {
        pending.resolve({ weekdays: wd, weekends: we, source: "2gis_extension" });
        sendResponse({ ok: true });
        return false;
      }
      pending.reject(new Error("На остановке не найдены рейсы №165"));
      sendResponse({ ok: false, error: "Мало рейсов" });
      return false;
    }

    // Обычная отправка, если пользователь открыл вкладку 2ГИС#autosync вручную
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
