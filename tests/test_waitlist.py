"""Testes automatizados da fila de espera real (waitlist_leads) quando signup_org_limit é atingido."""

import importlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import mailer

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = REPO_ROOT / "static" / "app.js"
LANDING_JS_PATH = REPO_ROOT / "static" / "landing.js"
INDEX_HTML_PATH = REPO_ROOT / "static" / "index.html"


def _load_app(tmp_path, monkeypatch, *, signup_limit_env=None):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminWaitlist123!")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    if signup_limit_env is None:
        monkeypatch.delenv("SIGNUP_ORG_LIMIT", raising=False)
    else:
        monkeypatch.setenv("SIGNUP_ORG_LIMIT", str(signup_limit_env))

    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    mailer.clear_dev_outbox()
    return database, main, TestClient(main.app)


def _login_superadmin(client: TestClient):
    r = client.post("/api/login", json={"username": "admin", "password": "AdminWaitlist123!"})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "superadmin"
    return r


def _signup(client: TestClient, idx: int, *, invite_code: str = ""):
    return client.post(
        "/api/signup",
        json={
            "organization_name": f"Rede Fila {idx}",
            "station_name": f"Posto Fila {idx}",
            "station_code": f"PF{idx:02d}",
            "username": f"gestor_wl_{idx}",
            "email": f"gestor.wl{idx}@posto.com.br",
            "password": "SenhaSegura123",
            "invite_code": invite_code,
            "accepted_terms": True,
        },
    )


