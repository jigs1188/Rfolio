/** Privacy-respecting, consent-aware analytics & conversion funnel tracker (never logs resume content or PII). */
(() => {
  const CONSENT_KEY = "rfolio_analytics_consent";

  function hasConsent() {
    return localStorage.getItem(CONSENT_KEY) === "granted";
  }

  function track(eventName, meta = {}) {
    if (!hasConsent()) return;
    const safeMeta = {};
    for (const [k, v] of Object.entries(meta)) {
      if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") {
        safeMeta[k] = String(v).slice(0, 80);
      }
    }
    if (typeof window.gtag === "function") {
      window.gtag("event", eventName, safeMeta);
    }
    navigator.sendBeacon?.(
      "/api/analytics/event",
      new Blob([JSON.stringify({ event: eventName, path: location.pathname, meta: safeMeta })], {
        type: "application/json",
      })
    );
  }

  window.rfolioTrack = track;

  document.addEventListener("DOMContentLoaded", () => {
    const bar = document.getElementById("rfolioConsentBar");
    const saved = localStorage.getItem(CONSENT_KEY);
    if (bar && !saved) {
      bar.style.display = "flex";
      document.getElementById("btnConsentAccept")?.addEventListener("click", () => {
        localStorage.setItem(CONSENT_KEY, "granted");
        bar.style.display = "none";
        track("page_view");
      });
      document.getElementById("btnConsentDecline")?.addEventListener("click", () => {
        localStorage.setItem(CONSENT_KEY, "denied");
        bar.style.display = "none";
      });
    } else if (saved === "granted") {
      track("page_view");
    }

    document.querySelectorAll("[data-track-cta]").forEach((el) => {
      el.addEventListener("click", () => track("cta_click", { label: el.dataset.trackCta }));
    });
  });
})();
