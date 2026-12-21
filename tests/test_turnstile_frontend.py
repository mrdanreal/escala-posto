"""Integração frontend + CSP + backend do Cloudflare Turnstile em /app (signup e waitlist)."""

import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC = REPO_ROOT / "static"
INDEX_HTML_PATH = STATIC / "index.html"
APP_JS_PATH = STATIC / "app.js"


def _load_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminTurnstile123!")
    monkeypatch.delenv("TURNSTILE_SITE_KEY", raising=False)
    monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)
    for mod in ("main", "database"):
        sys.modules.pop(mod, None)
    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    return database, main, TestClient(main.app)


def _parse_csp(resp) -> dict[str, list[str]]:
    csp = resp.headers.get("content-security-policy", "")
    return {part.split()[0]: part.split()[1:] for part in (p.strip() for p in csp.split(";")) if part}


def test_turnstile_frontend_assets_and_csp_compatibility():
    html = INDEX_HTML_PATH.read_text(encoding="utf-8")
    js = APP_JS_PATH.read_text(encoding="utf-8")

    # Contêineres dedicados para renderização explícita em signup e waitlist (ocultos por padrão)
    assert 'id="signupTurnstileWrap"' in html
    assert 'id="signupTurnstileWidget"' in html
    assert 'id="waitlistTurnstileWrap"' in html
    assert 'id="waitlistTurnstileWidget"' in html
    # Script externo NÃO deve ser incluído de forma incondicional no HTML estático
    assert "challenges.cloudflare.com" not in html

    # Carregamento condicional sob demanda + envio de turnstile_token + mensagens e reset
    assert "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit" in js
    assert "turnstile_token" in js
    assert "turnstile.render" in js
    assert "turnstile.reset" in js
    assert "Conclua a verificação de segurança antes de continuar." in js


def test_csp_allows_turnstile_script_frame_and_connect(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch)

    app_csp = _parse_csp(client.get("/app"))
    assert "https://challenges.cloudflare.com" in app_csp["script-src"]
    assert "https://challenges.cloudflare.com" in app_csp["script-src-elem"]
    assert app_csp["frame-src"] == ["https://challenges.cloudflare.com"]
    assert app_csp["connect-src"] == ["'self'", "https://challenges.cloudflare.com"]
    assert app_csp["object-src"] == ["'none'"]
    assert app_csp["frame-ancestors"] == ["'none'"]

    root_csp = _parse_csp(client.get("/"))
    assert "https://challenges.cloudflare.com" in root_csp["script-src"]
    assert root_csp["frame-src"] == ["https://challenges.cloudflare.com"]
    assert root_csp["connect-src"] == ["'self'"]


def test_backend_signup_and_waitlist_turnstile_enabled_and_disabled(tmp_path, monkeypatch):
    _, main_mod, client = _load_app(tmp_path, monkeypatch)

    signup_payload = {
        "organization_name": "Rede Turnstile",
        "station_name": "Posto Central",
        "username": "gestor_ts_off",
        "email": "gestor.off@posto.com.br",
        "password": "SenhaForte123!",
        "accepted_terms": True,
    }
    waitlist_payload = {
        "name": "Maria Souza",
        "station_name": "Posto Sul",
        "email": "maria.off@posto.com.br",
        "whatsapp": "(11) 99999-0000",
        "source": "signup_limit",
    }

    # 1) Turnstile desabilitado -> ambos funcionam sem token
    cfg_off = client.get("/api/public/signup-config").json()
    assert cfg_off["turnstile_enabled"] is False
    assert cfg_off["turnstile_site_key"] == ""
    assert client.post("/api/public/waitlist", json=waitlist_payload).status_code == 200
    assert client.post("/api/signup", json=signup_payload).status_code == 200

    # 2) Turnstile habilitado -> token ausente/inválido retorna 400; token válido retorna 200
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "0x4AAAAAAA_site_key_test")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "0x4AAAAAAA_secret_key_test")

    cfg_on = client.get("/api/public/signup-config").json()
    assert cfg_on["turnstile_enabled"] is True
    assert cfg_on["turnstile_site_key"] == "0x4AAAAAAA_site_key_test"

    verified_tokens: list[str] = []

    def _fake_siteverify(secret: str, token: str, remote_ip: str = ""):
        assert secret == "0x4AAAAAAA_secret_key_test"
        verified_tokens.append(token)
        return {"success": token == "tok-valido-123"}

    monkeypatch.setattr(main_mod, "_call_turnstile_siteverify", _fake_siteverify)

    signup_on = {
        **signup_payload,
        "username": "gestor_ts_on",
        "email": "gestor.on@posto.com.br",
    }
    waitlist_on = {
        **waitlist_payload,
        "email": "maria.on@posto.com.br",
    }

    # Ausente -> 400
    assert client.post("/api/signup", json=signup_on).status_code == 400
    assert client.post("/api/public/waitlist", json=waitlist_on).status_code == 400

    # Inválido -> 400
    assert client.post("/api/signup", json={**signup_on, "turnstile_token": "tok-invalido"}).status_code == 400
    assert (
        client.post("/api/public/waitlist", json={**waitlist_on, "turnstile_token": "tok-invalido"}).status_code == 400
    )

    # Válido -> 200
    assert client.post("/api/signup", json={**signup_on, "turnstile_token": "tok-valido-123"}).status_code == 200
    assert (
        client.post("/api/public/waitlist", json={**waitlist_on, "turnstile_token": "tok-valido-123"}).status_code == 200
    )
    assert verified_tokens == ["tok-invalido", "tok-invalido", "tok-valido-123", "tok-valido-123"]


