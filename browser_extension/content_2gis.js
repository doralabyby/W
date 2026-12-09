(() => {
  const BUS_STATION_ID = "2393323281055814";
  const BUS_PLATFORM_ID = "2393220201841489";
  const BUS_PLATFORM_URL =
    "https://2gis.ru/ufa/platform/2393220201841489/56.075855%2C54.817197?m=56.075807%2C54.817246%2F19.65%2Fp%2F0.21";
  const IS_AUTOSYNC = location.hash.toLowerCase().includes("autosync");
  const IS_TARGET_STOP =
    location.href.includes(BUS_PLATFORM_ID) || location.href.includes(BUS_STATION_ID);
  if (!IS_AUTOSYNC) return;
  if (!IS_TARGET_STOP && (location.pathname.includes("/platform/") || location.pathname.includes("/station/"))) {
    location.replace(BUS_PLATFORM_URL + "#autosync");
    return;
  }

  const MSG_SOURCE = "ufa165_2gis_hook";
  let synced = false;
  let clickedScheduleTab = false;
  let clickedRoute165 = false;

  // Внедряем скрипт в контекст страницы (document_start) для перехвата XHR/fetch и initialState
  function injectPageHook() {
    try {
      const s = document.createElement("script");
      s.src = chrome.runtime.getURL("inject_2gis.js");
      s.async = false;
      (document.head || document.documentElement).appendChild(s);
      s.onload = () => s.remove();
    } catch (e) {}
  }
  injectPageHook();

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

  function sendScheduleToServer(weekdays, weekends) {
    if (synced) return;
    const wd = normalizeTimes(weekdays || []);
    const we = normalizeTimes(weekends && weekends.length ? weekends : wd);
    if (wd.length < 4 || wd.length > 65) return;

    synced = true;
    chrome.runtime.sendMessage(
      { type: "SYNC_BUS", weekdays: wd, weekends: we, station_id: BUS_STATION_ID },
      (resp) => {
        if (!resp || !resp.ok) {
          synced = false;
        }
      }
    );
  }

  // Слушаем результаты от page-world перехватчика (XHR / fetch / initialState)
  window.addEventListener("message", (event) => {
    if (event.source !== window || !event.data || event.data.source !== MSG_SOURCE) return;
    sendScheduleToServer(event.data.weekdays, event.data.weekends);
  });

  // 1) Кликаем на вкладку «Расписание» в карточке остановки 2ГИС
  function tryClickScheduleTab() {
    if (clickedScheduleTab || synced || !document.body) return false;
    const els = Array.from(document.querySelectorAll('a, button, [role="tab"], [role="button"], div, span'));
    for (const el of els) {
      if (el.children.length > 2) continue;
      const txt = (el.textContent || "").trim().toLowerCase();
      if (txt === "расписание") {
        const target = el.closest('a, button, [role="tab"], [role="button"]') || el;
        clickedScheduleTab = true;
        target.click();
        return true;
      }
    }
    return false;
  }

  // 2) Кликаем на фильтр маршрута «165» (включая «165 Якутова»)
  function tryClickRoute165Filter() {
    if (clickedRoute165 || synced || !document.body) return false;
    const clickables = Array.from(
      document.querySelectorAll('a, button, [role="button"], [tabindex], span, div')
    );
    for (const el of clickables) {
      if (el.children.length > 3) continue;
      const txt = (el.textContent || "").replace(/\s+/g, " ").trim();
      if (!/^(?:автобус\s*)?165(?:\s+якутова)?$/i.test(txt)) continue;
      const target = el.closest('a, button, [role="button"]') || el;
      clickedRoute165 = true;
      target.click();
      return true;
    }
    return false;
  }

  // 3) Извлекаем ЧЧ:ММ строго для маршрута 165 из DOM вкладки «Расписание»
  function extractFromDom() {
    if (!document.body) return null;
    const blocks = Array.from(document.querySelectorAll("div, section, article, ul, li, main"));
    const candidates = [];
    for (const el of blocks) {
      const txt = (el.textContent || "").replace(/\s+/g, " ").trim();
      if (!txt || txt.length > 4000) continue;
      const low = txt.toLowerCase();
      const mentions165 = /\b165\b/.test(txt);
      if (!mentions165 && !clickedRoute165) continue;

      // Исключаем только обратное направление «→ Колхозный рынок» (Якутова — наше нужное направление!)
      if (
        /(?:до|→|->|-|—)\s*колхозн/i.test(low) &&
        !low.includes("якутов") &&
        !low.includes("дорогин")
      ) {
        continue;
      }

      const matches = txt.match(/\b(?:[01]?\d|2[0-3]):[0-5]\d\b/g) || [];
      const norm = normalizeTimes(matches);
      if (norm.length >= 4 && norm.length <= 65) {
        let score = norm.length;
        if (low.includes("якутов")) score += 40;
        if (mentions165) score += 20;
        candidates.push({ score, times: norm });
      }
    }
    if (candidates.length > 0) {
      candidates.sort((a, b) => b.score - a.score);
      return { weekdays: candidates[0].times, weekends: candidates[0].times };
    }
    return null;
  }

  function runDomPass() {
    if (synced) return;
    if (!clickedScheduleTab) {
      tryClickScheduleTab();
    }
    if (!clickedRoute165) {
      tryClickRoute165Filter();
    }
    const domRes = extractFromDom();
    if (domRes && domRes.weekdays.length >= 4) {
      sendScheduleToServer(domRes.weekdays, domRes.weekends);
    }
  }

  function startDomWatcher() {
    if (!document.body) return;
    const observer = new MutationObserver(() => runDomPass());
    observer.observe(document.body, { childList: true, subtree: true });
    setTimeout(runDomPass, 800);
    const pollId = setInterval(() => {
      if (synced) {
        clearInterval(pollId);
        return;
      }
      runDomPass();
    }, 900);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", startDomWatcher, { once: true });
  } else {
    startDomWatcher();
  }
})();
