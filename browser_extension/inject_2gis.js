(() => {
  if (window.__UFA165_HOOK_INSTALLED__) return;
  window.__UFA165_HOOK_INSTALLED__ = true;

  const MSG_SOURCE = "ufa165_2gis_hook";
  const BUS_ROUTE_165_ID = "2393143076755373";
  const BUS_DIR_165_YAKUTOVA_ID = "2393684141751580";
  const SCHEDULE_KEYS = ["schedule", "schedules", "departures", "timetable", "times", "precise_schedule"];
  const WEEKDAY_KWS = ["будн", "пн-пт", "пн–пт", "рабоч", "weekday", "workday", "mon"];
  const WEEKEND_KWS = ["выходн", "сб-вс", "сб–вс", "суббот", "воскрес", "weekend", "sat", "sun"];
  const FORWARD_KWS = ["якутов", "дорогин", "иглин", "шакш"];

  function normalizeExactTimes(rawList) {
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

  // Извлекаем время СТРОГО из структурированных полей расписания (schedule / departures / timetable), а НЕ по всему JSON!
  function collectStructuredTimes(root) {
    const wd = [];
    const we = [];
    const gen = [];
    const seen = new WeakSet();

    function extractValues(val, bucket, depth) {
      if (depth > 8 || val == null) return;
      if (typeof val === "string") {
        if (/^\s*([01]?\d|2[0-3]):([0-5]\d)\s*$/.test(val)) {
          if (bucket === "weekday") wd.push(val.trim());
          else if (bucket === "weekend") we.push(val.trim());
          else gen.push(val.trim());
        }
        return;
      }
      if (typeof val !== "object" || seen.has(val)) return;
      seen.add(val);
      if (Array.isArray(val)) {
        for (const el of val) extractValues(el, bucket, depth + 1);
        return;
      }
      let b = bucket;
      const meta = [val.title, val.name, val.label, val.day_type, val.type].filter(Boolean).join(" ").toLowerCase();
      if (WEEKEND_KWS.some((k) => meta.includes(k))) b = "weekend";
      else if (WEEKDAY_KWS.some((k) => meta.includes(k))) b = "weekday";
      for (const [k, v] of Object.entries(val)) {
        const kl = k.toLowerCase();
        if (kl === "time" || kl === "departure_time" || kl === "start_time" || SCHEDULE_KEYS.includes(kl) || Array.isArray(v)) {
          let cb = b;
          if (WEEKEND_KWS.some((w) => kl.includes(w))) cb = "weekend";
          else if (WEEKDAY_KWS.some((w) => kl.includes(w))) cb = "weekday";
          extractValues(v, cb, depth + 1);
        }
      }
    }

    function walkForScheduleKeys(node, depth) {
      if (depth > 10 || !node || typeof node !== "object" || seen.has(node)) return;
      seen.add(node);
      if (Array.isArray(node)) {
        for (const el of node) walkForScheduleKeys(el, depth + 1);
        return;
      }
      for (const [k, v] of Object.entries(node)) {
        const kl = k.toLowerCase();
        if (SCHEDULE_KEYS.includes(kl)) {
          extractValues(v, "generic", 0);
        } else if (v && typeof v === "object") {
          walkForScheduleKeys(v, depth + 1);
        }
      }
    }

    walkForScheduleKeys(root, 0);
    return {
      wd: normalizeExactTimes(wd),
      we: normalizeExactTimes(we),
      gen: normalizeExactTimes(gen)
    };
  }

  function isReverseToMarket(destText) {
    const low = String(destText || "").toLowerCase();
    if (!low) return false;
    if (/(?:до|→|->|-|—)\s*колхозн/i.test(low)) return true;
    if (low.includes("колхозн") && !FORWARD_KWS.some((k) => low.includes(k))) return true;
    return false;
  }

  function findRoute165StructuredSchedule(obj, urlHint = "") {
    const candidates = [];
    const seen = new WeakSet();
    const urlIs165 = urlHint.includes(BUS_ROUTE_165_ID) || urlHint.includes(BUS_DIR_165_YAKUTOVA_ID);

    function search(node, depth) {
      if (depth > 12 || !node || typeof node !== "object" || seen.has(node)) return;
      seen.add(node);
      if (Array.isArray(node)) {
        for (const el of node) search(el, depth + 1);
        return;
      }

      const idStr = String(node.id || node.route_id || node.direction_id || "");
      const nameVal = String(
        node.name || node.route_name || node.number || node.short_name || node.routeNumber || ""
      ).trim();

      const is165 =
        /^(?:автобус\s*)?165$/i.test(nameVal) ||
        idStr === BUS_ROUTE_165_ID ||
        idStr === BUS_DIR_165_YAKUTOVA_ID;

      if (is165) {
        const destStr = [node.direction, node.to_name, node.destination, node.title].filter(Boolean).join(" ");
        if (!isReverseToMarket(destStr)) {
          const { wd, we, gen } = collectStructuredTimes(node);
          const finalWd = wd.length >= 4 ? wd : gen;
          const finalWe = we.length >= 4 ? we : (gen.length >= 4 ? gen : finalWd);
          if (finalWd.length >= 4 && finalWd.length <= 65) {
            let score = finalWd.length;
            const s = destStr.toLowerCase();
            if (s.includes("якутов") || idStr === BUS_DIR_165_YAKUTOVA_ID) score += 60;
            if (FORWARD_KWS.some((k) => s.includes(k))) score += 25;
            candidates.push({ score, weekdays: finalWd, weekends: finalWe });
          }
        }
      }

      for (const v of Object.values(node)) {
        if (v && typeof v === "object") search(v, depth + 1);
      }
    }

    search(obj, 0);
    if (candidates.length) {
      candidates.sort((a, b) => b.score - a.score);
      return { weekdays: candidates[0].weekdays, weekends: candidates[0].weekends };
    }

    if (urlIs165) {
      const { wd, we, gen } = collectStructuredTimes(obj);
      const finalWd = wd.length >= 4 ? wd : gen;
      const finalWe = we.length >= 4 ? we : (gen.length >= 4 ? gen : finalWd);
      if (finalWd.length >= 4 && finalWd.length <= 65) {
        return { weekdays: finalWd, weekends: finalWe };
      }
    }
    return null;
  }

  function inspectApiPayload(text, via, urlHint = "") {
    if (!text || text.length > 4_000_000) return;
    // Перехватываем только XHR/fetch ответы расписания/транспорта 2ГИС (НЕ случайный initialState)
    const isTransportApi =
      /schedule|timetable|departure|transport|route|platform|station/i.test(urlHint) ||
      urlHint.includes(BUS_ROUTE_165_ID) ||
      urlHint.includes(BUS_DIR_165_YAKUTOVA_ID);
    if (!isTransportApi) return;

    try {
      const json = JSON.parse(text);
      const found = findRoute165StructuredSchedule(json, urlHint);
      if (found && found.weekdays.length >= 4) {
        window.postMessage(
          {
            source: MSG_SOURCE,
            via,
            weekdays: found.weekdays,
            weekends: found.weekends && found.weekends.length >= 4 ? found.weekends : found.weekdays
          },
          "*"
        );
      }
    } catch (e) {}
  }

  const origFetch = window.fetch;
  if (typeof origFetch === "function") {
    window.fetch = function (...args) {
      const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
      const p = origFetch.apply(this, args);
      if (/2gis\.(ru|com)/i.test(url) || url.startsWith("/")) {
        p.then((resp) => {
          try {
            resp.clone().text().then((txt) => inspectApiPayload(txt, "fetch", url)).catch(() => {});
          } catch (e) {}
        }).catch(() => {});
      }
      return p;
    };
  }

  const OrigXHR = window.XMLHttpRequest;
  if (OrigXHR && OrigXHR.prototype) {
    const origOpen = OrigXHR.prototype.open;
    const origSend = OrigXHR.prototype.send;
    OrigXHR.prototype.open = function (method, url, ...rest) {
      this.__ufaUrl = String(url || "");
      return origOpen.call(this, method, url, ...rest);
    };
    OrigXHR.prototype.send = function (...args) {
      this.addEventListener("load", function () {
        try {
          if (/2gis\.(ru|com)/i.test(this.__ufaUrl) || this.__ufaUrl.startsWith("/")) {
            if (typeof this.responseText === "string") {
              inspectApiPayload(this.responseText, "xhr", this.__ufaUrl);
            }
          }
        } catch (e) {}
      });
      return origSend.apply(this, args);
    };
  }
})();