def test_turnstile_frontend_lifecycle_in_node_vm():
    node_bin = shutil.which("node")
    assert node_bin, "Node.js é obrigatório para validar o ciclo de vida do Turnstile em static/app.js"

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const appCode = fs.readFileSync(process.env.APP_JS_PATH, "utf8");

function makeClassList(initial = []) {
  const set = new Set(initial.filter(Boolean));
  return {
    add(...cls) { cls.forEach((c) => c && set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return !!force;
    },
    contains(c) { return set.has(c); },
  };
}

function makeEl(id, initialClasses = []) {
  const listeners = {};
  return {
    id,
    innerHTML: "",
    textContent: "",
    value: "",
    checked: false,
    disabled: false,
    className: "",
    classList: makeClassList(initialClasses),
    dataset: {},
    style: {},
    focus() {},
    setAttribute(k, v) { this[k] = v; },
    getAttribute(k) { return this[k] ?? null; },
    querySelectorAll() { return []; },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    _emit(ev) { (listeners[ev] || []).forEach((fn) => fn()); },
  };
}

async function runScenario({ turnstileEnabled, siteKey, limitReached, failFirstPost }) {
  const els = {
    authLoginPanel: makeEl("authLoginPanel"),
    authSignupPanel: makeEl("authSignupPanel", ["hidden"]),
    authForgotPanel: makeEl("authForgotPanel", ["hidden"]),
    authResetPanel: makeEl("authResetPanel", ["hidden"]),
    signupTurnstileWrap: makeEl("signupTurnstileWrap", ["hidden"]),
    waitlistTurnstileWrap: makeEl("waitlistTurnstileWrap", ["hidden"]),
    signupError: makeEl("signupError", ["hidden"]),
    waitlistError: makeEl("waitlistError", ["hidden"]),
  };
  const appendedScripts = [];
  const renderedWidgets = [];
  const resetCalls = [];
  const posted = [];
  let postAttempt = 0;

  const win = {
    innerWidth: 1440,
    innerHeight: 900,
    addEventListener() {},
  };

  const doc = {
    getElementById(id) {
      if (!els[id]) els[id] = makeEl(id);
      return els[id];
    },
    querySelector(sel) {
      if (sel === 'script[data-turnstile-script="1"]') {
        return appendedScripts.find((s) => s.dataset.turnstileScript === "1") || null;
      }
      return null;
    },
    querySelectorAll() { return []; },
    createElement(tag) {
      const listeners = {};
      return {
        tagName: tag.toUpperCase(),
        src: "",
        async: false,
        defer: false,
        dataset: {},
        parentNode: null,
        addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
        _emit(ev) { (listeners[ev] || []).forEach((fn) => fn()); },
      };
    },
    head: {
      appendChild(node) {
        node.parentNode = this;
        appendedScripts.push(node);
        // Simula carga do script oficial challenges.cloudflare.com/turnstile/v0/api.js?render=explicit
        win.turnstile = {
          render(container, opts) {
            const widgetId = `w-${renderedWidgets.length + 1}`;
            renderedWidgets.push({ widgetId, containerId: container.id, opts });
            return widgetId;
          },
          reset(widgetId) {
            resetCalls.push(widgetId);
          },
          remove() {},
        };
        node._emit("load");
      },
      removeChild(node) {
        const idx = appendedScripts.indexOf(node);
        if (idx >= 0) appendedScripts.splice(idx, 1);
      },
    },
    addEventListener() {},
    documentElement: { setAttribute() {}, removeAttribute() {}, classList: makeClassList() },
    hidden: false,
  };

  const sandbox = {
    console,
    document: doc,
    window: win,
    location: { pathname: "/app", hash: "#signup", search: "", reload() {} },
    history: { replaceState() {} },
    localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
    URLSearchParams,
    fetch: async (url, opts = {}) => {
      if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
      if (url === "/api/public/signup-config") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            public_signup_enabled: true,
            public_signup_open: !limitReached,
            signup_limit_reached: limitReached,
            signup_spots_limited: limitReached,
            beta_invite_allowed: true,
            default_trial_days: 14,
            default_max_stations_trial: 1,
            active_terms_version: "2026.2",
            support_email: "suporte@escalaposto.com.br",
            turnstile_enabled: turnstileEnabled,
            turnstile_site_key: siteKey,
            legal_terms: { terms_version: "2026.2", sections: [] },
          }),
        };
      }
      if ((url === "/api/signup" || url === "/api/public/waitlist") && opts.method === "POST") {
        postAttempt += 1;
        const body = JSON.parse(opts.body);
        posted.push({ url, body });
        if (failFirstPost && postAttempt === 1) {
          return { ok: false, status: 400, json: async () => ({ detail: "Falha simulada no servidor." }) };
        }
        return {
          ok: true,
          status: 200,
          json: async () =>
            url === "/api/signup"
              ? { ok: true, trial_days: 14 }
              : { ok: true, lead: body, message: "Você está na fila de espera!", support_email: "suporte@escalaposto.com.br" },
        };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    },
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval() {},
    Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
    encodeURIComponent, decodeURIComponent,
  };
  sandbox.globalThis = sandbox;
  const ctx = vm.createContext(sandbox);
  vm.runInContext(appCode, ctx, { filename: "static/app.js" });
  ctx.showToast = () => {};

  await new Promise((r) => setTimeout(r, 30));

  return { ctx, els, appendedScripts, renderedWidgets, resetCalls, posted };
}

