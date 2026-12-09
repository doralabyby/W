const SERVER_BASE = "http://78.154.103.46:11903";
// Точная остановка пользователя по ссылке https://go.2gis.com/OVtvJ (Детская библиотека, Уфа)
const BUS_STATION_ID = "2393323281055814";
const BUS_STATION_URL = "https://2gis.ru/ufa/station/2393323281055814";
const BUS_PLATFORM_ID = "2393220201841489";
const BUS_PLATFORM_URL =
  "https://2gis.ru/ufa/platform/2393220201841489/56.075855%2C54.817197?m=56.075807%2C54.817246%2F19.65%2Fp%2F0.21";
const BUS_SHORT_URL = "https://go.2gis.com/OVtvJ";
const BUS_STOP_OFFSET_MIN = 3; // смещение от конечной «Колхозный рынок» до ост. «Детская библиотека»
const HHMM_RE = /\b([01]?\d|2[0-3]):([0-5]\d)\b/g;
const WEEKDAY_KWS = ["будн", "пн-пт", "пн–пт", "рабоч", "weekday", "workday", "mon"];
const WEEKEND_KWS = ["выходн", "сб-вс", "сб–вс", "суббот", "воскрес", "weekend", "sat", "sun"];
const TARGET_DIR_KWS = ["дорогин", "шакш", "иглин", "якутов"];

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

function normalizeTimes(rawList, offsetMin = 0) {
  const set = new Set();
  for (const item of rawList || []) {
    const m = String(item || "").match(/\b([01]?\d|2[0-3]):([0-5]\d)\b/);
    if (!m) continue;
    let tot = parseInt(m[1], 10) * 60 + parseInt(m[2], 10) + offsetMin;
    tot = ((tot % 1440) + 1440) % 1440;
    if (tot >= 300 && tot <= 1435) set.add(tot);
  }
  return Array.from(set)
    .sort((a, b) => a - b)
    .map((t) => `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`);
}

async function fetchTextWithTimeout(url, timeoutMs = 8500) {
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

  for (const marker of ["window.__INITIAL_STATE__", "var initialState"]) {
    const idx = html.indexOf(marker);
    if (idx === -1) continue;
    const eq = html.indexOf("=", idx);
    const start = eq !== -1 ? html.indexOf("{", eq) : -1;
    if (start === -1 || start - eq > 40) continue;
    let depth = 0;
    let inStr = false;
    let esc = false;
    for (let i = start; i < Math.min(html.length, start + 650000); i++) {
      const ch = html[i];
      if (inStr) {
        if (esc) esc = false;
        else if (ch === "\\") esc = true;
        else if (ch === '"') inStr = false;
      } else {
        if (ch === '"') inStr = true;
        else if (ch === "{") depth++;
        else if (ch === "}") {
          depth--;
          if (depth === 0) {
            try {
              const obj = JSON.parse(html.slice(start, i + 1));
              if (obj && typeof obj === "object") return obj;
            } catch (e) {}
            break;
          }
        }
      }
    }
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
  // Исключаем обратное направление (в сторону Колхозного рынка)
  if (/(?:до|→|->|-|—)\s*колхозн/i.test(low)) return true;
  if (low.includes("колхозн") && !TARGET_DIR_KWS.some((k) => low.includes(k))) return true;
  return false;
}

function parse2GisHtml(html, offsetMin = 0) {
  if (!html || !html.includes("165")) return null;
  const state = extract2GisInitialState(html);
  if (state) {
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
      if (/^(?:автобус\s*)?165$/i.test(nameVal)) {
        const subBranches = [];
        for (const key of ["directions", "variants", "branches", "schedules", "items"]) {
          if (Array.isArray(node[key]) && node[key].length > 0 && typeof node[key][0] === "object") {
            subBranches.push(...node[key]);
          }
        }
        const units = subBranches.length > 0 ? subBranches : [node];

        for (const unit of units) {
          let destStr = "";
          try {
            destStr = [
              unit.direction,
              unit.to_name,
              unit.destination,
              unit.target,
              unit.title,
              unit.subtitle,
              unit.description,
              node.direction,
              node.to_name,
              node.destination
            ]
              .filter(Boolean)
              .join(" ");
          } catch (e) {}

          if (isReverseToMarket(destStr)) continue;

          const { wd, we, gen } = collectSingleBranchTimes(unit);
          const wdN = normalizeTimes(wd.length >= 4 ? wd : gen, offsetMin);
          const weN = normalizeTimes(we.length >= 4 ? we : (gen.length >= 4 ? gen : wd), offsetMin);
          if (wdN.length < 4 || wdN.length > 60) continue;

          let score = 10;
          const unitBlob = (destStr + " " + JSON.stringify(unit).slice(0, 1400)).toLowerCase();
          if (isTargetStop || unitBlob.includes(BUS_PLATFORM_ID) || unitBlob.includes(BUS_STATION_ID)) score += 60;
          if (TARGET_DIR_KWS.some((k) => unitBlob.includes(k))) score += 45;
          if (unitBlob.includes("детская библиотека") || unitBlob.includes("первомайск")) score += 20;
          if (wdN.length >= 8 && wdN.length <= 52) score += 15;

          candidates.push({
            score,
            weekdays: wdN,
            weekends: weN.length >= 4 ? weN : wdN
          });
        }
      }

      for (const v of Object.values(node)) {
        if (v && typeof v === "object") search(v, depth + 1, isTargetStop);
      }
    }

    search(state, 0, false);
    if (candidates.length) {
      candidates.sort((a, b) => b.score - a.score);
      return { weekdays: candidates[0].weekdays, weekends: candidates[0].weekends };
    }
  }
  return null;
}

