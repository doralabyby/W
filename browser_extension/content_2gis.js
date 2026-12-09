(() => {
  const BUS_PLATFORM_ID = "2393220201841489";
  const BUS_PLATFORM_URL =
    "https://2gis.ru/ufa/platform/2393220201841489/56.075855%2C54.817197?m=56.075807%2C54.817246%2F19.65%2Fp%2F0.21";
  const IS_AUTOSYNC = location.hash.toLowerCase().includes("autosync");
  const IS_TARGET_PLATFORM = location.href.includes(BUS_PLATFORM_ID);
  if (!IS_AUTOSYNC) return;
  if (!IS_TARGET_PLATFORM && location.pathname.includes("/platform/")) {
    location.replace(BUS_PLATFORM_URL + "#autosync");
    return;
  }

  const MSG_SOURCE = "ufa165_2gis_hook";
  let synced = false;
  let clickedRoute165 = false;

  // Внедряем скрипт в контекст страницы как можно раньше (document_start) для __INITIAL_STATE__ + fetch/XHR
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

  function showOceanToast(text) {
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
      background: "linear-gradient(135deg, #091924 0%, #004E7C 100%)",
      color: "#EEF9FF",
      border: "1px solid #00D4FF",
      borderRadius: "12px",
      padding: "12px 16px",
      fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif",
      fontSize: "14px",
      fontWeight: "700",
      boxShadow: "0 8px 24px rgba(0, 212, 255, 0.35)"
    });
    (document.body || document.documentElement).appendChild(el);
  }

  function normalizeTimes(rawList) {
    const set = new Set();
    for (const item of rawList) {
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
    if (wd.length < 4 || wd.length > 48) return;

    synced = true;
    chrome.runtime.sendMessage(
      { type: "SYNC_BUS", weekdays: wd, weekends: we, station_id: BUS_PLATFORM_ID },
      (resp) => {
        if (resp && resp.ok) {
          showOceanToast(`Рейсы №165 синхронизированы (${wd.length})`);
          setTimeout(() => {
            chrome.runtime.sendMessage({ type: "CLOSE_TAB" });
          }, 1500);
        } else {
          synced = false;
          showOceanToast("Ошибка синхронизации №165");
        }
      }
    );
  }

  // Слушаем результаты от page-world перехватчика (способы 1 и 2: __INITIAL_STATE__, fetch, XHR)
  window.addEventListener("message", (event) => {
    if (event.source !== window || !event.data || event.data.source !== MSG_SOURCE) return;
    sendScheduleToServer(event.data.weekdays, event.data.weekends);
  });

  // Способ 3: DOM-парсинг + авто-клик по плашке маршрута 165 на странице платформы 2393220201841489
  function tryClickRoute165Badge() {
    if (clickedRoute165 || synced || !document.body) return;
    const clickables = Array.from(
      document.querySelectorAll('a, button, [role="button"], [tabindex], span, div')
    );
    for (const el of clickables) {
      if (el.children.length > 2) continue;
      const txt = (el.textContent || "").trim();
      if (txt !== "165" && txt !== "Автобус 165") continue;
      if (el.offsetParent === null) continue;
      const target = el.closest('a, button, [role="button"]') || el;
      clickedRoute165 = true;
      target.click();
      return;
    }
  }

  function extractFromDom() {
    if (!document.body) return null;
    const blocks = Array.from(document.querySelectorAll("div, section, article, ul, li, main"));
    const candidates = [];
    for (const el of blocks) {
      const txt = (el.textContent || "").replace(/\s+/g, " ").trim();
      if (!txt || txt.length > 3000) continue;
      const low = txt.toLowerCase();
      const mentions165 = /\b165\b/.test(txt);
      if (!mentions165 && !clickedRoute165) continue;
      if (
        (low.includes("колхозный рынок") || low.includes("якутова")) &&
        !low.includes("дорогино") &&
        !low.includes("шакш")
      ) {
        continue;
      }
      const matches = txt.match(/\b(?:[01]?\d|2[0-3]):[0-5]\d\b/g) || [];
      const norm = normalizeTimes(matches);
      if (norm.length >= 4 && norm.length <= 48) {
        candidates.push(norm);
      }
    }
    if (candidates.length > 0) {
      // Берём самый компактный/точный блок маршрута 165 на платформе, не склеивая всё подряд
      candidates.sort((a, b) => b.length - a.length);
      return { weekdays: candidates[0], weekends: candidates[0] };
    }
    return null;
  }

  function runDomPass() {
    if (synced) return;
    const domRes = extractFromDom();
    if (domRes && domRes.weekdays.length >= 4) {
      sendScheduleToServer(domRes.weekdays, domRes.weekends);
      return;
    }
    if (!clickedRoute165) {
      tryClickRoute165Badge();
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
    }, 900);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", startDomWatcher, { once: true });
  } else {
    startDomWatcher();
  }
})();
