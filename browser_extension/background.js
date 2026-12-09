const SERVER_BASE = "http://78.154.103.46:11903";
const BUS_STOP_OFFSET_MIN = 3; // смещение от конечной «Колхозный рынок» до ост. «Детская библиотека»
const HHMM_RE = /\b([01]?\d|2[0-3]):([0-5]\d)\b/g;
const WEEKDAY_KWS = ["будн", "пн-пт", "пн–пт", "рабоч", "weekday", "workday", "mon"];
const WEEKEND_KWS = ["выходн", "сб-вс", "сб–вс", "суббот", "воскрес", "weekend", "sat", "sun"];
const FORWARD_KWS = ["дорогин", "якутов", "иглин", "шакш"];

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
      signal: ctrl.signal,
      headers: {
        Accept: "text/html,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9"
      }
    });
    if (!res.ok) return "";
    const text = await res.text();
    return text.slice(0, 650000);
  } catch (e) {
    return "";
  } finally {
    clearTimeout(tid);
  }
}

function extract2GisInitialState(html) {
  if (!html) return null;
  const m = html.match(/initialState\s*=\s*JSON\.parse\((['"])([\s\S]*?)\1\)\s*;/);
  if (m) {
    try {
      const inner = m[1] === '"' ? JSON.parse(`"${m[2]}"`) : m[2];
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
    for (let i = start; i < Math.min(html.length, start + 600000); i++) {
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

function collectTimesFromObj(root) {
  const wd = [];
  const we = [];
  const gen = [];
  const seen = new WeakSet();

  function walk(node, bucket, depth) {
    if (depth > 14 || node == null) return;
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

function parse2GisHtml(html, offsetMin = 0) {
  if (!html || !html.includes("165")) return null;
  const state = extract2GisInitialState(html);
  if (state) {
    const candidates = [];
    const seen = new WeakSet();

    function search(node, depth) {
      if (depth > 14 || !node || typeof node !== "object" || seen.has(node)) return;
      seen.add(node);
      if (Array.isArray(node)) {
        for (const el of node) search(el, depth + 1);
        return;
      }
      const nameVal = String(
        node.name || node.route_name || node.number || node.short_name || node.routeNumber || ""
      ).trim();
      if (/^(?:автобус\s*)?165$/i.test(nameVal)) {
        const { wd, we, gen } = collectTimesFromObj(node);
        const wdN = normalizeTimes(wd.length >= 4 ? wd : gen, offsetMin);
        const weN = normalizeTimes(we.length >= 4 ? we : (gen.length >= 4 ? gen : wd), offsetMin);
        if (wdN.length >= 4) {
          let score = wdN.length;
          try {
            const blob = JSON.stringify(node).toLowerCase();
            if (FORWARD_KWS.some((k) => blob.includes(k))) score += 25;
            if (blob.includes("детская библиотека")) score += 15;
          } catch (e) {}
          candidates.push({ score, weekdays: wdN, weekends: weN.length >= 4 ? weN : wdN });
        }
      }
      for (const v of Object.values(node)) {
        if (v && typeof v === "object") search(v, depth + 1);
      }
    }

    search(state, 0);
    if (candidates.length) {
      candidates.sort((a, b) => b.score - a.score);
      return { weekdays: candidates[0].weekdays, weekends: candidates[0].weekends };
    }
  }

  // Лёгкий regex-фоллбэк вокруг "165"
  const idx = html.indexOf('"165"');
  if (idx !== -1) {
    const frag = html.slice(Math.max(0, idx - 300), Math.min(html.length, idx + 5000));
    const list = normalizeTimes(frag.match(HHMM_RE) || [], offsetMin);
    if (list.length >= 4) return { weekdays: list, weekends: list };
  }
  return null;
}

function parsePortalHtml(html, offsetMin = BUS_STOP_OFFSET_MIN) {
  if (!html) return null;
  const cleaned = html
    .replace(/<(script|style|noscript)[^>]*>[\s\S]*?<\/\1>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ")
    .trim();

  const weekdaysRaw = [];
  const weekendsRaw = [];
  const forwardGeneric = [];
  const allGeneric = [];

  const chunks = cleaned.split(/(?=(?:будн|выходн|рабоч|пн[–-]пт|сб[–-]вс|колхозн|якутов|дорогино))/i);
  for (let chunk of chunks) {
    if (chunk.length > 3500) chunk = chunk.slice(0, 3500);
    const ctx = chunk.slice(0, 260).toLowerCase();
    const times = chunk.match(HHMM_RE) || [];
    if (ctx.includes("текущее время") && times.length <= 2) continue;
    if (times.length < 3) continue;

    const isReverse =
      (ctx.includes("до колхозн") || ctx.includes("в сторону колхозн") || ctx.includes("→ колхозн")) &&
      !["до якутов", "до дорогино", "до иглино", "→ якутов", "→ дорог", "→ иглин"].some((k) => ctx.includes(k));
    if (isReverse) continue;

    const isForward = FORWARD_KWS.some((k) => ctx.includes(k)) || ctx.includes("колхозный рынок");
    const hasWe = WEEKEND_KWS.some((k) => ctx.includes(k));
    const hasWd = WEEKDAY_KWS.some((k) => ctx.includes(k));

    if (hasWe && !hasWd) weekendsRaw.push(...times);
    else if (hasWd && !hasWe) weekdaysRaw.push(...times);
    else if (isForward) forwardGeneric.push(...times);
    else allGeneric.push(...times);
  }

  const effOffset = cleaned.toLowerCase().includes("расписание остановки детская библиотека") ? 0 : offsetMin;
  const wd = normalizeTimes(
    weekdaysRaw.length ? weekdaysRaw : (forwardGeneric.length ? forwardGeneric : allGeneric),
    effOffset
  );
  const we = normalizeTimes(
    weekendsRaw.length ? weekendsRaw : (forwardGeneric.length ? forwardGeneric : (weekdaysRaw.length ? weekdaysRaw : allGeneric)),
    effOffset
  );
  if (wd.length >= 4) {
    return { weekdays: wd, weekends: we.length >= 4 ? we : wd };
  }
  return null;
}

async function fetchBus165InBackground() {
  // 1) Прямые запросы к 2ГИС (остановка Детская библиотека и маршрут 165)
  const gisTargets = [
    { url: "https://2gis.ru/ufa/station/2393323281055814", offset: 0, label: "2gis" },
    { url: "https://2gis.ru/ufa/route/2393143076755373", offset: BUS_STOP_OFFSET_MIN, label: "2gis" }
  ];
  for (const t of gisTargets) {
    const html = await fetchTextWithTimeout(t.url, 8000);
    const parsed = parse2GisHtml(html, t.offset);
    if (parsed && parsed.weekdays.length >= 4) {
      return { ...parsed, source: t.label };
    }
  }

  // 2) Резервные открытые порталы (bustime.ru / wikiroutes.info) с пересчётом +3 мин до Детской библиотеки
  const portalTargets = [
    { url: "https://bustime.ru/ufa/bus-165/", offset: BUS_STOP_OFFSET_MIN, label: "bustime" },
    { url: "https://ru.busti.me/ufa/bus-165/", offset: BUS_STOP_OFFSET_MIN, label: "bustime" },
    { url: "https://wikiroutes.info/ufa?routes=165", offset: BUS_STOP_OFFSET_MIN, label: "wikiroutes" }
  ];
  for (const t of portalTargets) {
    const html = await fetchTextWithTimeout(t.url, 8000);
    const parsed = parsePortalHtml(html, t.offset);
    if (parsed && parsed.weekdays.length >= 4) {
      return { ...parsed, source: t.label };
    }
  }

  throw new Error("Не удалось загрузить расписание №165 (проверьте интернет/VPN)");
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return false;

  if (msg.type === "BG_SYNC_BUS_165") {
    fetchBus165InBackground()
      .then(async (res) => {
        const srv = await postJson("/api/bus/sync", {
          weekdays: res.weekdays,
          weekends: res.weekends,
          source: "2gis_extension"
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
      source: "2gis_extension"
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
