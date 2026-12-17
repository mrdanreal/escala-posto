"""Testes automatizados da separação Landing Page (/), SPA (/app), App da Equipe (/equipe)
e compatibilidade de links/redirects (incluindo reset de senha e deep links de autenticação).
"""

import importlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import mailer

REPO_ROOT = Path(__file__).resolve().parent.parent
LANDING_JS_PATH = REPO_ROOT / "static" / "landing.js"
APP_JS_PATH = REPO_ROOT / "static" / "app.js"


def _load_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminLanding123!")
    monkeypatch.delenv("DATABASE_URL", raising=False)

    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    return database, main, TestClient(main.app)


def test_landing_page_raiz_conteudo_planos_faq_e_ctas(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch)

    r = client.get("/")
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-cache"
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"
    html = r.text

    # Assets corretos da landing (sem carregar o bundle SPA)
    assert "/static/landing.js" in html
    assert "/static/styles.css" in html
    assert "/static/app.js" not in html

    # Hero: 5x2 e 12x36, EC 141/2026 (44h -> 42h -> 40h), Laudo SHA-256, Folha/REP-P 671
    assert "5x2 e 12x36" in html
    assert "EC" in html and "141/2026" in html
    assert "44h" in html and "42h" in html and "40h" in html
    assert "SHA-256" in html
    assert "REP-P" in html and "671" in html

    # Benefícios / diferenciais
    assert "Zero burocracia" in html
    assert "10 regras" in html
    assert "/equipe" in html

    # Tabela de planos + toggle Mensal / Anual (-20%) conforme monetization-and-roadmap.md
    assert 'id="btnBillingMonthly"' in html
    assert 'id="btnBillingAnnual"' in html
    assert "-20%" in html
    assert "Trial Gratuito" in html
    assert "Posto Único" in html
    assert "R$ 149" in html
    assert "R$ 119" in html
    assert "Rede" in html
    assert "R$ 499" in html
    assert "R$ 399" in html
    assert "Corporativo / Parceiro Contábil" in html

    # FAQ jurídico/operacional
    assert 'id="faqAccordion"' in html
    assert "FAQ Jurídico" in html

    # CTAs claros apontando para /app#signup e /app (com prazo dinâmico data-trial-days e fallback 14)
    plain_html = re.sub(r"<[^>]+>", "", html)
    assert "data-trial-days" in html
    assert "14 dias" not in html
    assert "Testar grátis por 14 dias (sem cartão)" in plain_html
    assert 'href="/app#signup"' in html
    assert "Já tenho conta / Entrar" in html
    assert 'href="/app"' in html


def test_rotas_app_e_equipe_e_compatibilidade_reset_password(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch)

    # /app e /app/ servem a SPA intacta
    for path in ("/app", "/app/"):
        r_app = client.get(path)
        assert r_app.status_code == 200
        assert r_app.headers.get("cache-control") == "no-cache"
        assert "/static/app.js" in r_app.text
        assert 'id="authLoginPanel"' in r_app.text
        assert 'id="authSignupPanel"' in r_app.text
        assert 'id="authResetPanel"' in r_app.text
        assert 'href="/"' in r_app.text

    # /equipe continua servindo o App mobile da equipe
    r_crew = client.get("/equipe")
    assert r_crew.status_code == 200
    assert r_crew.headers.get("cache-control") == "no-cache"
    assert "/static/crew.js" in r_crew.text
    assert 'id="crewApp"' in r_crew.text

    # /reset-password sem e com token redireciona para /app#reset...
    r_rp_no_tok = client.get("/reset-password", follow_redirects=False)
    assert r_rp_no_tok.status_code == 302
    assert r_rp_no_tok.headers["location"] == "/app#reset"

    r_rp_tok = client.get("/reset-password?token=abc_123-XYZ", follow_redirects=False)
    assert r_rp_tok.status_code == 302
    assert r_rp_tok.headers["location"] == "/app#reset-token=abc_123-XYZ"


