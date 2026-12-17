(function () {
  const VIDEO_SRC = "/static/media/splash-google-ads.mp4";
  const POSTER_SRC = "/static/media/splash-google-ads-poster.jpg";
  const SESSION_KEY = "escala_ads_splash_seen";
  const PAID_MEDIUMS = new Set([
    "cpc",
    "ppc",
    "paid",
    "paidsearch",
    "paid_search",
    "paid-search",
    "ads",
  ]);

  function isLegacyRedirectUrl(loc) {
    if (!loc) return false;
    const hash = loc.hash || "";
    if (/^#(?:.*&)?reset-token=/.test(hash)) {
      return true;
    }
    const search = loc.search || "";
    if (search && typeof URLSearchParams === "function") {
      const params = new URLSearchParams(search);
      if (params.get("convite") || params.get("cupom") || params.get("invite")) {
        return true;
      }
    }
    return false;
  }

  function detectSplashTrigger(search) {
    if (!search || typeof URLSearchParams !== "function") {
      return { shouldOpen: false, force: false, reason: null };
    }
    const params = new URLSearchParams(search);

    const splashParam = (params.get("splash") || "").trim().toLowerCase();
    if (splashParam === "1" || splashParam === "true") {
      return { shouldOpen: true, force: true, reason: "preview" };
    }

    const clickIds = ["gclid", "gbraid", "wbraid"];
    for (let i = 0; i < clickIds.length; i += 1) {
      const key = clickIds[i];
      if ((params.get(key) || "").trim().length > 0) {
        return { shouldOpen: true, force: false, reason: key };
      }
    }

    const utmSource = (params.get("utm_source") || "").trim().toLowerCase();
    const utmMedium = (params.get("utm_medium") || "").trim().toLowerCase();
    if (utmSource) {
      if (/^google[-_]?ads$/.test(utmSource)) {
        return { shouldOpen: true, force: false, reason: "utm_source_google_ads" };
      }
      if (utmSource.includes("google") && PAID_MEDIUMS.has(utmMedium)) {
        return { shouldOpen: true, force: false, reason: "utm_google_paid" };
      }
    }

    return { shouldOpen: false, force: false, reason: null };
  }

  function hasSeenInSession() {
    try {
      return Boolean(
        typeof sessionStorage !== "undefined" &&
          sessionStorage &&
          sessionStorage.getItem(SESSION_KEY) === "1"
      );
    } catch {
      return false;
    }
  }

  function markSeenInSession() {
    try {
      if (typeof sessionStorage !== "undefined" && sessionStorage) {
        sessionStorage.setItem(SESSION_KEY, "1");
      }
    } catch {
      // ignora restrições de armazenamento (ex.: navegação privada restrita)
    }
  }

  function injectStyles() {
    if (document.getElementById("escalaSplashStyles") || !document.head) return;
    const style = document.createElement("style");
    style.id = "escalaSplashStyles";
    style.textContent = `
      .escala-splash-overlay {
        position: fixed;
        inset: 0;
        z-index: 9999;
        display: flex;
        align-items: center;
        justify-content: center;
        padding: 12px;
        background: rgba(5, 12, 24, 0.88);
        backdrop-filter: blur(8px);
        -webkit-backdrop-filter: blur(8px);
        opacity: 1;
        transition: opacity 0.2s ease;
      }
      .escala-splash-overlay.escala-splash-hidden {
        display: none;
        opacity: 0;
      }
      .escala-splash-card {
        width: 100%;
        max-width: 920px;
        max-height: 95dvh;
        display: flex;
        flex-direction: column;
        overflow: hidden;
        border-radius: 18px;
        background: #0b192c;
        border: 1px solid rgba(255, 255, 255, 0.14);
        box-shadow: 0 28px 80px rgba(0, 0, 0, 0.65);
        color: #f8fafc;
        font-family: Inter, system-ui, -apple-system, sans-serif;
      }
      .escala-splash-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        padding: 12px 16px;
        background: #071221;
        border-bottom: 1px solid rgba(255, 255, 255, 0.1);
      }
      .escala-splash-brand {
        display: flex;
        align-items: center;
        gap: 8px;
        min-width: 0;
        font-size: 13px;
        font-weight: 700;
        color: #e2e8f0;
      }
      .escala-splash-dot {
        width: 8px;
        height: 8px;
        border-radius: 9999px;
        background: #2dd4bf;
        flex-shrink: 0;
      }
      .escala-splash-header-actions {
        display: flex;
        align-items: center;
        gap: 8px;
        flex-shrink: 0;
      }
      .escala-splash-skip-btn {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 6px;
        padding: 8px 14px;
        border-radius: 10px;
        border: 1px solid rgba(255, 255, 255, 0.22);
        background: rgba(255, 255, 255, 0.1);
        color: #ffffff;
        font-size: 13px;
        font-weight: 700;
        cursor: pointer;
        transition: background 0.15s ease, border-color 0.15s ease;
      }
      .escala-splash-skip-btn:hover {
        background: rgba(255, 255, 255, 0.18);
        border-color: rgba(255, 255, 255, 0.35);
      }
      .escala-splash-close-btn {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 36px;
        height: 36px;
        border-radius: 10px;
        border: 1px solid rgba(255, 255, 255, 0.14);
        background: transparent;
        color: #cbd5e1;
        font-size: 20px;
        line-height: 1;
        cursor: pointer;
        transition: background 0.15s ease, color 0.15s ease;
      }
      .escala-splash-close-btn:hover {
        background: rgba(255, 255, 255, 0.12);
        color: #ffffff;
      }
      .escala-splash-stage {
        position: relative;
        width: 100%;
        background: #020617;
        aspect-ratio: 16 / 9;
        max-height: 68dvh;
        display: flex;
        align-items: center;
        justify-content: center;
      }
      .escala-splash-video {
        width: 100%;
        height: 100%;
        display: block;
        object-fit: contain;
        background: #020617;
      }
      .escala-splash-unmute-float {
        position: absolute;
        left: 50%;
        bottom: 58px;
        transform: translateX(-50%);
        z-index: 2;
        display: inline-flex;
        align-items: center;
        gap: 10px;
        padding: 12px 22px;
        border-radius: 9999px;
        border: 2px solid rgba(255, 255, 255, 0.25);
        background: #f59e0b;
        color: #020617;
        font-size: 15px;
        font-weight: 800;
        box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
        cursor: pointer;
        transition: transform 0.15s ease, background 0.15s ease;
      }
      .escala-splash-unmute-float:hover {
        background: #fbbf24;
        transform: translateX(-50%) scale(1.03);
      }
      .escala-splash-unmute-float.escala-splash-hidden {
        display: none;
      }
      .escala-splash-ended {
        position: absolute;
        inset: 0;
        z-index: 3;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 14px;
        padding: 20px;
        text-align: center;
        background: rgba(7, 18, 33, 0.9);
        backdrop-filter: blur(4px);
      }
      .escala-splash-ended.escala-splash-hidden {
        display: none;
      }
      .escala-splash-ended-title {
        margin: 0;
        font-size: 20px;
        font-weight: 800;
        color: #ffffff;
        max-width: 520px;
      }
      .escala-splash-ended-actions {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: center;
        gap: 10px;
      }
      .escala-splash-cta-primary {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 8px;
        padding: 11px 20px;
        border-radius: 12px;
        background: #f59e0b;
        color: #020617;
        font-size: 14px;
        font-weight: 800;
        text-decoration: none;
        cursor: pointer;
        border: none;
        transition: background 0.15s ease;
      }
      .escala-splash-cta-primary:hover {
        background: #fbbf24;
      }
      .escala-splash-cta-secondary {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 8px;
        padding: 11px 18px;
        border-radius: 12px;
        background: rgba(255, 255, 255, 0.1);
        border: 1px solid rgba(255, 255, 255, 0.22);
        color: #ffffff;
        font-size: 14px;
        font-weight: 700;
        cursor: pointer;
        transition: background 0.15s ease;
      }
      .escala-splash-cta-secondary:hover {
        background: rgba(255, 255, 255, 0.18);
      }
      .escala-splash-replay-btn {
        background: transparent;
        border: none;
        color: #5eead4;
        font-size: 13px;
        font-weight: 600;
        cursor: pointer;
        padding: 6px 10px;
        text-decoration: underline;
      }
      .escala-splash-footer {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        padding: 12px 16px;
        background: #071221;
        border-top: 1px solid rgba(255, 255, 255, 0.1);
      }
      .escala-splash-sound-btn {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 8px 14px;
        border-radius: 10px;
        border: 1px solid rgba(45, 212, 191, 0.35);
        background: rgba(45, 212, 191, 0.12);
        color: #99f6e4;
        font-size: 13px;
        font-weight: 700;
        cursor: pointer;
        transition: background 0.15s ease, color 0.15s ease;
      }
      .escala-splash-sound-btn:hover {
        background: rgba(45, 212, 191, 0.22);
        color: #ffffff;
      }
      .escala-splash-footer-cta {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 9px 16px;
        border-radius: 10px;
        background: #f59e0b;
        color: #020617;
        font-size: 13px;
        font-weight: 800;
        text-decoration: none;
        transition: background 0.15s ease;
      }
      .escala-splash-footer-cta:hover {
        background: #fbbf24;
      }
      @media (max-width: 640px) {
        .escala-splash-overlay {
          padding: 8px;
        }
        .escala-splash-header {
          padding: 10px 12px;
        }
        .escala-splash-brand-sub {
          display: none;
        }
        .escala-splash-skip-btn {
          padding: 7px 10px;
          font-size: 12px;
        }
        .escala-splash-unmute-float {
          bottom: 48px;
          padding: 10px 18px;
          font-size: 14px;
        }
        .escala-splash-ended-title {
          font-size: 17px;
        }
        .escala-splash-footer {
          padding: 10px 12px;
        }
      }
    `;
    document.head.appendChild(style);
  }

  let modalEls = null;
  let isOpen = false;
  let savedBodyOverflow = "";
  let previousFocusEl = null;

  function safePlay(video) {
    if (!video || typeof video.play !== "function") return;
    try {
      const p = video.play();
      if (p && typeof p.catch === "function") {
        p.catch(() => {});
      }
    } catch {
      // ignora erro síncrono em ambientes sem mídia
    }
  }

  function syncSoundUi() {
    if (!modalEls) return;
    const { video, unmuteFloatBtn, soundToggleBtn } = modalEls;
    const isMuted = Boolean(video.muted || video.volume === 0);
    if (unmuteFloatBtn) {
      unmuteFloatBtn.classList.toggle("escala-splash-hidden", !isMuted);
      unmuteFloatBtn.setAttribute("aria-hidden", String(!isMuted));
    }
    if (soundToggleBtn) {
      soundToggleBtn.textContent = isMuted ? "Ativar som" : "Silenciar";
      soundToggleBtn.setAttribute("aria-pressed", String(!isMuted));
    }
  }

  function enableSound() {
    if (!modalEls) return;
    const { video } = modalEls;
    video.muted = false;
    video.volume = 1;
    safePlay(video);
    syncSoundUi();
  }

  function toggleSound() {
    if (!modalEls) return;
    const { video } = modalEls;
    if (video.muted || video.volume === 0) {
      enableSound();
    } else {
      video.muted = true;
      syncSoundUi();
    }
  }

  function onKeyDown(ev) {
    if (isOpen && ev && ev.key === "Escape") {
      closeSplash();
    }
  }

  function ensureModal() {
    if (modalEls) return modalEls;
    injectStyles();

    const overlay = document.createElement("div");
    overlay.id = "escalaSplashOverlay";
    overlay.className = "escala-splash-overlay escala-splash-hidden";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-labelledby", "escalaSplashTitle");
    overlay.setAttribute("aria-hidden", "true");

    const card = document.createElement("div");
    card.className = "escala-splash-card";

    const header = document.createElement("div");
    header.className = "escala-splash-header";

    const brand = document.createElement("div");
    brand.id = "escalaSplashTitle";
    brand.className = "escala-splash-brand";
    brand.innerHTML =
      '<span class="escala-splash-dot" aria-hidden="true"></span>' +
      '<span>Escala Legal <span class="escala-splash-brand-sub">• Apresentação (1m42)</span></span>';

    const headerActions = document.createElement("div");
    headerActions.className = "escala-splash-header-actions";

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.id = "escalaSplashSkipBtn";
    skipBtn.className = "escala-splash-skip-btn";
    skipBtn.textContent = "Pular e ir para o site";

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.id = "escalaSplashCloseBtn";
    closeBtn.className = "escala-splash-close-btn";
    closeBtn.setAttribute("aria-label", "Fechar vídeo");
    closeBtn.innerHTML = "&times;";

    headerActions.appendChild(skipBtn);
    headerActions.appendChild(closeBtn);
    header.appendChild(brand);
    header.appendChild(headerActions);

    const stage = document.createElement("div");
    stage.className = "escala-splash-stage";

    const video = document.createElement("video");
    video.id = "escalaSplashVideo";
    video.className = "escala-splash-video";
    video.src = VIDEO_SRC;
    video.poster = POSTER_SRC;
    video.autoplay = true;
    video.muted = true;
    video.playsInline = true;
    video.controls = true;
    video.preload = "metadata";
    video.setAttribute("autoplay", "");
    video.setAttribute("muted", "");
    video.setAttribute("playsinline", "");
    video.setAttribute("controls", "");
    video.setAttribute("preload", "metadata");
    video.setAttribute("poster", POSTER_SRC);

    const unmuteFloatBtn = document.createElement("button");
    unmuteFloatBtn.type = "button";
    unmuteFloatBtn.id = "escalaSplashUnmuteBtn";
    unmuteFloatBtn.className = "escala-splash-unmute-float";
    unmuteFloatBtn.innerHTML =
      '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon>' +
      '<path d="M15.54 8.46a5 5 0 0 1 0 7.07"></path>' +
      '<path d="M19.07 4.93a10 10 0 0 1 0 14.14"></path>' +
      "</svg>" +
      "<span>Ativar som</span>";

    const endedPanel = document.createElement("div");
    endedPanel.id = "escalaSplashEndedPanel";
    endedPanel.className = "escala-splash-ended escala-splash-hidden";

    const endedTitle = document.createElement("p");
    endedTitle.className = "escala-splash-ended-title";
    endedTitle.textContent = "Pronto para gerar a escala CLT do seu posto em segundos?";

    const endedActions = document.createElement("div");
    endedActions.className = "escala-splash-ended-actions";

    const endedSignupCta = document.createElement("a");
    endedSignupCta.href = "/app#signup";
    endedSignupCta.id = "escalaSplashEndedSignupBtn";
    endedSignupCta.className = "escala-splash-cta-primary";
    endedSignupCta.textContent = "Começar teste grátis";

    const endedSiteBtn = document.createElement("button");
    endedSiteBtn.type = "button";
    endedSiteBtn.id = "escalaSplashEndedSiteBtn";
    endedSiteBtn.className = "escala-splash-cta-secondary";
    endedSiteBtn.textContent = "Ver o site";

    const replayBtn = document.createElement("button");
    replayBtn.type = "button";
    replayBtn.id = "escalaSplashReplayBtn";
    replayBtn.className = "escala-splash-replay-btn";
    replayBtn.textContent = "Assistir novamente";

    endedActions.appendChild(endedSignupCta);
    endedActions.appendChild(endedSiteBtn);
    endedPanel.appendChild(endedTitle);
    endedPanel.appendChild(endedActions);
    endedPanel.appendChild(replayBtn);

    stage.appendChild(video);
    stage.appendChild(unmuteFloatBtn);
    stage.appendChild(endedPanel);

    const footer = document.createElement("div");
    footer.className = "escala-splash-footer";

    const soundToggleBtn = document.createElement("button");
    soundToggleBtn.type = "button";
    soundToggleBtn.id = "escalaSplashSoundToggleBtn";
    soundToggleBtn.className = "escala-splash-sound-btn";
    soundToggleBtn.textContent = "Ativar som";
    soundToggleBtn.setAttribute("aria-pressed", "false");

    const footerCta = document.createElement("a");
    footerCta.href = "/app#signup";
    footerCta.id = "escalaSplashFooterCta";
    footerCta.className = "escala-splash-footer-cta";
    footerCta.textContent = "Começar teste grátis";

    footer.appendChild(soundToggleBtn);
    footer.appendChild(footerCta);

    card.appendChild(header);
    card.appendChild(stage);
    card.appendChild(footer);
    overlay.appendChild(card);

    skipBtn.addEventListener("click", closeSplash);
    closeBtn.addEventListener("click", closeSplash);
    endedSiteBtn.addEventListener("click", closeSplash);
    unmuteFloatBtn.addEventListener("click", enableSound);
    soundToggleBtn.addEventListener("click", toggleSound);
    replayBtn.addEventListener("click", () => {
      endedPanel.classList.add("escala-splash-hidden");
      try {
        video.currentTime = 0;
      } catch {
        // ignora se currentTime não for editável antes de carregar metadados
      }
      safePlay(video);
      syncSoundUi();
    });

    overlay.addEventListener("click", (ev) => {
      if (ev && ev.target === overlay) {
        closeSplash();
      }
    });

    video.addEventListener("volumechange", syncSoundUi);
    video.addEventListener("play", () => {
      endedPanel.classList.add("escala-splash-hidden");
    });
    video.addEventListener("ended", () => {
      endedPanel.classList.remove("escala-splash-hidden");
      unmuteFloatBtn.classList.add("escala-splash-hidden");
    });

    if (document.body) {
      document.body.appendChild(overlay);
    }

    modalEls = {
      overlay,
      card,
      video,
      skipBtn,
      closeBtn,
      unmuteFloatBtn,
      soundToggleBtn,
      endedPanel,
      endedSiteBtn,
      replayBtn,
      footerCta,
    };
    return modalEls;
  }

  function openSplash(options) {
    const opts = options || {};
    const els = ensureModal();
    if (!els) return;

    if (!isOpen) {
      previousFocusEl = document.activeElement || null;
      if (document.body && document.body.style) {
        savedBodyOverflow = document.body.style.overflow || "";
        document.body.style.overflow = "hidden";
      }
      if (typeof document.addEventListener === "function") {
        document.addEventListener("keydown", onKeyDown);
      }
    }

    isOpen = true;
    els.endedPanel.classList.add("escala-splash-hidden");
    els.overlay.classList.remove("escala-splash-hidden");
    els.overlay.setAttribute("aria-hidden", "false");

    if (els.video.ended) {
      try {
        els.video.currentTime = 0;
      } catch {
        // ignora
      }
    }

    if (opts.fromUserGesture) {
      els.video.muted = false;
      els.video.volume = 1;
      try {
        const p = typeof els.video.play === "function" ? els.video.play() : null;
        if (p && typeof p.catch === "function") {
          p.catch(() => {
            els.video.muted = true;
            safePlay(els.video);
            syncSoundUi();
          });
        }
      } catch {
        els.video.muted = true;
      }
    } else {
      els.video.muted = true;
      safePlay(els.video);
    }

    syncSoundUi();
  }

  function closeSplash() {
    if (!modalEls || !isOpen) return;
    isOpen = false;
    if (typeof modalEls.video.pause === "function") {
      try {
        modalEls.video.pause();
      } catch {
        // ignora
      }
    }
    modalEls.overlay.classList.add("escala-splash-hidden");
    modalEls.overlay.setAttribute("aria-hidden", "true");

    if (document.body && document.body.style) {
      document.body.style.overflow = savedBodyOverflow;
    }
    if (typeof document.removeEventListener === "function") {
      document.removeEventListener("keydown", onKeyDown);
    }
    if (previousFocusEl && typeof previousFocusEl.focus === "function") {
      try {
        previousFocusEl.focus();
      } catch {
        // ignora
      }
    }
    previousFocusEl = null;
  }

  function injectHeroWatchButton() {
    if (document.getElementById("heroWatchVideoBtn")) return;
    const anchor =
      document.getElementById("heroSignupCta") || document.getElementById("heroLoginCta");
    const container = anchor ? anchor.parentElement : null;
    if (!container || typeof container.appendChild !== "function") return;

    if (container.classList && typeof container.classList.add === "function") {
      container.classList.add("sm:flex-wrap");
    }

    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "heroWatchVideoBtn";
    btn.className =
      "inline-flex items-center justify-center gap-2 bg-white/5 hover:bg-white/15 border border-teal-400/35 text-teal-200 hover:text-white font-semibold text-sm px-4 py-3 rounded-xl transition cursor-pointer";
    btn.innerHTML =
      '<svg class="w-4 h-4 shrink-0 text-teal-300" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">' +
      '<path d="M8 5.14v14l11-7-11-7z"/>' +
      "</svg>" +
      "<span>Assistir vídeo (1m42)</span>";
    btn.addEventListener("click", () => openSplash({ fromUserGesture: true }));
    container.appendChild(btn);
  }

  function init() {
    if (typeof window === "undefined" || !window.location) return;
    if (isLegacyRedirectUrl(window.location)) return;

    injectHeroWatchButton();

    const trigger = detectSplashTrigger(window.location.search || "");
    if (!trigger.shouldOpen) return;

    if (!trigger.force) {
      if (hasSeenInSession()) return;
      markSeenInSession();
    }

    openSplash({ fromUserGesture: false });
  }

  if (typeof window !== "undefined") {
    window.__escalaSplash = {
      detectSplashTrigger,
      isLegacyRedirectUrl,
      openSplash,
      closeSplash,
      SESSION_KEY,
    };
  }

  if (typeof document !== "undefined" && document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