(async () => {
  // 1) Turnstile desligado: zero scripts externos, wraps ocultos, signup envia sem bloqueio
  const off = await runScenario({ turnstileEnabled: false, siteKey: "", limitReached: false, failFirstPost: false });
  off.els.signupOrgName = off.els.signupOrgName || off.ctx.document.getElementById("signupOrgName");
  off.ctx.document.getElementById("signupOrgName").value = "Posto Off";
  off.ctx.document.getElementById("signupStationName").value = "Unidade 1";
  off.ctx.document.getElementById("signupUsername").value = "gestor_off";
  off.ctx.document.getElementById("signupEmail").value = "off@posto.com.br";
  off.ctx.document.getElementById("signupPassword").value = "SenhaForte123!";
  off.ctx.document.getElementById("signupAcceptTerms").checked = true;
  await vm.runInContext("fazerSignup()", off.ctx);

  // 2) Turnstile ligado no signup: carrega api.js?render=explicit, bloqueia sem token,
  //    limpa em expired-callback/error-callback, reseta no erro HTTP e envia token válido na 2ª tentativa
  const signupOn = await runScenario({
    turnstileEnabled: true,
    siteKey: "0x4AAAAAAA_signup_key",
    limitReached: false,
    failFirstPost: true,
  });
  signupOn.ctx.document.getElementById("signupOrgName").value = "Posto On";
  signupOn.ctx.document.getElementById("signupStationName").value = "Matriz";
  signupOn.ctx.document.getElementById("signupUsername").value = "gestor_on";
  signupOn.ctx.document.getElementById("signupEmail").value = "on@posto.com.br";
  signupOn.ctx.document.getElementById("signupPassword").value = "SenhaForte123!";
  signupOn.ctx.document.getElementById("signupAcceptTerms").checked = true;

  // Tentativa sem token -> bloqueia no frontend
  await vm.runInContext("fazerSignup()", signupOn.ctx);
  const blockedSignupErr = signupOn.els.signupError.textContent;
  const postedAfterBlockedSignup = signupOn.posted.length;

  // Callback -> expired-callback -> deve voltar a bloquear
  const signupWidget = signupOn.renderedWidgets[0];
  signupWidget.opts.callback("tok-expirado");
  signupWidget.opts["expired-callback"]();
  await vm.runInContext("fazerSignup()", signupOn.ctx);
  const expiredSignupBlocked = signupOn.posted.length === 0;

  // Callback -> error-callback -> deve voltar a bloquear
  signupWidget.opts.callback("tok-com-erro");
  signupWidget.opts["error-callback"]();
  await vm.runInContext("fazerSignup()", signupOn.ctx);
  const errorCbSignupBlocked = signupOn.posted.length === 0;

  // Token 1 -> servidor retorna 400 -> widget é resetado e token limpo
  signupWidget.opts.callback("tok-tentativa-1");
  await vm.runInContext("fazerSignup()", signupOn.ctx);
  const resetAfterFail = [...signupOn.resetCalls];

  // Sem novo token após reset -> bloqueia novamente
  await vm.runInContext("fazerSignup()", signupOn.ctx);
  const blockedAfterReset = signupOn.posted.length === 1;

  // Token 2 -> sucesso
  signupWidget.opts.callback("tok-tentativa-2");
  await vm.runInContext("fazerSignup()", signupOn.ctx);

  // 3) Turnstile ligado na fila de espera (waitlist) + alternância para convite beta
  const wlOn = await runScenario({
    turnstileEnabled: true,
    siteKey: "0x4AAAAAAA_wl_key",
    limitReached: true,
    failFirstPost: true,
  });
  wlOn.ctx.document.getElementById("waitlistName").value = "Carlos Lima";
  wlOn.ctx.document.getElementById("waitlistStationName").value = "Posto Avenida";
  wlOn.ctx.document.getElementById("waitlistEmail").value = "carlos@avenida.com.br";
  wlOn.ctx.document.getElementById("waitlistWhatsapp").value = "(11) 99999-1111";

  // Sem token -> bloqueia
  await vm.runInContext("enviarFilaEspera()", wlOn.ctx);
  const blockedWlErr = wlOn.els.waitlistError.textContent;
  const postedAfterBlockedWl = wlOn.posted.length;

  // Erro no POST -> reseta widget waitlist
  const wlWidget = wlOn.renderedWidgets[0];
  wlWidget.opts.callback("tok-wl-1");
  await vm.runInContext("enviarFilaEspera()", wlOn.ctx);
  const wlResetAfterFail = [...wlOn.resetCalls];

  // Novo token -> sucesso
  wlWidget.opts.callback("tok-wl-2");
  await vm.runInContext("enviarFilaEspera()", wlOn.ctx);

  // Alterna para convite beta -> renderiza também o widget de signup com o mesmo script já carregado
  vm.runInContext("alternarModoCadastroBeta(true)", wlOn.ctx);
  await new Promise((r) => setTimeout(r, 20));

  process.stdout.write(JSON.stringify({
    off: {
      scriptsCount: off.appendedScripts.length,
      wrapHidden: off.els.signupTurnstileWrap.classList.contains("hidden"),
      posted: off.posted,
    },
    signupOn: {
      scriptSrcs: signupOn.appendedScripts.map((s) => s.src),
      renderedCount: signupOn.renderedWidgets.length,
      widgetAction: signupWidget.opts.action,
      widgetSitekey: signupWidget.opts.sitekey,
      wrapHidden: signupOn.els.signupTurnstileWrap.classList.contains("hidden"),
      blockedSignupErr,
      postedAfterBlockedSignup,
      expiredSignupBlocked,
      errorCbSignupBlocked,
      resetAfterFail,
      blockedAfterReset,
      posted: signupOn.posted,
    },
    wlOn: {
      scriptSrcs: wlOn.appendedScripts.map((s) => s.src),
      renderedContainers: wlOn.renderedWidgets.map((w) => ({ containerId: w.containerId, action: w.opts.action })),
      blockedWlErr,
      postedAfterBlockedWl,
      wlResetAfterFail,
      posted: wlOn.posted,
    },
  }));
})();
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={**os.environ, "APP_JS_PATH": str(APP_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Turnstile VM harness failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    res = json.loads(proc.stdout)

    # Turnstile desligado -> zero requisições externas
    assert res["off"]["scriptsCount"] == 0
    assert res["off"]["wrapHidden"] is True
    assert len(res["off"]["posted"]) == 1
    assert res["off"]["posted"][0]["url"] == "/api/signup"
    assert res["off"]["posted"][0]["body"]["turnstile_token"] == ""

    # Turnstile ligado no signup
    s = res["signupOn"]
    assert s["scriptSrcs"] == ["https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"]
    assert s["renderedCount"] == 1
    assert s["widgetAction"] == "signup"
    assert s["widgetSitekey"] == "0x4AAAAAAA_signup_key"
    assert s["wrapHidden"] is False
    assert s["blockedSignupErr"] == "Conclua a verificação de segurança antes de continuar."
    assert s["postedAfterBlockedSignup"] == 0
    assert s["expiredSignupBlocked"] is True
    assert s["errorCbSignupBlocked"] is True
    assert s["resetAfterFail"] == ["w-1"]
    assert s["blockedAfterReset"] is True
    assert [p["body"]["turnstile_token"] for p in s["posted"]] == ["tok-tentativa-1", "tok-tentativa-2"]

    # Turnstile ligado na fila de espera + alternância para convite beta
    w = res["wlOn"]
    assert w["scriptSrcs"] == ["https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"]
    assert w["blockedWlErr"] == "Conclua a verificação de segurança antes de continuar."
    assert w["postedAfterBlockedWl"] == 0
    assert w["wlResetAfterFail"] == ["w-1"]
    assert [p["body"]["turnstile_token"] for p in w["posted"]] == ["tok-wl-1", "tok-wl-2"]
    assert w["renderedContainers"] == [
        {"containerId": "waitlistTurnstileWidget", "action": "waitlist"},
        {"containerId": "signupTurnstileWidget", "action": "signup"},
    ]
