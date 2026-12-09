(() => {
  if (window.__UFA165_HOOK_INSTALLED__) return;
  window.__UFA165_HOOK_INSTALLED__ = true;

  const MSG_SOURCE = "ufa165_2gis_hook";
  const BUS_ROUTE_165_ID = "2393143076755373";
  const BUS_DIR_165_YAKUTOVA_ID = "2393684141751580";
  const HHMM_RE = /\b([01]?\d|2[0-3]):([0-5]\d)\b/g;
  const WEEKDAY_KWS = ["будн", "пн-пт", "пн–пт", "рабоч", "weekday", "workday", "mon"];
  const WEEKEND_KWS = ["выходн", "сб-вс", "сб–вс", "суббот", "воскрес", "weekend", "sat", "sun"];
  // На остановке go.2gis.com/OVtvJ маршрут 165 подписан «Якутова»
  const FORWARD_KWS = ["якутов", "дорогин", "иглин", "шакш"];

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

  function collectTimesFromNode(root) {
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
      if (typeof node !== "object") return;
      if (seen.has(node)) return;
      seen.add(node);

      if (Array.isArray(node)) {
        for (let i = 0; i < node.length; i++) walk(node[i], bucket, depth + 1);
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
    return { wd: normalizeTimes(wd), we: normalizeTimes(we), gen: normalizeTimes(gen) };
  }

  function isReverseToMarket(destText) {
    const low = String(destText || "").toLowerCase();
    if (!low) return false;
    if (/(?:до|→|->|-|—)\s*колхозн/i.test(low)) return true;
    if (low.includes("колхозн") && !FORWARD_KWS.some((k) => low.includes(k))) return true;
    return false;
  }

  function findRoute165Schedule(obj, urlHint = "") {
    const candidates = [];
    const seen = new WeakSet();
    const urlHasRoute165 =
      urlHint.includes(BUS_ROUTE_165_ID) || urlHint.includes(BUS_DIR_165_YAKUTOVA_ID);

    function search(node, depth) {
      if (depth > 14 || !node || typeof node !== "object") return;
      if (seen.has(node)) return;
      seen.add(node);

      if (Array.isArray(node)) {
        for (let i = 0; i < node.length; i++) search(node[i], depth + 1);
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
          const { wd, we, gen } = collectTimesFromNode(node);
          const finalWd = wd.length >= 4 ? wd : gen;
          const finalWe = we.length >= 4 ? we : (gen.length >= 4 ? gen : finalWd);
          if (finalWd.length >= 4 && finalWd.length <= 65) {
            let score = finalWd.length;
            try {
              const s = JSON.stringify(node).toLowerCase();
              if (s.includes("якутов") || s.includes(BUS_DIR_165_YAKUTOVA_ID)) score += 60;
              if (FORWARD_KWS.some((k) => s.includes(k))) score += 25;
              if (s.includes("детская библиотека")) score += 15;
            } catch (e) {}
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

    // Если сам XHR-запрос был адресован строго на route_id/direction_id маршрута 165
    if (urlHasRoute165) {
      const { wd, we, gen } = collectTimesFromNode(obj);
      const finalWd = wd.length >= 4 ? wd : gen;
      const finalWe = we.length >= 4 ? we : (gen.length >= 4 ? gen : finalWd);
      if (finalWd.length >= 4 && finalWd.length <= 65) {
        return { weekdays: finalWd, weekends: finalWe };
      }
    }
    return null;
  }

  function emitSchedule(res, via) {
    if (!res || !res.weekdays || res.weekdays.length < 4) return;
    window.postMessage(
      {
        source: MSG_SOURCE,
        via,
        weekdays: res.weekdays,
        weekends: res.weekends && res.weekends.length >= 4 ? res.weekends : res.weekdays
      },
      "*"
    );
  }

  function inspectTextPayload(text, via, urlHint = "") {
    if (!text || text.length > 4_000_000) return;
    const relevant =
      text.includes("165") ||
      text.includes(BUS_ROUTE_165_ID) ||
      text.includes(BUS_DIR_165_YAKUTOVA_ID) ||
      urlHint.includes(BUS_ROUTE_165_ID) ||
      urlHint.includes(BUS_DIR_165_YAKUTOVA_ID);
    if (!relevant) return;
    try {
      const json = JSON.parse(text);
      const found = findRoute165Schedule(json, urlHint);
      if (found) emitSchedule(found, via);
    } catch (e) {}
  }

  function checkInitialStates() {
    for (const key of ["__INITIAL_STATE__", "initialState"]) {
      try {
        const st = window[key];
        if (st && typeof st === "object") {
          const found = findRoute165Schedule(st);
          if (found) {
            emitSchedule(found, `window.${key}`);
            return true;
          }
        }
      } catch (e) {}
    }
    return false;
  }

  const origFetch = window.fetch;
  if (typeof origFetch === "function") {
    window.fetch = function (...args) {
      const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
      const p = origFetch.apply(this, args);
      if (/2gis\.(ru|com)/i.test(url) || url.startsWith("/")) {
        p.then((resp) => {
          try {
            const clone = resp.clone();
            clone.text().then((txt) => inspectTextPayload(txt, "fetch", url)).catch(() => {});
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
              inspectTextPayload(this.responseText, "xhr", this.__ufaUrl);
            }
          }
        } catch (e) {}
      });
      return origSend.apply(this, args);
    };
  }

  let checks = 0;
  const tid = setInterval(() => {
    checks += 1;
    if (checkInitialStates() || checks >= 20) clearInterval(tid);
  }, 400);
  checkInitialStates();
})();
