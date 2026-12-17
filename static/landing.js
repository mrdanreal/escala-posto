(function () {
  // Retrocompatibilidade para links antigos de recuperação de senha (/#reset-token=...)
  if (typeof window !== "undefined" && window.location && /^#(?:.*&)?reset-token=/.test(window.location.hash || "")) {
    window.location.replace("/app" + window.location.hash);
    return;
  }

  // Redireciona links de convite/cupom na raiz (/?convite=..., /?cupom=...) diretamente para /app
  if (typeof window !== "undefined" && window.location && window.location.search && typeof URLSearchParams === "function") {
    const params = new URLSearchParams(window.location.search);
    if (params.get("convite") || params.get("cupom") || params.get("invite")) {
      window.location.replace("/app" + window.location.search + (window.location.hash || ""));
      return;
    }
  }

  function setBillingCycle(cycle) {
    const isAnnual = cycle === "annual";
    const btnMonthly = document.getElementById("btnBillingMonthly");
    const btnAnnual = document.getElementById("btnBillingAnnual");

    if (btnMonthly) {
      btnMonthly.setAttribute("aria-pressed", String(!isAnnual));
      btnMonthly.classList.toggle("bg-slate-900", !isAnnual);
      btnMonthly.classList.toggle("text-white", !isAnnual);
      btnMonthly.classList.toggle("text-slate-600", isAnnual);
    }
    if (btnAnnual) {
      btnAnnual.setAttribute("aria-pressed", String(isAnnual));
      btnAnnual.classList.toggle("bg-slate-900", isAnnual);
      btnAnnual.classList.toggle("text-white", isAnnual);
      btnAnnual.classList.toggle("text-slate-600", !isAnnual);
    }

    document.querySelectorAll(".plan-price").forEach((el) => {
      const val = isAnnual ? el.dataset.annual : el.dataset.monthly;
      if (val) el.textContent = val;
    });

    document.querySelectorAll(".plan-billing-note").forEach((el) => {
      const note = isAnnual ? el.dataset.annual : el.dataset.monthly;
      if (note) el.textContent = note;
    });
  }

  function initBillingToggle() {
    document.querySelectorAll(".billing-toggle-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        setBillingCycle(btn.dataset.billing === "annual" ? "annual" : "monthly");
      });
    });
  }

  function initFaqAccordion() {
    document.querySelectorAll(".faq-trigger").forEach((trigger) => {
      trigger.addEventListener("click", () => {
        const item = trigger.closest(".faq-item");
        if (!item) return;
        const body = item.querySelector(".faq-body");
        const icon = trigger.querySelector(".faq-icon");
        const expanded = trigger.getAttribute("aria-expanded") === "true";
        const nextState = !expanded;
        trigger.setAttribute("aria-expanded", String(nextState));
        if (body) body.classList.toggle("hidden", !nextState);
        if (icon) icon.textContent = nextState ? "\u2212" : "+";
      });
    });
  }

  function initMobileMenu() {
    const btn = document.getElementById("mobileMenuBtn");
    const menu = document.getElementById("mobileMenu");
    if (!btn || !menu) return;

    const toggle = (force) => {
      const open = force !== undefined ? force : menu.classList.contains("hidden");
      menu.classList.toggle("hidden", !open);
      btn.setAttribute("aria-expanded", String(open));
    };

    btn.addEventListener("click", () => toggle());
    menu.querySelectorAll(".mobile-nav-link").forEach((link) => {
      link.addEventListener("click", () => toggle(false));
    });
  }

  function applyDynamicTrialDays(cfg) {
    const raw = cfg && cfg.default_trial_days;
    const days = Number(raw);
    if (!Number.isFinite(days) || days < 1 || days > 365) return;
    const text = String(Math.floor(days));
    document.querySelectorAll("[data-trial-days]").forEach((el) => {
      el.textContent = text;
    });
  }

  function applyWaitlistLandingCtas(cfg) {
    if (!cfg || !cfg.signup_limit_reached || cfg.public_signup_enabled === false) return;
    const links = document.querySelectorAll('a[href="/app#signup"]');
    links.forEach((link) => {
      const firstSpan = typeof link.querySelector === "function" ? link.querySelector("span") : null;
      if (firstSpan && /testar|começar|criar conta/i.test(firstSpan.textContent || "")) {
        firstSpan.textContent = "Entrar na fila de espera";
      } else if (/testar|começar|criar conta/i.test(link.textContent || "")) {
        link.textContent = "Entrar na fila de espera";
      }
    });
  }

  async function hydratePublicSupportEmail() {
    try {
      const res = await fetch("/api/public/signup-config", { cache: "no-store" });
      if (!res.ok) return;
      const cfg = await res.json();
      applyDynamicTrialDays(cfg);
      applyWaitlistLandingCtas(cfg);
      const email = (cfg && cfg.support_email || "").trim();
      if (!email) return;

      const footerLink = document.getElementById("footerSupportEmail");
      if (footerLink) {
        footerLink.href = `mailto:${email}`;
        footerLink.textContent = email;
      }
      const corpLink = document.getElementById("corporateContactLink");
      if (corpLink) {
        corpLink.href = `mailto:${email}?subject=${encodeURIComponent("Plano Corporativo ou Parceiro Contábil")}`;
      }
    } catch {
      // mantém fallback padrão de forma silenciosa
    }
  }

  initBillingToggle();
  initFaqAccordion();
  initMobileMenu();
  hydratePublicSupportEmail();
})();
