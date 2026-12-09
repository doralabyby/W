(() => {
  const CARD_NUMBER = "9643100203320330373";
  const IS_AUTOSYNC = location.hash.toLowerCase().includes("autosync");
  let synced = false;
  let submitted = false;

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

  function setNativeValue(input, val) {
    const proto = window.HTMLInputElement && window.HTMLInputElement.prototype;
    const desc = proto ? Object.getOwnPropertyDescriptor(proto, "value") : null;
    if (desc && desc.set) {
      desc.set.call(input, val);
    } else {
      input.value = val;
    }
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function findCardInput() {
    const selectors = [
      'input[name*="card" i]',
      'input[id*="card" i]',
      'input[placeholder*="карт" i]',
      'input[placeholder*="9643" i]',
      'input[type="tel"]',
      'input[type="text"]',
      'input[type="number"]'
    ];
    for (const sel of selectors) {
      const list = document.querySelectorAll(sel);
      for (const el of list) {
        if (el.offsetParent !== null && !el.disabled && !el.readOnly) {
          return el;
        }
      }
    }
    return null;
  }

  function findSubmitButton() {
    const btns = Array.from(document.querySelectorAll('button, input[type="submit"], a.btn'));
    for (const b of btns) {
      const txt = (b.textContent || b.value || "").toLowerCase();
      if (txt.includes("провер") || txt.includes("узнать") || txt.includes("баланс") || txt.includes("показать")) {
        if (b.offsetParent !== null && !b.disabled) return b;
      }
    }
    const sub = document.querySelector('button[type="submit"], input[type="submit"]');
    return sub && sub.offsetParent !== null ? sub : null;
  }

  function extractBalance() {
    const candidates = document.querySelectorAll(
      '[class*="balance" i], [id*="balance" i], [class*="result" i], [class*="amount" i], [class*="sum" i], .alert, .card, main, p, div, span, strong, b'
    );
    for (const el of candidates) {
      if (el.children.length > 4) continue;
      const txt = (el.textContent || "").replace(/\s+/g, " ").trim();
      if (!txt || txt.length > 180) continue;
      const m = txt.match(/(?:баланс|остаток|сумма)?[^0-9\-]*(-?\d[\d\s]{0,6}(?:[.,]\d{1,2})?)\s*(?:₽|руб\.?|р\.)/i);
      if (m) {
        const num = m[1].replace(/\s+/g, "").replace(",", ".");
        if (num && !Number.isNaN(parseFloat(num))) {
          return `${num} ₽`;
        }
      }
    }
    return null;
  }

  function trySync() {
    if (synced) return;
    const balance = extractBalance();
    if (!balance) return;
    synced = true;
    chrome.runtime.sendMessage({ type: "SYNC_ALGA", balance }, (resp) => {
      if (resp && resp.ok) {
        showCrimsonToast(`Баланс Алги синхронизирован: ${balance}`);
        if (IS_AUTOSYNC) {
          setTimeout(() => {
            chrome.runtime.sendMessage({ type: "CLOSE_TAB" });
          }, 1500);
        }
      } else {
        showCrimsonToast("Ошибка синхронизации Алги");
      }
    });
  }

  function tryAutoFillAndSubmit() {
    if (!IS_AUTOSYNC || submitted || synced) return;
    const input = findCardInput();
    if (!input) return;
    setNativeValue(input, CARD_NUMBER);
    const btn = findSubmitButton();
    if (btn) {
      submitted = true;
      setTimeout(() => btn.click(), 200);
    }
  }

  const observer = new MutationObserver(() => {
    trySync();
    if (IS_AUTOSYNC && !submitted) {
      tryAutoFillAndSubmit();
    }
  });
  observer.observe(document.documentElement || document.body, {
    childList: true,
    subtree: true,
    characterData: true
  });

  setTimeout(tryAutoFillAndSubmit, 400);
  const pollId = setInterval(() => {
    if (synced) {
      clearInterval(pollId);
      return;
    }
    if (IS_AUTOSYNC && !submitted) {
      tryAutoFillAndSubmit();
    }
    trySync();
  }, 600);
})();
