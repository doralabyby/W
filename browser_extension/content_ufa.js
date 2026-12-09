(() => {
  if (window.__UFA_BRIDGE_READY__) return;
  window.__UFA_BRIDGE_READY__ = true;

  window.addEventListener("message", (event) => {
    if (event.source !== window || !event.data || event.data.type !== "UFA_SYNC_BUS_165") {
      return;
    }

    chrome.runtime.sendMessage({ type: "BG_SYNC_BUS_165" }, (resp) => {
      if (chrome.runtime.lastError) {
        window.postMessage(
          {
            type: "UFA_SYNC_BUS_165_DONE",
            ok: false,
            error: chrome.runtime.lastError.message || "Ошибка связи с расширением"
          },
          "*"
        );
        return;
      }

      window.postMessage(
        {
          type: "UFA_SYNC_BUS_165_DONE",
          ok: Boolean(resp && resp.ok),
          bus_165: (resp && resp.bus_165) || null,
          count: (resp && resp.count) || 0,
          source: (resp && resp.source) || "",
          error: (resp && resp.error) || ""
        },
        "*"
      );
    });
  });
})();
