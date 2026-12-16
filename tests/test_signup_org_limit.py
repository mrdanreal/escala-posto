"""Testes automatizados para limite configurável de organizações no cadastro público (soft-launch)."""

import importlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = REPO_ROOT / "static" / "app.js"
INDEX_HTML_PATH = REPO_ROOT / "static" / "index.html"


def _load_app(tmp_path, monkeypatch, *, signup_limit_env=None):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminSoftLaunch123!")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    if signup_limit_env is None:
        monkeypatch.delenv("SIGNUP_ORG_LIMIT", raising=False)
    else:
        monkeypatch.setenv("SIGNUP_ORG_LIMIT", str(signup_limit_env))

    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    return database, main, TestClient(main.app)


def _login_superadmin(client: TestClient):
    r = client.post("/api/login", json={"username": "admin", "password": "AdminSoftLaunch123!"})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "superadmin"
    return r


def _signup(
    client: TestClient,
    idx: int,
    *,
    invite_code: str = "",
    promo_code: str = "",
):
    return client.post(
        "/api/signup",
        json={
            "organization_name": f"Rede Posto Soft {idx}",
            "station_name": f"Posto {idx}",
            "station_code": f"P{idx:02d}",
            "username": f"gestor_soft_{idx}",
            "email": f"gestor{idx}@softlaunch.com.br",
            "password": "SenhaSegura123",
            "invite_code": invite_code,
            "promo_code": promo_code,
            "accepted_terms": True,
        },
    )