def test_email_reset_senha_aponta_para_app_sem_duplicar_prefixo(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch)
    mailer.clear_dev_outbox()

    # Cria conta via signup público
    r_s = client.post(
        "/api/signup",
        json={
            "organization_name": "Rede Link Reset",
            "station_name": "Posto Centro",
            "station_code": "PC",
            "username": "gestor_link",
            "email": "gestor.link@posto.com.br",
            "password": "Password123",
            "accepted_terms": True,
        },
    )
    assert r_s.status_code == 200
    client.post("/api/logout")

    # 1) Sem APP_BASE_URL -> usa request.base_url + /app#reset-token=...
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    mailer.clear_dev_outbox()
    assert client.post("/api/auth/forgot-password", json={"identifier": "gestor.link@posto.com.br"}).status_code == 200
    outbox1 = mailer.get_dev_outbox()
    assert len(outbox1) == 1
    assert re.search(r"http://testserver/app#reset-token=\S+", outbox1[0]["text"])
    assert "/app/app" not in outbox1[0]["text"]

    # 2) APP_BASE_URL na raiz do domínio -> gera https://escalaposto.com.br/app#reset-token=...
    monkeypatch.setenv("APP_BASE_URL", "https://escalaposto.com.br/")
    mailer.clear_dev_outbox()
    assert client.post("/api/auth/forgot-password", json={"identifier": "gestor.link@posto.com.br"}).status_code == 200
    outbox2 = mailer.get_dev_outbox()
    assert len(outbox2) == 1
    assert re.search(r"https://escalaposto\.com\.br/app#reset-token=\S+", outbox2[0]["text"])
    assert 'href="https://escalaposto.com.br/app#reset-token=' in outbox2[0]["html"]

    # 3) APP_BASE_URL já terminando em /app -> não duplica /app/app
    monkeypatch.setenv("APP_BASE_URL", "https://escalaposto.com.br/app")
    mailer.clear_dev_outbox()
    assert client.post("/api/auth/forgot-password", json={"identifier": "gestor.link@posto.com.br"}).status_code == 200
    outbox3 = mailer.get_dev_outbox()
    assert len(outbox3) == 1
    assert re.search(r"https://escalaposto\.com\.br/app#reset-token=\S+", outbox3[0]["text"])
    assert "/app/app" not in outbox3[0]["text"]


def test_landing_js_toggle_anual_faq_e_redirect_legado():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.env.LANDING_JS_PATH, "utf8");

function makeClassList(initial = []) {
  const s = new Set(initial);
  return {
    add(...c) { c.forEach((x) => s.add(x)); },
    remove(...c) { c.forEach((x) => s.delete(x)); },
    toggle(c, force) {
      if (force === undefined) { if (s.has(c)) { s.delete(c); return false; } s.add(c); return true; }
      if (force) s.add(c); else s.delete(c);
      return !!force;
    },
    contains(c) { return s.has(c); },
  };
}