def _strip_html(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", html or "")


def test_db_waitlist_schema_idempotencia_e_compat_postgres(tmp_path, monkeypatch):
    database, _, _ = _load_app(tmp_path, monkeypatch)

    # init_db() é idempotente
    database.init_db()
    database.init_db()

    with database.get_conn() as conn:
        cols = database.get_table_columns(conn, "waitlist_leads")
        expected = {
            "id",
            "name",
            "station_name",
            "email",
            "whatsapp",
            "notes",
            "status",
            "source",
            "created_at",
            "updated_at",
        }
        assert expected.issubset(cols)

        # CHECK constraint bloqueia status inválido
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO waitlist_leads (name, station_name, email, whatsapp, notes, status, source, created_at, updated_at)
                VALUES ('Teste', 'Posto X', 'x@posto.com', '', '', 'invalido', 'signup_limit', '2026-12-17T00:00:00+00:00', '2026-12-17T00:00:00+00:00')
                """
            )

    # Compatibilidade do tradutor SQLite -> PostgreSQL
    assert "waitlist_leads" in database._PG_ID_TABLES
    pg_ddl, ddl_ret = database._translate_sql_for_postgres(
        """
        CREATE TABLE IF NOT EXISTS waitlist_leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'contacted', 'invited', 'archived'))
        )
        """
    )
    assert ddl_ret is False
    assert "SERIAL PRIMARY KEY" in pg_ddl
    assert "AUTOINCREMENT" not in pg_ddl.upper()

    pg_ins, ins_ret = database._translate_sql_for_postgres(
        """
        INSERT INTO waitlist_leads (name, station_name, email, whatsapp, notes, status, source, created_at, updated_at)
        VALUES (?, ?, ?, ?, '', 'pending', ?, ?, ?)
        """
    )
    assert ins_ret is True
    assert "RETURNING id" in pg_ins
    assert pg_ins.count("%s") == 7

    pg_sel, sel_ret = database._translate_sql_for_postgres(
        "SELECT * FROM waitlist_leads WHERE LOWER(email) = ? AND status = 'pending' ORDER BY id DESC LIMIT 1"
    )
    assert sel_ret is False
    assert "%s" in pg_sel and "LOWER(email)" in pg_sel


def test_public_waitlist_validacao_idempotencia_e_rate_limit(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch, signup_limit_env="1")

    # Validações básicas
    assert client.post(
        "/api/public/waitlist",
        json={"name": "A", "station_name": "Posto Central", "email": "joao@posto.com.br"},
    ).status_code == 422

    assert client.post(
        "/api/public/waitlist",
        json={"name": "   ", "station_name": "Posto Central", "email": "joao@posto.com.br"},
    ).status_code == 400

    assert client.post(
        "/api/public/waitlist",
        json={"name": "João Silva", "station_name": "Posto Central", "email": "email-invalido"},
    ).status_code == 400

    assert client.post(
        "/api/public/waitlist",
        json={"name": "João Silva", "station_name": "Posto Central", "email": "joao@posto.com.br", "whatsapp": "abc"},
    ).status_code == 400

    # Cadastro válido sem WhatsApp (opcional)
    r0 = client.post(
        "/api/public/waitlist",
        json={"name": "Maria Souza", "station_name": "Auto Posto Norte", "email": "Maria@Norte.com.br"},
    )
    assert r0.status_code == 200, r0.text
    b0 = r0.json()
    assert b0["ok"] is True
    assert b0["updated"] is False
    assert b0["lead"]["email"] == "maria@norte.com.br"
    assert b0["lead"]["whatsapp"] == ""
    assert b0["lead"]["status"] == "pending"
    assert "fila de espera" in b0["message"].lower()

    # Reenvio com mesmo e-mail em caixa diferente (case-insensitive) enquanto status='pending': atualiza em vez de duplicar
    first_id = b0["lead"]["id"]
    first_created = b0["lead"]["created_at"]
    r1 = client.post(
        "/api/public/waitlist",
        json={
            "name": "Maria Souza Lima",
            "station_name": "Rede Auto Posto Norte",
            "email": "MARIA@NORTE.COM.BR",
            "whatsapp": "(11) 99888-7766",
        },
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["ok"] is True
    assert b1["updated"] is True
    assert b1["lead"]["id"] == first_id
    assert b1["lead"]["name"] == "Maria Souza Lima"
    assert b1["lead"]["station_name"] == "Rede Auto Posto Norte"
    assert b1["lead"]["whatsapp"] == "(11) 99888-7766"
    assert b1["lead"]["created_at"] == first_created
    assert b1["lead"]["updated_at"] >= first_created

    with database.get_conn() as conn:
        cnt = conn.execute("SELECT COUNT(*) AS c FROM waitlist_leads").fetchone()["c"]
        assert cnt == 1

    # Se o lead anterior foi arquivado, novo envio com o mesmo e-mail cria um novo registro pendente
    with database.get_conn() as conn:
        conn.execute("UPDATE waitlist_leads SET status = 'archived' WHERE id = ?", (first_id,))

    r2 = client.post(
        "/api/public/waitlist",
        json={
            "name": "Maria Retorno",
            "station_name": "Auto Posto Norte 2",
            "email": "maria@norte.com.br",
            "whatsapp": "11977776666",
        },
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["updated"] is False
    assert r2.json()["lead"]["id"] != first_id

    # Rate limit no endpoint público (após MAX_WAITLIST_PER_IP tentativas -> 429)
    main._public_rate_hits.clear()
    for i in range(main.MAX_WAITLIST_PER_IP):
        resp = client.post(
            "/api/public/waitlist",
            json={
                "name": f"Lead {i}",
                "station_name": f"Posto {i}",
                "email": f"lead{i}@exemplo.com.br",
            },
        )
        assert resp.status_code == 200, resp.text
    r_rl = client.post(
        "/api/public/waitlist",
        json={"name": "Excesso", "station_name": "Posto X", "email": "excesso@exemplo.com.br"},
    )
    assert r_rl.status_code == 429


def test_public_waitlist_emails_best_effort_e_resiliencia_a_falha_mailer(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch, signup_limit_env="1")

    # Personaliza support_email via Superadmin
    _login_superadmin(client)
    assert client.put("/api/superadmin/settings", json={"support_email": "fila@escalaposto.com.br"}).status_code == 200
    client.post("/api/logout")

    # 1) Mailer em modo fallback registra aviso para support_email + confirmação para o interessado
    mailer.clear_dev_outbox()
    r = client.post(
        "/api/public/waitlist",
        json={
            "name": "Carlos <Admin>",
            "station_name": "Posto Avenida",
            "email": "carlos@avenida.com.br",
            "whatsapp": "(21) 99999-1234",
        },
    )
    assert r.status_code == 200, r.text
    outbox = mailer.get_dev_outbox()
    assert len(outbox) == 2

    admin_mail = next(m for m in outbox if "fila@escalaposto.com.br" in m["to"])
    lead_mail = next(m for m in outbox if "carlos@avenida.com.br" in m["to"])

    assert "Posto Avenida" in admin_mail["subject"]
    assert "Carlos &lt;Admin&gt;" in admin_mail["html"]
    assert "carlos@avenida.com.br" in admin_mail["text"]
    assert "(21) 99999-1234" in admin_mail["text"]

    assert "fila de espera" in lead_mail["subject"].lower()
    assert "Posto Avenida" in lead_mail["text"]
    assert "fila@escalaposto.com.br" in lead_mail["text"]

    # 2) Se o mailer lançar exceção, a requisição NUNCA falha e o lead permanece salvo
    def _boom(*args, **kwargs):
        raise RuntimeError("Provedor de e-mail indisponível")

    monkeypatch.setattr(main, "send_waitlist_admin_notification_email", _boom)
    monkeypatch.setattr(main, "send_waitlist_confirmation_email", _boom)

    r_fail_mail = client.post(
        "/api/public/waitlist",
        json={
            "name": "Fernanda Costa",
            "station_name": "Posto Serra",
            "email": "fernanda@serra.com.br",
            "whatsapp": "(31) 98888-4444",
        },
    )
    assert r_fail_mail.status_code == 200, r_fail_mail.text
    body = r_fail_mail.json()
    assert body["ok"] is True
    assert body["lead"]["email"] == "fernanda@serra.com.br"
    assert body["email_dispatch"]["admin"]["sent"] is False
    assert body["email_dispatch"]["lead"]["sent"] is False

    with database.get_conn() as conn:
        row = conn.execute("SELECT * FROM waitlist_leads WHERE email = 'fernanda@serra.com.br'").fetchone()
        assert row is not None
        assert row["station_name"] == "Posto Serra"


def test_superadmin_waitlist_crud_e_autorizacao_403_vs_superadmin(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch, signup_limit_env="5")

    # Sem login -> 401
    assert client.get("/api/superadmin/waitlist").status_code == 401
    assert client.put("/api/superadmin/waitlist/1", json={"status": "contacted"}).status_code == 401
    assert client.delete("/api/superadmin/waitlist/1").status_code == 401

    # Cria 2 leads na fila pública
    l1 = client.post(
        "/api/public/waitlist",
        json={"name": "Primeiro Lead", "station_name": "Posto 1", "email": "primeiro@posto.com.br", "whatsapp": "(11) 91111-1111"},
    ).json()["lead"]
    l2 = client.post(
        "/api/public/waitlist",
        json={"name": "Segundo Lead", "station_name": "Posto 2", "email": "segundo@posto.com.br"},
    ).json()["lead"]

    # Admin comum (organização cliente) -> 403 em todos os endpoints superadmin/waitlist
    assert _signup(client, 1).status_code == 200
    assert client.get("/api/superadmin/waitlist").status_code == 403
    assert client.put(f"/api/superadmin/waitlist/{l1['id']}", json={"status": "contacted"}).status_code == 403
    assert client.delete(f"/api/superadmin/waitlist/{l1['id']}").status_code == 403
    client.post("/api/logout")

    # Superadmin autenticado -> GET lista mais recentes primeiro + contagens
    _login_superadmin(client)
    r_list = client.get("/api/superadmin/waitlist")
    assert r_list.status_code == 200, r_list.text
    data = r_list.json()
    assert data["total_count"] == 2
    assert data["pending_count"] == 2
    assert [x["id"] for x in data["leads"]] == [l2["id"], l1["id"]]

    # Filtro por status inválido -> 400
    assert client.get("/api/superadmin/waitlist?status=foo").status_code == 400

    # PUT atualiza status e notes
    assert client.put(f"/api/superadmin/waitlist/{l1['id']}", json={"status": "desconhecido"}).status_code == 422
    assert client.put("/api/superadmin/waitlist/99999", json={"status": "contacted"}).status_code == 404

    r_upd = client.put(
        f"/api/superadmin/waitlist/{l1['id']}",
        json={"status": "invited", "notes": "Convite BETA-ABC enviado por WhatsApp."},
    )
    assert r_upd.status_code == 200, r_upd.text
    upd = r_upd.json()
    assert upd["status"] == "invited"
    assert upd["notes"] == "Convite BETA-ABC enviado por WhatsApp."

    # Contagens refletem atualização e filtro ?status=pending funciona
    r_pend = client.get("/api/superadmin/waitlist?status=pending")
    assert r_pend.status_code == 200
    pd = r_pend.json()
    assert pd["total_count"] == 2
    assert pd["pending_count"] == 1
    assert pd["counts_by_status"]["invited"] == 1
    assert len(pd["leads"]) == 1
    assert pd["leads"][0]["id"] == l2["id"]

    # DELETE remove lead e retorna 404 para inexistente
    assert client.delete(f"/api/superadmin/waitlist/{l2['id']}").status_code == 200
    assert client.delete(f"/api/superadmin/waitlist/{l2['id']}").status_code == 404

    r_after = client.get("/api/superadmin/waitlist").json()
    assert r_after["total_count"] == 1
    assert r_after["pending_count"] == 0


def test_preserva_signup_403_sem_beta_e_200_com_cupom_beta(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch, signup_limit_env="1")

    # Superadmin gera um cupom beta válido
    _login_superadmin(client)
    beta_code = client.post(
        "/api/superadmin/beta-coupons",
        json={
            "prefix": "WAIT",
            "plan": "posto_unico",
            "max_stations": 1,
            "max_uses": 1,
            "redeem_days": 15,
            "complimentary_days": 45,
            "active": True,
        },
    ).json()["code"]
    client.post("/api/logout")

    # 1ª organização preenche o limite de 1
    assert _signup(client, 1).status_code == 200
    client.post("/api/logout")

    # 2ª sem cupom beta -> continua bloqueada com 403
    assert _signup(client, 2).status_code == 403

    # Interessado entra na fila de espera -> 200
    assert client.post(
        "/api/public/waitlist",
        json={"name": "Interessado", "station_name": "Posto 2", "email": "interessado@posto.com.br"},
    ).status_code == 200

    # Com cupom beta válido -> 200 mesmo com limite cheio
    r_beta = _signup(client, 3, invite_code=beta_code)
    assert r_beta.status_code == 200, r_beta.text
    assert r_beta.json()["complimentary_active"] is True


def test_frontend_waitlist_fluxo_signup_superadmin_e_landing():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    # Confirma presença dos elementos no HTML da SPA
    html = INDEX_HTML_PATH.read_text(encoding="utf-8")
    for el_id in (
        "signupWaitlistSection",
        "waitlistForm",
        "waitlistName",
        "waitlistStationName",
        "waitlistEmail",
        "waitlistWhatsapp",
        "btnWaitlistSubmit",
        "waitlistSuccessCard",
        "btnShowBetaSignupForm",
        "signupAccountForm",
        "btnBackToWaitlist",
        "saTab-waitlist",
        "saPanel-waitlist",
        "saWaitlistPendingBadge",
        "saWaitlistList",
    ):
        assert f'id="{el_id}"' in html, f"Elemento #{el_id} ausente em static/index.html"

    # 1) Testa static/app.js em Node VM (waitlist no signup, alternância beta, envio e painel Superadmin)
    app_harness = r"""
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
    className: "",
    classList: makeClassList(
      ["signupLimitBanner", "signupWaitlistSection", "waitlistSuccessCard", "signupBackToWaitlistBar", "saWaitlistPendingBadge", "saPanel-waitlist"].includes(id)
        ? ["hidden"]
        : []
    ),
    dataset: {},
    focus() {},
    setAttribute() {}, getAttribute() { return null; },
    querySelectorAll() { return []; }, addEventListener() {}, appendChild() {}, remove() {},
  };
}

