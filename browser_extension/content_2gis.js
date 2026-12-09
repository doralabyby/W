(() => {
  const IS_AUTOSYNC = location.hash.toLowerCase().includes("autosync");
  let synced = false;

  function showCrimsonToast(text) {
    const existing = document.getElementById("ufa-ext-toast");
    if (existing) existing.remove();
    const el = document.createElement("div");
    el.id = "ufa-ext-toast";
    el.textContent = text;
    Object.assign(el.style, {
      position: "fixed",
      right: "16px",
      bottom: "16px",
      zIndex: "2147483647",
      background: "linear-gradient(135deg, #1A1014 0%, #6B000D 100%)",
      color: "#F8F5F6",
      border: "1px solid #FF1E27",
      borderRadius: "12px",
      padding: "12px 16px",
      fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif",
      fontSize: "14px",
      fontWeight: "700",
      boxShadow: "0 8px 24px rgba(255, 30, 39, 0.35)"
    });
    document.body.appendChild(el);
  }

  function normalizeTimes(rawList) {
    const set = new Set();
    for (const item of rawList) {
      const m = String(item || "").match(/\b([01]?\d|2[0-3]):([0-5]\d)\b/);
      if (!m) continue;
      const tot = parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
      if (tot >= 300 && tot <= 1435) set.add(tot);
    }
    return Array.from(set).sort((a, b) => a - b).map((t) =>
      `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`
    );
  }

  function extractFromStateScripts() {
    const scripts = Array.from(document.querySelectorAll("script"));
    for (const s of scripts) {
      const txt = s.textContent || "";
      if (!txt.includes("initialState") && !txt.includes("__INITIAL_STATE__")) continue;
      if (!txt.includes("165")) continue;
      const matches = [];
      // Ищем фрагменты рядом с маршрутом 165
      const idx165 = txt.indexOf('"165"');
      if (idx165 !== -1) {
        const slice = txt.slice(Math.max(0, idx165 - 500), Math.min(txt.length, idx165 + 6000));
        const times = slice.match(/\b(?:[01]?\d|2[0-3]):[0-5]\d\b/g) || [];
        matches.push(...times);
      }
      const norm = normalizeTimes(matches);
      if (norm.length >= 4) {
        return { weekdays: norm, weekends: norm };
      }
    }
    return null;
  }

  function extractFromDom() {
    const blocks = Array.from(document.querySelectorAll("div, section, article, li"));
    const candidates = [];
    for (const el of blocks) {
      const txt = (el.textContent || "").replace(/\s+/g, " ").trim();
      if (!txt || txt.length > 2500) continue;
      if (!/\b165\b/.test(txt)) continue;
      if (txt.toLowerCase().includes("колхозный рынок") && !txt.toLowerCase().includes("дорогино") && !txt.toLowerCase().includes("якутова")) {
        continue;
      }
      const times = txt.match(/\b(?:[01]?\d|2[0-3]):[0-5]\d\b/g) || [];
      const norm = normalizeTimes(times);
      if (norm.length >= 4) {
        candidates.push(norm);
      }
    }
    if (candidates.length > 0) {
      candidates.sort((a, b) => b.length - a.length);
      return { weekdays: candidates[0], weekends: candidates[0] };
    }
    return null;
  }

  function tryExtractAndSync() {
    if (!IS_AUTOSYNC || synced) return;
    const res = extractFromDom() || extractFromStateScripts();
    if (!res || !res.weekdays || res.weekdays.length < 4) return;

    synced = true;
    chrome.runtime.sendMessage(
      { type: "SYNC_BUS", weekdays: res.weekdays, weekends: res.weekends },
      (resp) => {
        if (resp && resp.ok) {
          showCrimsonToast(`Рейсы №165 отправлены на сервер (${res.weekdays.length})`);
          setTimeout(() => {
            chrome.runtime.sendMessage({ type: "CLOSE_TAB" });
          }, 1500);
        } else {
          showCrimsonToast("Ошибка отправки расписания №165");
        }
      }
    );
  }

  if (IS_AUTOSYNC) {
    const observer = new MutationObserver(() => tryExtractAndSync());
    observer.observe(document.documentElement || document.body, {
      childList: true,
      subtree: true
    });
    setTimeout(tryExtractAndSync, 800);
    const pollId = setInterval(() => {
      if (synced) {
        clearInterval(pollId);
        return;
      }
      tryExtractAndSync();
    }, 900);
  }
})();