function makeEl(id, { dataset = {}, classes = [], text = "", attrs = {} } = {}) {
  const listeners = {};
  const el = {
    id,
    dataset: { ...dataset },
    classList: makeClassList(classes),
    textContent: text,
    href: "",
    _attrs: { ...attrs },
    setAttribute(k, v) { this._attrs[k] = String(v); },
    getAttribute(k) { return this._attrs[k] ?? null; },
    addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
    click() { (listeners.click || []).forEach((fn) => fn()); },
    closest() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
  return el;
}

// Cenário 1: link legado /#reset-token=abc redireciona para /app#reset-token=abc
let redirectedTo = null;
const legacyCtx = vm.createContext({
  window: { location: { hash: "#reset-token=legado123", replace(url) { redirectedTo = url; } } },
  document: { getElementById() { return null; }, querySelectorAll() { return []; } },
  fetch: async () => ({ ok: false }),
});
vm.runInContext(code, legacyCtx, { filename: "static/landing.js" });

// Cenário 2: toggle Mensal/Anual (-20%) e FAQ accordion
const btnMonthly = makeEl("btnBillingMonthly", { dataset: { billing: "monthly" }, attrs: { "aria-pressed": "true" } });
const btnAnnual = makeEl("btnBillingAnnual", { dataset: { billing: "annual" }, attrs: { "aria-pressed": "false" } });
const priceSingle = makeEl("p1", { dataset: { monthly: "R$ 149", annual: "R$ 119" }, text: "R$ 149" });
const priceNet = makeEl("p2", { dataset: { monthly: "R$ 499", annual: "R$ 399" }, text: "R$ 499" });
const noteSingle = makeEl("n1", { dataset: { monthly: "Mensal", annual: "Anual" }, text: "Mensal" });

const faqBody = makeEl("faqBody", { classes: ["hidden"] });
const faqIcon = makeEl("faqIcon", { text: "+" });
const faqTrigger = makeEl("faqTrigger", { attrs: { "aria-expanded": "false" } });
const faqItem = {
  querySelector(sel) {
    if (sel === ".faq-body") return faqBody;
    return null;
  },
};
faqTrigger.closest = () => faqItem;
faqTrigger.querySelector = (sel) => (sel === ".faq-icon" ? faqIcon : null);

const byId = { btnBillingMonthly: btnMonthly, btnBillingAnnual: btnAnnual };
const bySel = {
  ".billing-toggle-btn": [btnMonthly, btnAnnual],
  ".plan-price": [priceSingle, priceNet],
  ".plan-billing-note": [noteSingle],
  ".faq-trigger": [faqTrigger],
};

const uiCtx = vm.createContext({
  window: { location: { hash: "", replace() {} } },
  document: {
    getElementById(id) { return byId[id] || null; },
    querySelectorAll(sel) { return bySel[sel] || []; },
  },
  fetch: async () => ({ ok: false }),
  encodeURIComponent,
});
vm.runInContext(code, uiCtx, { filename: "static/landing.js" });

btnAnnual.click();
const annualSnap = {
  single: priceSingle.textContent,
  net: priceNet.textContent,
  note: noteSingle.textContent,
  annualPressed: btnAnnual.getAttribute("aria-pressed"),
  monthlyPressed: btnMonthly.getAttribute("aria-pressed"),
};

btnMonthly.click();
const monthlySnap = {
  single: priceSingle.textContent,
  net: priceNet.textContent,
  note: noteSingle.textContent,
  annualPressed: btnAnnual.getAttribute("aria-pressed"),
  monthlyPressed: btnMonthly.getAttribute("aria-pressed"),
};

faqTrigger.click();
const faqOpened = {
  expanded: faqTrigger.getAttribute("aria-expanded"),
  bodyHidden: faqBody.classList.contains("hidden"),
};
faqTrigger.click();
const faqClosed = {
  expanded: faqTrigger.getAttribute("aria-expanded"),
  bodyHidden: faqBody.classList.contains("hidden"),
};

process.stdout.write(JSON.stringify({ redirectedTo, annualSnap, monthlySnap, faqOpened, faqClosed }));
"""

    proc = subprocess.run(
        [node_bin, "-e", script],
        env={**os.environ, "LANDING_JS_PATH": str(LANDING_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node harness failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    data = json.loads(proc.stdout)

    assert data["redirectedTo"] == "/app#reset-token=legado123"
    assert data["annualSnap"] == {
        "single": "R$ 119",
        "net": "R$ 399",
        "note": "Anual",
        "annualPressed": "true",
        "monthlyPressed": "false",
    }
    assert data["monthlySnap"] == {
        "single": "R$ 149",
        "net": "R$ 499",
        "note": "Mensal",
        "annualPressed": "false",
        "monthlyPressed": "true",
    }
    assert data["faqOpened"] == {"expanded": "true", "bodyHidden": False}
    assert data["faqClosed"] == {"expanded": "false", "bodyHidden": True}


def test_app_js_resolve_initial_auth_route_signup_login_e_reset():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.env.APP_JS_PATH, "utf8");

function makeClassList(initial = []) {
  const s = new Set(initial);
  return {
    add(...c) { c.forEach((x) => s.add(x)); },
    remove(...c) { c.forEach((x) => s.delete(x)); },
    toggle(c, force) {
      if (force === undefined) { if (s.has(c)) { s.delete(c); return false; } s.add(c); return true; }
      if (force) s.add(c); else s.delete(c);
      return !!force;
    },
    contains(c) { return s.has(c); },
  };
}

function makeEl(id) {
  return {
    id,
    innerHTML: "",
    textContent: "",
    value: "",
    checked: false,
    disabled: false,
    className: "",
    classList: makeClassList(),
    dataset: {},
    setAttribute() {},
    getAttribute() { return null; },
    querySelectorAll() { return []; },
    addEventListener() {},
  };
}

async function runCase({ hash = "", search = "", publicSignupEnabled = true }) {
  const els = {};
  const doc = {
    documentElement: { classList: makeClassList() },
    getElementById(id) {
      if (!els[id]) els[id] = makeEl(id);
      return els[id];
    },
    addEventListener() {},
  };
  const sandbox = {
    console,
    document: doc,
    window: { innerWidth: 1440, innerHeight: 900 },
    location: { pathname: "/app", hash, search, reload() {} },
    history: { replaceState() {} },
    URLSearchParams,
    localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
    fetch: async (url) => {
      if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
      if (url === "/api/public/signup-config") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            public_signup_enabled: publicSignupEnabled,
            default_trial_days: 14,
            default_max_stations_trial: 1,
            active_terms_version: "2026.2",
            legal_terms: { terms_version: "2026.2", sections: [] },
          }),
        };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    },
    setTimeout,
    clearTimeout,
    Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
    encodeURIComponent, decodeURIComponent,
  };
  sandbox.globalThis = sandbox;
  const ctx = vm.createContext(sandbox);
  vm.runInContext(code, ctx, { filename: "static/app.js" });
  await new Promise((r) => setTimeout(r, 20));
  return {
    route: vm.runInContext("resolveInitialAuthRoute()", ctx),
    loginHidden: els.authLoginPanel.classList.contains("hidden"),
    signupHidden: els.authSignupPanel.classList.contains("hidden"),
    resetHidden: els.authResetPanel.classList.contains("hidden"),
    resetTokenVal: els.resetToken ? els.resetToken.value : "",
    promoVal: els.signupPromoCode ? els.signupPromoCode.value : "",
  };
}

(async () => {
  const out = {
    hashSignup: await runCase({ hash: "#signup" }),
    querySignupPromo: await runCase({ search: "?mode=signup&promo=posto30" }),
    signupDisabledFallback: await runCase({ hash: "#signup", publicSignupEnabled: false }),
    hashResetToken: await runCase({ hash: "#reset-token=tok_abc_99" }),
    queryResetToken: await runCase({ search: "?token=tok_q_55" }),
    defaultLogin: await runCase({}),
  };
  process.stdout.write(JSON.stringify(out));
})();
"""

    proc = subprocess.run(
        [node_bin, "-e", script],
        env={**os.environ, "APP_JS_PATH": str(APP_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node harness failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    out = json.loads(proc.stdout)

    assert out["hashSignup"]["signupHidden"] is False
    assert out["hashSignup"]["loginHidden"] is True

    assert out["querySignupPromo"]["signupHidden"] is False
    assert out["querySignupPromo"]["promoVal"] == "POSTO30"

    assert out["signupDisabledFallback"]["signupHidden"] is True
    assert out["signupDisabledFallback"]["loginHidden"] is False

    assert out["hashResetToken"]["resetHidden"] is False
    assert out["hashResetToken"]["resetTokenVal"] == "tok_abc_99"

    assert out["queryResetToken"]["resetHidden"] is False
    assert out["queryResetToken"]["resetTokenVal"] == "tok_q_55"

    assert out["defaultLogin"]["loginHidden"] is False
    assert out["defaultLogin"]["signupHidden"] is True