let postedWaitlist = null;
let putLeadCall = null;
let deleteLeadCall = null;
let mockLeads = [
  {
    id: 10,
    name: "Ana Posto",
    station_name: "Posto Central",
    email: "ana@central.com.br",
    whatsapp: "(11) 99999-8888",
    notes: "",
    status: "pending",
    source: "signup_limit",
    created_at: "2026-12-17T10:00:00+00:00",
    updated_at: "2026-12-17T10:00:00+00:00",
  },
];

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
  location: { pathname: "/app", hash: "#signup", search: "", reload() {} },
  history: { replaceState() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async (url, opts = {}) => {
    if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
    if (url === "/api/public/signup-config") {
      return {
        ok: true, status: 200,
        json: async () => ({
          public_signup_enabled: true,
          public_signup_open: false,
          signup_limit_reached: true,
          signup_spots_limited: true,
          beta_invite_allowed: true,
          default_trial_days: 14,
          default_max_stations_trial: 1,
          active_terms_version: "2026.2",
          support_email: "vagas@escalaposto.com.br",
          legal_terms: { terms_version: "2026.2", sections: [] },
        }),
      };
    }
    if (url === "/api/public/waitlist" && opts.method === "POST") {
      postedWaitlist = JSON.parse(opts.body);
      return {
        ok: true, status: 200,
        json: async () => ({
          ok: true,
          updated: false,
          lead: { id: 1, ...postedWaitlist, status: "pending" },
          message: "Você está na nossa fila de espera! Recebemos seus dados e entraremos em contato assim que uma nova vaga abrir.",
          support_email: "vagas@escalaposto.com.br",
        }),
      };
    }
    if (url === "/api/superadmin/waitlist") {
      return {
        ok: true, status: 200,
        json: async () => ({
          leads: mockLeads,
          pending_count: mockLeads.filter((l) => l.status === "pending").length,
          total_count: mockLeads.length,
          counts_by_status: { pending: mockLeads.filter((l) => l.status === "pending").length, contacted: 0, invited: 0, archived: 0 },
        }),
      };
    }
    if (url.startsWith("/api/superadmin/waitlist/") && opts.method === "PUT") {
      putLeadCall = { url, body: JSON.parse(opts.body) };
      mockLeads = mockLeads.map((l) => ({ ...l, status: putLeadCall.body.status || l.status }));
      return { ok: true, status: 200, json: async () => mockLeads[0] };
    }
    if (url.startsWith("/api/superadmin/waitlist/") && opts.method === "DELETE") {
      deleteLeadCall = url;
      mockLeads = [];
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    if (url.startsWith("/api/superadmin/")) {
      return { ok: true, status: 200, json: async () => (url.endsWith("settings") ? { signup_org_limit: 5, signup_org_count: 5, signup_limit_reached: true, default_trial_days: 14, default_max_stations_trial: 1, active_terms_version: "2026.2", support_email: "vagas@escalaposto.com.br", public_signup_enabled: true } : []) };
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
  await new Promise((r) => setTimeout(r, 25));

  // Estado inicial com limite atingido: mostra fila de espera e oculta formulário completo de cadastro
  const initial = {
    waitlistVisible: !els.signupWaitlistSection.classList.contains("hidden"),
    accountFormHidden: els.signupAccountForm.classList.contains("hidden"),
    title: els.signupPanelTitle.textContent,
  };

  // Alterna para convite beta e volta para fila de espera
  vm.runInContext("alternarModoCadastroBeta(true)", ctx);
  const betaMode = {
    waitlistHidden: els.signupWaitlistSection.classList.contains("hidden"),
    accountFormVisible: !els.signupAccountForm.classList.contains("hidden"),
    backBarVisible: !els.signupBackToWaitlistBar.classList.contains("hidden"),
  };

  vm.runInContext("alternarModoCadastroBeta(false)", ctx);

  // Envia formulário da fila de espera
  sandbox.document.getElementById("waitlistName").value = "Roberto Lima";
  sandbox.document.getElementById("waitlistStationName").value = "Posto Avenida";
  sandbox.document.getElementById("waitlistEmail").value = "roberto@avenida.com.br";
  sandbox.document.getElementById("waitlistWhatsapp").value = "(11) 98765-4321";
  await vm.runInContext("enviarFilaEspera()", ctx);

  const afterSubmit = {
    postedWaitlist,
    formHidden: els.waitlistForm.classList.contains("hidden"),
    successVisible: !els.waitlistSuccessCard.classList.contains("hidden"),
    successHtml: els.waitlistSuccessCard.innerHTML,
  };

  // Painel Superadmin: renderização, wa.me, troca de status e exclusão
  const saResult = await vm.runInContext(`(async () => {
    currentUser = { username: "admin", role: "superadmin" };
    await carregarSuperadminDados();
    switchSuperadminTab("waitlist");
    const badgeBefore = document.getElementById("saWaitlistPendingBadge").textContent;
    const badgeHiddenBefore = document.getElementById("saWaitlistPendingBadge").classList.contains("hidden");
    const listHtml = document.getElementById("saWaitlistList").innerHTML;
    await atualizarStatusWaitlist(10, "contacted");
    const badgeHiddenAfterStatus = document.getElementById("saWaitlistPendingBadge").classList.contains("hidden");
    await excluirLeadWaitlist(10);
    const listHtmlAfterDelete = document.getElementById("saWaitlistList").innerHTML;
    return { badgeBefore, badgeHiddenBefore, listHtml, badgeHiddenAfterStatus, listHtmlAfterDelete };
  })()`, ctx);

  process.stdout.write(JSON.stringify({ initial, betaMode, afterSubmit, saResult, putLeadCall, deleteLeadCall }));
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", app_harness],
        env={**os.environ, "APP_JS_PATH": str(APP_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"app.js harness failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    res = json.loads(proc.stdout)

    assert res["initial"]["waitlistVisible"] is True
    assert res["initial"]["accountFormHidden"] is True
    assert "fila de espera" in res["initial"]["title"].lower()

    assert res["betaMode"]["waitlistHidden"] is True
    assert res["betaMode"]["accountFormVisible"] is True
    assert res["betaMode"]["backBarVisible"] is True

    assert res["afterSubmit"]["postedWaitlist"]["email"] == "roberto@avenida.com.br"
    assert res["afterSubmit"]["formHidden"] is True
    assert res["afterSubmit"]["successVisible"] is True
    assert "vagas@escalaposto.com.br" in res["afterSubmit"]["successHtml"]
    assert "fila de espera" in _strip_html(res["afterSubmit"]["successHtml"]).lower()

    sa = res["saResult"]
    assert sa["badgeBefore"] == "1"
    assert sa["badgeHiddenBefore"] is False
    assert "Ana Posto" in sa["listHtml"]
    assert "Posto Central" in sa["listHtml"]
    assert "https://wa.me/5511999998888" in sa["listHtml"]
    assert res["putLeadCall"] == {"url": "/api/superadmin/waitlist/10", "body": {"status": "contacted"}}
    assert sa["badgeHiddenAfterStatus"] is True
    assert res["deleteLeadCall"] == "/api/superadmin/waitlist/10"
    assert "Nenhum lead encontrado" in sa["listHtmlAfterDelete"]

    # 2) Testa static/landing.js em Node VM (coerência dos CTAs quando signup_limit_reached === true vs false)
    landing_harness = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.env.LANDING_JS_PATH, "utf8");

async function runLanding(limitReached) {
  const span = { textContent: "Testar grátis por 14 dias (sem cartão)" };
  const heroLink = {
    href: "/app#signup",
    textContent: "Testar grátis por 14 dias (sem cartão)",
    querySelector(sel) { return sel === "span" ? span : null; },
  };
  const navLink = {
    href: "/app#signup",
    textContent: "Testar grátis 14 dias",
    querySelector() { return null; },
  };
  const footerEmail = { href: "", textContent: "" };
  const ctx = vm.createContext({
    window: { location: { hash: "", search: "", replace() {} } },
    document: {
      getElementById(id) { return id === "footerSupportEmail" ? footerEmail : null; },
      querySelectorAll(sel) { return sel === 'a[href="/app#signup"]' ? [heroLink, navLink] : []; },
    },
    fetch: async () => ({
      ok: true,
      json: async () => ({
        public_signup_enabled: true,
        signup_limit_reached: limitReached,
        support_email: "fila@escalaposto.com.br",
      }),
    }),
    encodeURIComponent,
  });
  vm.runInContext(code, ctx, { filename: "static/landing.js" });
  await new Promise((r) => setTimeout(r, 15));
  return { heroText: span.textContent, navText: navLink.textContent, footerEmail: footerEmail.textContent };
}

(async () => {
  const whenFull = await runLanding(true);
  const whenOpen = await runLanding(false);
  process.stdout.write(JSON.stringify({ whenFull, whenOpen }));
})();
"""
    proc_l = subprocess.run(
        [node_bin, "-e", landing_harness],
        env={**os.environ, "LANDING_JS_PATH": str(LANDING_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_l.returncode == 0, f"landing.js harness failed:\nSTDOUT: {proc_l.stdout}\nSTDERR: {proc_l.stderr}"
    lres = json.loads(proc_l.stdout)

    assert lres["whenFull"]["heroText"] == "Entrar na fila de espera"
    assert lres["whenFull"]["navText"] == "Entrar na fila de espera"
    assert lres["whenFull"]["footerEmail"] == "fila@escalaposto.com.br"
    assert lres["whenOpen"]["heroText"] == "Testar grátis por 14 dias (sem cartão)"
    assert lres["whenOpen"]["navText"] == "Testar grátis 14 dias"

    # 3) Deep link ?convite=BETA-OK abre direto o formulário beta mesmo com signup_limit_reached === true
    deeplink_harness = r"""
const fs = require("fs");
const vm = require("vm");
function makeClassList(initial = []) {
  const set = new Set(initial.filter(Boolean));
  return {
    add(...cls) { cls.forEach((c) => c && set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) { if (set.has(c)) { set.delete(c); return false; } set.add(c); return true; }
      if (force) set.add(c); else set.delete(c);
      return !!force;
    },
    contains(c) { return set.has(c); },
  };
}
const els = {};
const doc = {
  getElementById(id) {
    if (!els[id]) {
      els[id] = { id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false, className: "", classList: makeClassList(), dataset: {}, focus() {}, setAttribute() {}, getAttribute() { return null; }, querySelectorAll() { return []; }, addEventListener() {} };
    }
    return els[id];
  },
  querySelectorAll() { return []; },
  addEventListener() {},
  documentElement: { setAttribute() {}, removeAttribute() {}, classList: makeClassList() },
  hidden: false,
};
const sandbox = {
  console, document: doc,
  window: { innerWidth: 1440, innerHeight: 900, addEventListener() {} },
  location: { pathname: "/app", hash: "", search: "?convite=BETA-VIP1", reload() {} },
  history: { replaceState() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async (url) => {
    if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
    if (url === "/api/public/signup-config") {
      return { ok: true, status: 200, json: async () => ({ public_signup_enabled: true, signup_limit_reached: true, default_trial_days: 14, default_max_stations_trial: 1, active_terms_version: "2026.2", support_email: "vagas@escalaposto.com.br", legal_terms: { terms_version: "2026.2", sections: [] } }) };
    }
    if (url.startsWith("/api/public/promo/BETA-VIP1")) {
      return { ok: true, status: 200, json: async () => ({ valid: true, kind: "beta_coupon", code: "BETA-VIP1", plan: "posto_unico", max_stations: 1, complimentary_days: 60 }) };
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
setTimeout(() => {
  process.stdout.write(JSON.stringify({
    signupVisible: !els.authSignupPanel.classList.contains("hidden"),
    waitlistHidden: els.signupWaitlistSection.classList.contains("hidden"),
    accountFormVisible: !els.signupAccountForm.classList.contains("hidden"),
    promoVal: els.signupPromoCode.value,
    promoFeedback: els.signupPromoFeedback.textContent,
  }));
}, 30);
"""
    proc_dl = subprocess.run(
        [node_bin, "-e", deeplink_harness],
        env={**os.environ, "APP_JS_PATH": str(APP_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_dl.returncode == 0, f"deeplink harness failed:\nSTDOUT: {proc_dl.stdout}\nSTDERR: {proc_dl.stderr}"
    dl = json.loads(proc_dl.stdout)
    assert dl["signupVisible"] is True
    assert dl["waitlistHidden"] is True
    assert dl["accountFormVisible"] is True
    assert dl["promoVal"] == "BETA-VIP1"
    assert "Convite Beta BETA-VIP1 válido" in dl["promoFeedback"]