function parseBustimeForwardHtml(html, offsetMin = BUS_STOP_OFFSET_MIN) {
  if (!html) return null;
  const cleaned = html
    .replace(/<(script|style|noscript)[^>]*>[\s\S]*?<\/\1>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ")
    .trim();

  // На bustime.ru первый блок рейсов сразу после «Колхозный рынок» до «Детская библиотека» — это направление в Дорогино/Иглино
  const mForward = cleaned.match(/Колхозный рынок([\s\S]{30,2200}?)Детская библиотека/i);
  if (mForward) {
    const times = mForward[1].match(HHMM_RE) || [];
    const norm = normalizeTimes(times, offsetMin);
    if (norm.length >= 6 && norm.length <= 60) {
      return { weekdays: norm, weekends: norm };
    }
  }

  // Общий резервный разбор одной ветки
  const candidates = [];
  const chunks = cleaned.split(/(?=(?:будн|выходн|рабоч|пн[–-]пт|сб[–-]вс|направлен|дорогино|шакш|иглин|колхозн))/i);
  let bestWd = [];
  let bestWe = [];
  for (let chunk of chunks) {
    if (chunk.length > 2600) chunk = chunk.slice(0, 2600);
    const ctx = chunk.slice(0, 220).toLowerCase();
    const times = chunk.match(HHMM_RE) || [];
    if (ctx.includes("текущее время") && times.length <= 2) continue;
    if (times.length < 4) continue;
    if (isReverseToMarket(ctx)) continue;

    const effOffset = cleaned.toLowerCase().includes("расписание остановки детская библиотека") ? 0 : offsetMin;
    const norm = normalizeTimes(times, effOffset);
    if (norm.length < 4 || norm.length > 60) continue;

    const hasWe = WEEKEND_KWS.some((k) => ctx.includes(k));
    const hasWd = WEEKDAY_KWS.some((k) => ctx.includes(k));
    const hasTarget = TARGET_DIR_KWS.some((k) => ctx.includes(k));

    if (hasWe && !hasWd && (!bestWe.length || hasTarget)) {
      bestWe = norm;
    } else if (hasWd && !hasWe && (!bestWd.length || hasTarget)) {
      bestWd = norm;
    } else {
      candidates.push({ score: (hasTarget ? 40 : 10) + Math.min(norm.length, 48), times: norm });
    }
  }

  if (bestWd.length >= 4) {
    return { weekdays: bestWd, weekends: bestWe.length >= 4 ? bestWe : bestWd };
  }
  if (candidates.length) {
    candidates.sort((a, b) => b.score - a.score);
    const single = candidates[0].times;
    return { weekdays: single, weekends: bestWe.length >= 4 ? bestWe : single };
  }
  return null;
}

async function fetchBus165InBackground() {
  // 1) Прямые URL остановки/платформы 2ГИС из https://go.2gis.com/OVtvJ
  const gisTargets = [
    { url: BUS_STATION_URL, offset: 0, label: "2gis" },
    { url: BUS_PLATFORM_URL, offset: 0, label: "2gis" },
    { url: BUS_SHORT_URL, offset: 0, label: "2gis" }
  ];
  for (const t of gisTargets) {
    const html = await fetchTextWithTimeout(t.url, 8000);
    const parsed = parse2GisHtml(html, t.offset);
    if (parsed && parsed.weekdays.length >= 4) {
      return { ...parsed, source: t.label };
    }
  }

  // 2) Резервные открытые порталы (bustime.ru / wikiroutes.info) — строго прямая ветка Колхозный рынок -> Детская библиотека -> Дорогино
  const portalTargets = [
    { url: "https://bustime.ru/ufa/bus-165/", offset: BUS_STOP_OFFSET_MIN, label: "bustime" },
    { url: "https://ru.busti.me/ufa/bus-165/", offset: BUS_STOP_OFFSET_MIN, label: "bustime" },
    { url: "https://wikiroutes.info/ufa?routes=165", offset: BUS_STOP_OFFSET_MIN, label: "wikiroutes" }
  ];
  for (const t of portalTargets) {
    const html = await fetchTextWithTimeout(t.url, 8000);
    const parsed = parseBustimeForwardHtml(html, t.offset);
    if (parsed && parsed.weekdays.length >= 4) {
      return { ...parsed, source: t.label };
    }
  }

  throw new Error("2ГИС/Bustime недоступны (отключите VPN для 2ГИС)");
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return false;

  if (msg.type === "BG_SYNC_BUS_165") {
    fetchBus165InBackground()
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
          source: res.source
        });
      })
      .catch((err) => {
        sendResponse({ ok: false, error: err.message || "Ошибка синхронизации" });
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
    postJson("/api/bus/sync", {
      weekdays: msg.weekdays || [],
      weekends: msg.weekends || [],
      source: "2gis_extension",
      station_id: BUS_STATION_ID
    })
      .then((data) => sendResponse({ ok: true, data }))
      .catch((err) => sendResponse({ ok: false, error: err.message }));
    return true;
  }

  if (msg.type === "CLOSE_TAB") {
    if (sender && sender.tab && typeof sender.tab.id === "number") {
      chrome.tabs.remove(sender.tab.id).catch(() => {});
    }
    sendResponse({ ok: true });
    return false;
  }

  return false;
});
