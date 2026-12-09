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
  let domAttempts = 0;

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

  function sendScheduleToServer(weekdays, weekends) {
    if (synced) return;
    const wd = normalizeExactTimes(weekdays || []);
    const we = normalizeExactTimes(weekends && weekends.length ? weekends : wd);
    // Отправляем только если есть структурированный список (валидация >= 18 рейсов в background.js)
    if (wd.length < 4) return;

    synced = true;
    chrome.runtime.sendMessage(
      { type: "SYNC_BUS", weekdays: wd, weekends: we, station_id: BUS_STATION_ID },
      (resp) => {
        if (!resp || !resp.ok) {
          if (resp && resp.partial) return; // background уже закрыл вкладку с уведомлением
          synced = false;
        }
      }
    );
  }

  window.addEventListener("message", (event) => {
    if (event.source !== window || !event.data || event.data.source !== MSG_SOURCE) return;
    sendScheduleToServer(event.data.weekdays, event.data.weekends);
  });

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

  // Строгий DOM-парсер: собираем ТОЛЬКО ячейки таблицы/списка расписания, содержащие ровно ЧЧ:ММ
  function extractStructuredDomSchedule() {
    if (!document.body || !clickedRoute165) return null;
    const timeCells = Array.from(document.querySelectorAll("span, div, li, td, time")).filter((el) => {
      if (el.children.length > 0) return false;
      const t = (el.textContent || "").trim();
      return /^(?:[01]?\d|2[0-3]):[0-5]\d$/.test(t);
    });
    const norm = normalizeExactTimes(timeCells.map((el) => el.textContent.trim()));
    if (norm.length >= 18 && norm.length <= 65) {
      return { weekdays: norm, weekends: norm };
    }
    // Если после 12 попыток 2ГИС показывает только 4–17 ближайших рейсов — передаём в background для уведомления
    if (domAttempts >= 12 && norm.length >= 4 && norm.length < 18) {
      return { weekdays: norm, weekends: norm };
    }
    return null;
  }

  function runDomPass() {
    if (synced) return;
    domAttempts += 1;
    if (!clickedScheduleTab) tryClickScheduleTab();
    if (!clickedRoute165) tryClickRoute165Filter();
    const domRes = extractStructuredDomSchedule();
    if (domRes) {
      sendScheduleToServer(domRes.weekdays, domRes.weekends);
    }
  }

  function startDomWatcher() {
    if (!document.body) return;
    const observer = new MutationObserver(() => runDomPass());
    observer.observe(document.body, { childList: true, subtree: true });
    setTimeout(runDomPass, 900);
    const pollId = setInterval(() => {
      if (synced) {
        clearInterval(pollId);
        return;
      }
      runDomPass();
    }, 1000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", startDomWatcher, { once: true });
  } else {
    startDomWatcher();
  }
})();
