const SERVER_BASE = "http://78.154.103.46:11903";

async function postJson(path, payload) {
  const res = await fetch(`${SERVER_BASE}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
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

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return false;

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