def _strip_html_tags(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", html or "")


def test_default_sem_limite_exclui_org_superadmin_e_permite_cadastros(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch, signup_limit_env=None)

    # Config pública padrão (sem limite)
    pub0 = client.get("/api/public/signup-config").json()
    assert pub0["public_signup_enabled"] is True
    assert pub0["public_signup_open"] is True
    assert pub0["signup_limit_reached"] is False
    assert pub0["signup_spots_limited"] is False
    assert pub0["beta_invite_allowed"] is True

    # Superadmin vê 0 organizações clientes (a conta técnica da plataforma não conta)
    _login_superadmin(client)
    st0 = client.get("/api/superadmin/settings").json()
    assert st0["signup_org_limit"] == 0
    assert st0["signup_org_limit_source"] == "default"
    assert st0["signup_org_limit_env"] == 0
    assert st0["signup_org_count"] == 0
    assert st0["signup_org_remaining"] is None
    assert st0["signup_limit_reached"] is False
    client.post("/api/logout")

    # Cadastra 3 organizações sem bloqueio
    for i in (1, 2, 3):
        r = _signup(client, i)
        assert r.status_code == 200, r.text
        client.post("/api/logout")

    _login_superadmin(client)
    st3 = client.get("/api/superadmin/settings").json()
    assert st3["signup_org_limit"] == 0
    assert st3["signup_org_count"] == 3
    assert st3["signup_org_remaining"] is None
    assert st3["signup_limit_reached"] is False


def test_limite_via_env_var_bloqueia_ao_atingir_teto_e_expoe_estado_publico(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch, signup_limit_env="2")

    # Personaliza support_email via Superadmin SEM enviar signup_org_limit -> não deve sobrescrever a env var
    _login_superadmin(client)
    r_upd = client.put("/api/superadmin/settings", json={"support_email": "vagas@escalaposto.com.br"})
    assert r_upd.status_code == 200, r_upd.text
    st0 = r_upd.json()
    assert st0["signup_org_limit"] == 2
    assert st0["signup_org_limit_source"] == "env"
    assert st0["signup_org_limit_env"] == 2
    assert st0["signup_org_count"] == 0
    assert st0["signup_org_remaining"] == 2
    assert st0["signup_limit_reached"] is False
    client.post("/api/logout")

    # Antes de atingir o limite: vagas abertas
    pub_open = client.get("/api/public/signup-config").json()
    assert pub_open["public_signup_enabled"] is True
    assert pub_open["public_signup_open"] is True
    assert pub_open["signup_limit_reached"] is False
    assert pub_open["signup_spots_limited"] is True
    assert pub_open["support_email"] == "vagas@escalaposto.com.br"
    # Não vaza contagem exata de clientes no endpoint público
    assert "signup_org_count" not in pub_open

    # 1º e 2º cadastros públicos passam normalmente (exatamente 2 clientes; superadmin não ocupa vaga)
    assert _signup(client, 1).status_code == 200
    client.post("/api/logout")
    assert _signup(client, 2).status_code == 200
    client.post("/api/logout")

    # Estado público agora sinaliza lote cheio, mas mantendo convite beta permitido
    pub_full = client.get("/api/public/signup-config").json()
    assert pub_full["public_signup_enabled"] is True
    assert pub_full["public_signup_open"] is False
    assert pub_full["signup_limit_reached"] is True
    assert pub_full["signup_spots_limited"] is True
    assert pub_full["beta_invite_allowed"] is True
    assert pub_full["support_email"] == "vagas@escalaposto.com.br"

    # 3º cadastro público sem convite beta é bloqueado com HTTP 403 e mensagem amigável com support_email
    r_blk = _signup(client, 3)
    assert r_blk.status_code == 403
    detail = r_blk.json()["detail"]
    assert "vagas" in detail.lower()
    assert "vagas@escalaposto.com.br" in detail
    assert "asaas" not in detail.lower()

    # Valores inválidos ou negativos na env var caem de forma segura para 0 (sem limite)
    monkeypatch.setenv("SIGNUP_ORG_LIMIT", "-10")
    assert client.get("/api/public/signup-config").json()["signup_limit_reached"] is False
    monkeypatch.setenv("SIGNUP_ORG_LIMIT", "invalido")
    assert client.get("/api/public/signup-config").json()["signup_limit_reached"] is False


def test_superadmin_sobrescreve_env_var_em_tempo_real_e_valida_permissoes(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch, signup_limit_env="1")

    # 1º cliente preenche o teto de 1 vindo da env var
    r1 = _signup(client, 1)
    assert r1.status_code == 200

    # Admin comum não pode alterar configurações globais
    assert client.put("/api/superadmin/settings", json={"signup_org_limit": 10}).status_code == 403
    client.post("/api/logout")

    # 2º cliente bloqueado com env var = 1
    assert _signup(client, 2).status_code == 403

    # Superadmin valida valor negativo (422) e depois eleva o limite para 2 sem reiniciar o servidor
    _login_superadmin(client)
    assert client.put("/api/superadmin/settings", json={"signup_org_limit": -1}).status_code == 422

    r_up = client.put("/api/superadmin/settings", json={"signup_org_limit": 2})
    assert r_up.status_code == 200
    st = r_up.json()
    assert st["signup_org_limit"] == 2
    assert st["signup_org_limit_source"] == "panel"
    assert st["signup_org_limit_env"] == 1
    assert st["signup_org_count"] == 1
    assert st["signup_org_remaining"] == 1
    assert st["signup_limit_reached"] is False
    client.post("/api/logout")

    # Estado público volta para aberto e 2º cliente consegue cadastrar
    assert client.get("/api/public/signup-config").json()["public_signup_open"] is True
    assert _signup(client, 2).status_code == 200
    client.post("/api/logout")

    # 3º cliente bloqueado no novo teto 2/2
    assert _signup(client, 3).status_code == 403

    # Superadmin define 0 (sem limite) no painel -> prevalece sobre SIGNUP_ORG_LIMIT=1 da env var!
    _login_superadmin(client)
    r_unlim = client.put("/api/superadmin/settings", json={"signup_org_limit": 0})
    assert r_unlim.status_code == 200
    st_u = r_unlim.json()
    assert st_u["signup_org_limit"] == 0
    assert st_u["signup_org_limit_source"] == "panel"
    assert st_u["signup_org_limit_env"] == 1
    assert st_u["signup_org_count"] == 2
    assert st_u["signup_org_remaining"] is None
    assert st_u["signup_limit_reached"] is False
    client.post("/api/logout")

    pub_u = client.get("/api/public/signup-config").json()
    assert pub_u["public_signup_open"] is True
    assert pub_u["signup_limit_reached"] is False
    assert pub_u["signup_spots_limited"] is False

    # 3º cliente agora passa livremente
    assert _signup(client, 3).status_code == 200


def test_convite_beta_valido_faz_bypass_do_limite_publico(tmp_path, monkeypatch):
    database, _, client = _load_app(tmp_path, monkeypatch, signup_limit_env="1")

    # Superadmin cria 2 convites beta (1 válido com 2 usos, 1 expirado) e 1 campanha promocional comum
    _login_superadmin(client)
    r_beta_ok = client.post(
        "/api/superadmin/beta-coupons",
        json={
            "prefix": "PILOTO",
            "description": "Convite nominal soft-launch",
            "plan": "rede",
            "max_stations": 3,
            "max_uses": 2,
            "redeem_days": 15,
            "complimentary_days": 60,
            "active": True,
        },
    )
    assert r_beta_ok.status_code == 200, r_beta_ok.text
    beta_code = r_beta_ok.json()["code"]

    r_beta_exp = client.post(
        "/api/superadmin/beta-coupons",
        json={
            "prefix": "VELHO",
            "plan": "posto_unico",
            "max_uses": 1,
            "redeem_days": 5,
            "complimentary_days": 30,
            "active": True,
        },
    )
    assert r_beta_exp.status_code == 200
    expired_code = r_beta_exp.json()["code"]
    past_iso = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    with database.get_conn() as conn:
        conn.execute("UPDATE beta_coupons SET valid_until = ? WHERE code = ?", (past_iso, expired_code))

    r_camp = client.post(
        "/api/superadmin/campaigns",
        json={
            "code": "PROMO30",
            "description": "Campanha comum +16 dias",
            "extra_trial_days": 16,
            "active": True,
        },
    )
    assert r_camp.status_code == 200
    client.post("/api/logout")

    # Preenche a 1 vaga pública
    assert _signup(client, 1).status_code == 200
    client.post("/api/logout")

    # Sem convite -> 403
    assert _signup(client, 2).status_code == 403

    # Campanha promocional comum (não é convite beta) NÃO faz bypass -> 403
    r_promo = _signup(client, 2, promo_code="PROMO30")
    assert r_promo.status_code == 403
    assert "convite beta" in r_promo.json()["detail"].lower()

    # Código inexistente -> 403 orientando lista de espera / convite beta
    r_bad = _signup(client, 2, invite_code="BETA-NAO-EXISTE")
    assert r_bad.status_code == 403
    assert "vagas" in r_bad.json()["detail"].lower()

    # Convite beta expirado -> 400 informando expiração do convite
    r_exp = _signup(client, 2, invite_code=expired_code)
    assert r_exp.status_code == 400
    assert "expirado" in r_exp.json()["detail"].lower()

    # Convite beta válido via invite_code -> 200 mesmo com limite cheio!
    r_ok1 = _signup(client, 2, invite_code=beta_code)
    assert r_ok1.status_code == 200, r_ok1.text
    b1 = r_ok1.json()
    assert b1["complimentary_active"] is True
    assert b1["organization"]["plan"] == "rede"
    assert b1["organization"]["max_stations"] == 3
    client.post("/api/logout")

    # Segundo resgate do mesmo convite beta (max_uses=2) via promo_code -> 200 mesmo com count=2 > limit=1!
    r_ok2 = _signup(client, 3, promo_code=beta_code)
    assert r_ok2.status_code == 200, r_ok2.text
    assert r_ok2.json()["complimentary_active"] is True
    client.post("/api/logout")

    # Cadastro público sem convite continua bloqueado (3 / 1 organizações)
    assert _signup(client, 4).status_code == 403

    # Terceiro uso do convite (max_uses=2 esgotado) -> 400
    r_exh = _signup(client, 4, invite_code=beta_code)
    assert r_exh.status_code == 400
    assert "limite" in r_exh.json()["detail"].lower()

    # Superadmin vê 3 / 1 organizações, 0 vagas restantes e signup_limit_reached=True
    _login_superadmin(client)
    st = client.get("/api/superadmin/settings").json()
    assert st["signup_org_count"] == 3
    assert st["signup_org_limit"] == 1
    assert st["signup_org_remaining"] == 0
    assert st["signup_limit_reached"] is True


def test_public_signup_desabilitado_reflete_em_signup_config_e_sql_postgres_compat(tmp_path, monkeypatch):
    database, _, client = _load_app(tmp_path, monkeypatch, signup_limit_env="5")

    _login_superadmin(client)
    assert client.put("/api/superadmin/settings", json={"public_signup_enabled": False}).status_code == 200
    client.post("/api/logout")

    pub = client.get("/api/public/signup-config").json()
    assert pub["public_signup_enabled"] is False
    assert pub["public_signup_open"] is False
    assert pub["beta_invite_allowed"] is False

    # Garante compatibilidade da query de contagem com o tradutor PostgreSQL
    sql = """
        SELECT COUNT(*) AS c
        FROM organizations o
        WHERE NOT EXISTS (
            SELECT 1 FROM users u
            WHERE u.organization_id = o.id AND u.role = 'superadmin'
        )
    """
    pg_sql, expects_ret = database._translate_sql_for_postgres(sql)
    assert expects_ret is False
    assert "NOT EXISTS" in pg_sql and "u.role = 'superadmin'" in pg_sql


def test_frontend_signup_aviso_vagas_e_superadmin_controle_limite():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    # Confirma presença dos novos elementos no HTML da SPA
    html = INDEX_HTML_PATH.read_text(encoding="utf-8")
    assert 'id="signupLimitBanner"' in html
    assert 'id="signupPromoCode"' in html
    assert 'id="saSetSignupOrgLimit"' in html
    assert 'id="saSignupQuotaStatusBox"' in html
    assert 'id="saOrgsQuotaBadge"' in html

    harness = r"""
const fs = require("fs");
const vm = require("vm");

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

const els = {};
function makeEl(id) {
  return {
    id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false,
    className: "", classList: makeClassList(["signupLimitBanner", "signupCtaBox", "saOrgsQuotaBadge", "signupPromoFeedback"].includes(id) ? ["hidden"] : []),
    dataset: {},
    focus() {},
    setAttribute() {}, getAttribute() { return null; },
    querySelectorAll() { return []; }, addEventListener() {}, appendChild() {}, remove() {},
  };
}

let mockSignupCfg = {
  public_signup_enabled: true,
  public_signup_open: false,
  signup_limit_reached: true,
  signup_spots_limited: true,
  beta_invite_allowed: true,
  default_trial_days: 14,
  default_max_stations_trial: 1,
  active_terms_version: "2026.2",
  support_email: "lista@escalaposto.com.br",
  legal_terms: { terms_version: "2026.2", sections: [] },
};
let lastPutBody = null;

const sandbox = {
  console,
  document: {
    getElementById(id) { if (!els[id]) els[id] = makeEl(id); return els[id]; },
    querySelectorAll() { return []; },
    addEventListener() {},
    documentElement: { setAttribute() {}, removeAttribute() {}, classList: makeClassList() },
    hidden: false,
  },
  window: { innerWidth: 1440, innerHeight: 900, addEventListener() {} },
  location: { pathname: "/app", hash: "", search: "", reload() {} },
  history: { replaceState() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async (url, opts = {}) => {
    if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
    if (url === "/api/public/signup-config") return { ok: true, status: 200, json: async () => mockSignupCfg };
    if (url.startsWith("/api/public/promo/BETA-OK")) {
      return {
        ok: true, status: 200,
        json: async () => ({ valid: true, kind: "beta_coupon", code: "BETA-OK", plan: "posto_unico", max_stations: 1, complimentary_days: 60 }),
      };
    }
    if (url === "/api/superadmin/settings" && opts.method === "PUT") {
      lastPutBody = JSON.parse(opts.body);
      return {
        ok: true, status: 200,
        json: async () => ({
          ...lastPutBody,
          signup_org_count: 3,
          signup_org_remaining: lastPutBody.signup_org_limit > 0 ? Math.max(0, lastPutBody.signup_org_limit - 3) : null,
          signup_limit_reached: lastPutBody.signup_org_limit > 0 && 3 >= lastPutBody.signup_org_limit,
          signup_org_limit_source: "panel",
          signup_org_limit_env: 0,
          db_backend: "sqlite",
          email_provider: { provider: "log_fallback", configured: false, mail_from: "a@b.com" },
          asaas: { env: "sandbox", configured: false, webhook_configured: false, emit_nfse: false },
        }),
      };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  },
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval() {},
  Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};
sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx, { filename: "static/app.js" });
ctx.showToast = () => {};

(async () => {
  await vm.runInContext("carregarConfigSignupPublico()", ctx);
  const fullState = {
    bannerHidden: els.signupLimitBanner.classList.contains("hidden"),
    bannerHtml: els.signupLimitBanner.innerHTML,
    ctaHidden: els.signupCtaBox.classList.contains("hidden"),
    ctaBadge: els.signupCtaTrialBadge.textContent,
    promoLabel: els.signupPromoCodeLabel.textContent,
    btnTextBeforeBeta: els.btnSignupSubmit.textContent,
  };

  sandbox.document.getElementById("signupPromoCode").value = "BETA-OK";
  await vm.runInContext("validarCupomSignup()", ctx);
  const afterBeta = {
    promoFeedback: els.signupPromoFeedback.textContent,
    btnTextAfterBeta: els.btnSignupSubmit.textContent,
  };

  mockSignupCfg = { ...mockSignupCfg, public_signup_open: true, signup_limit_reached: false, signup_spots_limited: false };
  await vm.runInContext("carregarConfigSignupPublico()", ctx);
  const openState = {
    bannerHidden: els.signupLimitBanner.classList.contains("hidden"),
    promoLabel: els.signupPromoCodeLabel.textContent,
  };

  const saChecks = await vm.runInContext(`(async () => {
    superadminOrgs = [{ id: 1, name: "Plataforma", plan: "corporativo", status: "active", max_stations: 999, station_count: 1, user_count: 1, legal_accepted_count: 0, admins: [], is_platform_org: true }];
    superadminSettings = {
      default_trial_days: 14, default_max_stations_trial: 1, active_terms_version: "2026.2",
      support_email: "lista@escalaposto.com.br", public_signup_enabled: true,
      signup_org_limit: 5, signup_org_count: 3, signup_org_remaining: 2,
      signup_limit_reached: false, signup_org_limit_source: "env", signup_org_limit_env: 5,
      db_backend: "sqlite", email_provider: { provider: "log_fallback", configured: false, mail_from: "a@b.com" },
      asaas: { env: "sandbox", configured: false, webhook_configured: false, emit_nfse: false }
    };
    renderSuperadminSettings();
    renderSuperadminOrgs();
    const limitedQuotaHtml = document.getElementById("saSignupQuotaStatusBox").innerHTML;
    const limitedOrgsBadgeHtml = document.getElementById("saOrgsQuotaBadge").innerHTML;
    const limitInputVal = document.getElementById("saSetSignupOrgLimit").value;

    document.getElementById("saSetSignupOrgLimit").value = "0";
    await salvarParametrosGlobais();
    const unlimitedQuotaHtml = document.getElementById("saSignupQuotaStatusBox").innerHTML;
    const unlimitedOrgsBadgeHtml = document.getElementById("saOrgsQuotaBadge").innerHTML;
    return { limitedQuotaHtml, limitedOrgsBadgeHtml, limitInputVal, unlimitedQuotaHtml, unlimitedOrgsBadgeHtml };
  })()`, ctx);

  process.stdout.write(JSON.stringify({ fullState, afterBeta, openState, saChecks, lastPutBody }));
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"APP_JS_PATH": str(APP_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    res = json.loads(proc.stdout)

    # 1) Tela de cadastro quando limite público está cheio
    fs_out = res["fullState"]
    assert fs_out["bannerHidden"] is False
    assert "vagas do lote atual preenchidas" in _strip_html_tags(fs_out["bannerHtml"]).lower()
    assert "lista@escalaposto.com.br" in fs_out["bannerHtml"]
    assert 'href="mailto:lista@escalaposto.com.br"' in fs_out["bannerHtml"]
    assert "convite beta" in _strip_html_tags(fs_out["bannerHtml"]).lower()
    assert fs_out["ctaHidden"] is False
    assert "convite beta" in fs_out["promoLabel"].lower()

    # 2) Convite beta continua validável e atualiza botão
    assert "Convite Beta BETA-OK válido" in res["afterBeta"]["promoFeedback"]
    assert "Cortesia Beta" in res["afterBeta"]["btnTextAfterBeta"]

    # 3) Quando lote volta a ficar aberto, banner some
    assert res["openState"]["bannerHidden"] is True

    # 4) Painel Superadmin exibe X / Y organizações e depois X organizações (sem limite), sem expor Asaas
    sa = res["saChecks"]
    assert sa["limitInputVal"] == "5"
    assert "3 / 5 organizações" in _strip_html_tags(sa["limitedQuotaHtml"])
    assert "3 / 5 organizações" in _strip_html_tags(sa["limitedOrgsBadgeHtml"])
    assert res["lastPutBody"]["signup_org_limit"] == 0
    assert "3 organizações (sem limite)" in _strip_html_tags(sa["unlimitedQuotaHtml"])
    assert "3 organizações (sem limite)" in _strip_html_tags(sa["unlimitedOrgsBadgeHtml"])
    for snippet in (
        fs_out["bannerHtml"],
        sa["limitedQuotaHtml"],
        sa["limitedOrgsBadgeHtml"],
        sa["unlimitedQuotaHtml"],
        sa["unlimitedOrgsBadgeHtml"],
    ):
        assert "asaas" not in _strip_html_tags(snippet).lower()
