"""Hardening pré-Ads: troca de senha obrigatória, seed/segredo de produção, lockout por conta,
IP real atrás de Cloudflare/Railway, XSS em handlers inline, CSP e rate limit do solver."""

import importlib
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC = REPO_ROOT / "static"
STRONG_SECRET = "a" * 64


def _reload_modules(tmp_path, monkeypatch, admin_password="AdminHardening123!"):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    if admin_password is None:
        monkeypatch.delenv("ADMIN_INITIAL_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", admin_password)
    for mod in ("main", "database"):
        sys.modules.pop(mod, None)
    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    return database, main


def _login(client, username="admin", password="AdminHardening123!", **kwargs):
    return client.post("/api/login", json={"username": username, "password": password}, **kwargs)


# ---------------------------------------------------------------- C1


def test_troca_de_senha_obrigatoria_bloqueia_rotas_ate_trocar_inclusive_superadmin(tmp_path, monkeypatch):
    _, main = _reload_modules(tmp_path, monkeypatch, admin_password=None)
    client = TestClient(main.app)

    r_login = _login(client, password="admin123")
    assert r_login.status_code == 200
    assert r_login.json()["must_change_password"] is True
    assert r_login.json()["role"] == "superadmin"

    blocked = client.get("/api/stations")
    assert blocked.status_code == 403
    assert "Troca de senha obrigatória" in blocked.json()["detail"]
    assert blocked.headers.get("x-password-change-required") == "1"
    assert client.get("/api/superadmin/organizations").status_code == 403
    assert client.post("/api/stations", json={"name": "Posto Novo", "code": "PN"}).status_code == 403

    assert client.get("/api/me").status_code == 200

    short = client.post(
        "/api/change-password", json={"current_password": "admin123", "new_password": "Curta12"}
    )
    assert short.status_code == 422

    ok = client.post(
        "/api/change-password", json={"current_password": "admin123", "new_password": "SenhaNova2026"}
    )
    assert ok.status_code == 200
    assert client.get("/api/me").json()["must_change_password"] is False
    assert client.get("/api/stations").status_code == 200

    assert client.post("/api/logout").status_code == 200


def test_seed_de_producao_recusa_senha_padrao_ou_fraca_sem_superadmin(tmp_path, monkeypatch):
    database, _ = _reload_modules(tmp_path, monkeypatch)
    monkeypatch.setenv("APP_SECRET", STRONG_SECRET)
    fresh_dir = tmp_path / "prod"
    fresh_dir.mkdir()
    monkeypatch.setattr(database, "DB_PATH", str(fresh_dir / "escala.db"))
    monkeypatch.setattr(database, "is_production_database", lambda: True)

    for weak in (None, "", "admin123", "ADMIN123", "curta", "troque-por-uma-senha-forte"):
        if weak is None:
            monkeypatch.delenv("ADMIN_INITIAL_PASSWORD", raising=False)
        else:
            monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", weak)
        with pytest.raises(database.InsecureProductionConfigError):
            database.init_db()

    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "SuperadminProd#2026")
    database.init_db()
    with database.get_conn() as conn:
        row = conn.execute(
            "SELECT role, must_change_password FROM users WHERE username = 'admin'"
        ).fetchone()
    assert row["role"] == "superadmin"
    assert row["must_change_password"] == 0

    # Deploy normal: superadmin já existe, a env pode sumir sem derrubar o boot
    monkeypatch.delenv("ADMIN_INITIAL_PASSWORD", raising=False)
    database.init_db()
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "admin123")
    database.init_db()


# ---------------------------------------------------------------- C2


@pytest.mark.parametrize(
    "secret",
    [None, "", "   ", "troque-por-um-segredo-aleatorio-de-64-caracteres-hex", "segredo-curto-demais-1234567890"],
)
def test_app_secret_inseguro_e_recusado_em_producao(secret, tmp_path, monkeypatch):
    database, _ = _reload_modules(tmp_path, monkeypatch)
    with pytest.raises(database.InsecureProductionConfigError):
        database.validate_production_app_secret(secret)

    # Fluxo real: DATABASE_URL apontando para Postgres aborta antes mesmo de conectar
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@127.0.0.1:1/escala")
    if secret is None:
        monkeypatch.delenv("APP_SECRET", raising=False)
    else:
        monkeypatch.setenv("APP_SECRET", secret)
    assert database.is_production_database() is True
    with pytest.raises(database.InsecureProductionConfigError):
        database.init_db()
    with pytest.raises(database.InsecureProductionConfigError):
        database.get_app_secret()


def test_app_secret_forte_em_producao_e_fallback_secret_key_so_em_dev(tmp_path, monkeypatch):
    database, _ = _reload_modules(tmp_path, monkeypatch)

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@127.0.0.1:1/escala")
    monkeypatch.setenv("APP_SECRET", STRONG_SECRET)
    database.validate_production_app_secret(STRONG_SECRET)
    assert database.get_app_secret() == STRONG_SECRET.encode()

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(database, "DATABASE_URL", "")
    monkeypatch.delenv("APP_SECRET", raising=False)
    secret_file = Path(database.SECRET_FILE)
    secret_file.unlink(missing_ok=True)
    dev_secret = database.get_app_secret()
    assert len(dev_secret) >= 32
    assert secret_file.exists()


# ---------------------------------------------------------------- A2


def test_lockout_por_conta_barra_brute_force_distribuido(tmp_path, monkeypatch):
    _, main = _reload_modules(tmp_path, monkeypatch)
    client = TestClient(main.app, client=("10.0.0.5", 40000))

    for i in range(main.MAX_ACCOUNT_LOGIN_FAILURES):
        ident = "admin" if i % 2 == 0 else "admin@escalalegal.local"
        r = _login(client, username=ident, password="errada!!", headers={"X-Forwarded-For": f"203.0.113.{i + 1}"})
        assert r.status_code == 401, i

    # IP novo e senha correta: a conta segue em cooldown
    locked = _login(client, headers={"X-Forwarded-For": "198.51.100.200"})
    assert locked.status_code == 429
    assert "bloqueada temporariamente" in locked.json()["detail"]
    assert int(locked.headers["retry-after"]) > 0

    # Outras contas não são afetadas
    assert client.post("/api/logout").status_code == 200
    other = _login(client, username="desconhecido", password="qualquer1", headers={"X-Forwarded-For": "198.51.100.201"})
    assert other.status_code == 401


def test_senha_minima_8_em_cadastro_usuario_e_reset(tmp_path, monkeypatch):
    _, main = _reload_modules(tmp_path, monkeypatch)
    client = TestClient(main.app)
    assert _login(client).status_code == 200

    r_user = client.post(
        "/api/users",
        json={"username": "gerente7", "password": "Abc1234", "role": "gerente", "station_id": 1},
    )
    assert r_user.status_code == 422
    r_user_ok = client.post(
        "/api/users",
        json={"username": "gerente8", "password": "Abc12345", "role": "gerente", "station_id": 1},
    )
    assert r_user_ok.status_code == 200, r_user_ok.text

    signup_body = {
        "organization_name": "Rede Curta",
        "station_name": "Posto Curto",
        "username": "dono_curto",
        "email": "dono@curto.com.br",
        "password": "Abc1234",
        "accepted_terms": True,
    }
    assert TestClient(main.app).post("/api/signup", json=signup_body).status_code == 422
    assert (
        client.post("/api/auth/reset-password", json={"token": "x" * 32, "new_password": "Abc1234"}).status_code
        == 422
    )
    gerente_id = r_user_ok.json()["id"]
    assert (
        client.post(f"/api/users/{gerente_id}/reset-password", json={"new_password": "Abc1234"}).status_code == 422
    )
    assert (
        client.post(
            "/api/change-password", json={"current_password": "AdminHardening123!", "new_password": "Abc1234"}
        ).status_code
        == 422
    )

    # Conta antiga com senha de 6 caracteres continua entrando até trocar
    import database

    with database.get_conn() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE username = 'gerente8'", (database.hash_password("abc123"),)
        )
    legacy = TestClient(main.app)
    assert _login(legacy, username="gerente8", password="abc123").status_code == 200


def test_ip_real_atras_de_cloudflare_e_railway(tmp_path, monkeypatch):
    from starlette.requests import Request
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    _, main = _reload_modules(tmp_path, monkeypatch)

    def _req(client_host, xff=None, cf=None):
        headers = []
        if xff:
            headers.append((b"x-forwarded-for", xff.encode()))
        if cf:
            headers.append((b"cf-connecting-ip", cf.encode()))
        return Request({"type": "http", "method": "GET", "path": "/", "headers": headers, "client": (client_host, 1)})

    # Railway -> Cloudflare -> cliente: usa CF-Connecting-IP
    assert main._get_client_ip(_req("100.64.0.10", "198.51.100.7, 172.70.1.2", cf="198.51.100.7")) == "198.51.100.7"
    # Uvicorn já reescreveu client para o IP de borda da Cloudflare
    assert main._get_client_ip(_req("172.70.1.2", cf="203.0.113.9")) == "203.0.113.9"
    # Sem CF-Connecting-IP, usa o hop à esquerda da borda Cloudflare
    assert main._get_client_ip(_req("100.64.0.10", "203.0.113.44, 162.158.5.5")) == "203.0.113.44"
    # Proxy Cloudflare desligado: CF-Connecting-IP forjado é ignorado
    assert main._get_client_ip(_req("100.64.0.10", "203.0.113.50", cf="1.2.3.4")) == "203.0.113.50"
    assert main._get_client_ip(_req("203.0.113.99", cf="1.2.3.4")) == "203.0.113.99"
    # CF-Connecting-IP inválido não é usado
    assert main._get_client_ip(_req("172.70.1.2", cf="não-é-ip")) == "172.70.1.2"

    trusted = "127.0.0.1,::1,10.0.0.0/8,100.64.0.0/10,172.16.0.0/12,192.168.0.0/16,fc00::/7,fe80::/10"
    seen = {}

    @main.app.get("/__test_client_ip")
    def _probe(request: Request):
        seen["ip"] = main._get_client_ip(request)
        return {"ok": True}

    client = TestClient(ProxyHeadersMiddleware(main.app, trusted_hosts=trusted), client=("100.64.0.10", 5000))
    client.get("/__test_client_ip", headers={"X-Forwarded-For": "198.51.100.77, 104.16.0.9", "CF-Connecting-IP": "198.51.100.77"})
    assert seen["ip"] == "198.51.100.77"


# ---------------------------------------------------------------- A5 + M3

_INLINE_HANDLER_RE = re.compile(r"""\son[a-z]+="([^"]*)\"""")
# Interpolações entre aspas dentro de JS inline só podem vir de valores internos (datas ISO calculadas,
# chaves fixas de UI, IDs de contêiner). Dado do banco/usuário vai em data-* + delegação de eventos.
_ALLOWED_QUOTED_INTERPOLATIONS = {
    "iso",
    "nextISO",
    "formatBR(h.start_date)",
    "w.key",
    "st.key",
    "ch.key",
    "targetContainer",
    "containerId",
    "day.date < todayISO() ? defaultRepairCutoff() : day.date",
}


def test_handlers_inline_nao_interpolam_dados_do_usuario():
    offenders = []
    for js in ("app.js", "crew.js", "landing.js", "splash.js"):
        source = (STATIC / js).read_text(encoding="utf-8")
        assert not re.search(r"""on[a-z]+="[^"]*\$\{esc\(""", source), f"{js}: esc() dentro de handler inline"
        assert "eidJs" not in source
        for lineno, line in enumerate(source.splitlines(), start=1):
            for handler in _INLINE_HANDLER_RE.findall(line):
                for expr in re.findall(r"'\$\{([^}]*)\}'", handler):
                    if expr.strip() not in _ALLOWED_QUOTED_INTERPOLATIONS:
                        offenders.append(f"{js}:{lineno}: '${{{expr}}}'")
    assert not offenders, "Interpolação de dado não confiável em handler inline:\n" + "\n".join(offenders)


def test_paginas_publicas_e_equipe_nao_dependem_de_js_inline():
    for page in ("landing.html", "crew.html"):
        html = (STATIC / page).read_text(encoding="utf-8")
        assert not re.search(r"\son[a-z]+=", html), page
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), page
    for js in ("crew.js", "landing.js", "splash.js"):
        assert not re.search(r"""\son[a-z]+=["']""", (STATIC / js).read_text(encoding="utf-8")), js
    for page in ("index.html",):
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", (STATIC / page).read_text(encoding="utf-8")), page


def test_acoes_delegadas_usadas_existem_no_registro():
    source = (STATIC / "app.js").read_text(encoding="utf-8")
    for attr, registry in (("data-click-action", "DELEGATED_CLICK_ACTIONS"), ("data-change-action", "DELEGATED_CHANGE_ACTIONS")):
        used = set(re.findall(attr + r'="([a-z0-9-]+)"', source))
        block = source.split(f"const {registry} = {{", 1)[1].split("\n};", 1)[0]
        registered = set(re.findall(r'^\s+"([a-z0-9-]+)":', block, flags=re.M))
        assert used and used <= registered, (attr, used - registered)
    crew = (STATIC / "crew.js").read_text(encoding="utf-8")
    used_crew = set(re.findall(r'data-crew-(?:click|change)="([a-z0-9-]+)"', crew))
    assert used_crew <= set(re.findall(r'^\s+"([a-z0-9-]+)":', crew, flags=re.M))


def test_csp_header_por_pagina(tmp_path, monkeypatch):
    _, main = _reload_modules(tmp_path, monkeypatch)
    client = TestClient(main.app)

    def _directives(resp):
        csp = resp.headers.get("content-security-policy", "")
        return {part.split()[0]: part.split()[1:] for part in (p.strip() for p in csp.split(";")) if part}

    for path in ("/", "/equipe", "/health", "/api/public/signup-config", "/static/landing.js"):
        d = _directives(client.get(path))
        assert d["script-src"] == ["'self'", "https://cdn.tailwindcss.com", "https://challenges.cloudflare.com"], path
        assert d["frame-src"] == ["https://challenges.cloudflare.com"]
        assert d["object-src"] == ["'none'"]
        assert d["frame-ancestors"] == ["'none'"]
        assert d["connect-src"] == ["'self'"]
        assert "'self'" in d["media-src"]

    panel = _directives(client.get("/app"))
    assert panel["script-src-elem"] == ["'self'", "https://cdn.tailwindcss.com", "https://challenges.cloudflare.com"]
    assert panel["script-src-attr"] == ["'unsafe-inline'"]
    assert "'unsafe-eval'" not in " ".join(sum(panel.values(), []))
    assert panel["frame-src"] == ["https://challenges.cloudflare.com"]
    assert panel["connect-src"] == ["'self'", "https://challenges.cloudflare.com"]
    assert panel["base-uri"] == ["'self'"]

    assert "content-security-policy" not in client.get("/docs").headers
    https = client.get("/", headers={"X-Forwarded-Proto": "https"})
    assert https.headers.get("strict-transport-security", "").startswith("max-age=")


# ---------------------------------------------------------------- M4


def _empty_generate(client, station_id=1):
    return client.post(
        f"/api/stations/{station_id}/generate",
        json={"start_date": "2027-01-04", "num_days": 30, "shifts": [], "employees": []},
    )


def test_rate_limit_do_solver_por_org_ip_e_concorrencia(tmp_path, monkeypatch):
    _, main = _reload_modules(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "SOLVER_MAX_CALLS_PER_ORG", 2)
    client = TestClient(main.app)
    assert _login(client).status_code == 200

    assert _empty_generate(client).status_code == 400
    assert _empty_generate(client).status_code == 400
    limited = _empty_generate(client)
    assert limited.status_code == 429
    assert "Muitas gerações" in limited.json()["detail"]
    assert int(limited.headers["retry-after"]) > 0

    days = [{"date": "2027-01-04", "assignments": {}}]
    assert client.post("/api/schedules/999/repair/plan", json={"days": days}).status_code == 429
    assert client.post("/api/schedules/999/retify", json={"days": days, "reason": "teste"}).status_code == 429

    # Limite por IP, independente da organização
    main._solver_rate_hits.clear()
    monkeypatch.setattr(main, "SOLVER_MAX_CALLS_PER_ORG", 100)
    monkeypatch.setattr(main, "SOLVER_MAX_CALLS_PER_IP", 1)
    assert _empty_generate(client).status_code == 400
    assert _empty_generate(client).status_code == 429

    # Concorrência: já há solves em andamento para a mesma organização
    main._solver_rate_hits.clear()
    monkeypatch.setattr(main, "SOLVER_MAX_CALLS_PER_IP", 100)
    org_id = client.get("/api/me").json()["organization_id"]
    main._solver_in_flight[f"org:{org_id}"] = main.SOLVER_MAX_CONCURRENT_PER_ORG
    busy = _empty_generate(client)
    assert busy.status_code == 429
    assert "em andamento" in busy.json()["detail"]
    main._solver_in_flight.clear()
    assert _empty_generate(client).status_code == 400
    assert main._solver_in_flight == {}


# ---------------------------------------------------------------- Isolamento Superadmin (cross-tenant + UI)


def test_superadmin_bloqueado_403_em_rotas_operacionais_de_outra_organizacao(tmp_path, monkeypatch):
    """Garante que o superadmin não acessa nem edita postos, frentistas, geração ou exportação de outra org."""
    _, main = _reload_modules(tmp_path, monkeypatch)

    # 1) Cliente se cadastra em organização própria, configura turnos/frentistas e gera escala
    cli = TestClient(main.app)
    r_signup = cli.post(
        "/api/signup",
        json={
            "organization_name": "Rede Cliente Isolada",
            "station_name": "Posto Cliente 1",
            "username": "admin_isolado",
            "email": "admin@clienteisolado.com.br",
            "password": "SenhaCliente2026!",
            "accepted_terms": True,
        },
    )
    assert r_signup.status_code == 200, r_signup.text
    client_station_id = r_signup.json()["station"]["id"]

    shifts = [
        {"name": "Manhã", "start_hhmm": "06:00", "end_hhmm": "14:00", "break_minutes": 60, "min_staff": 1},
    ]
    employees = [
        {"id": "E1", "name": "João Cliente", "gender": "M", "fixed_shift": "Manhã", "absences": []},
        {"id": "E2", "name": "Carlos Cliente", "gender": "M", "fixed_shift": "Manhã", "absences": []},
        {"id": "E3", "name": "Maria Cliente", "gender": "F", "fixed_shift": "Manhã", "absences": []},
    ]
    r_cfg = cli.put(
        f"/api/stations/{client_station_id}/config",
        json={"shifts": shifts, "employees": employees},
    )
    assert r_cfg.status_code == 200, r_cfg.text

    r_gen = cli.post(
        f"/api/stations/{client_station_id}/generate",
        json={
            "start_date": "2027-01-04",
            "num_days": 30,
            "shifts": shifts,
            "employees": employees,
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200, r_gen.text
    client_schedule_id = r_gen.json()["schedule_id"]

    # 2) Superadmin loga na plataforma e tenta acessar/operar o posto e a escala da outra organização
    sa = TestClient(main.app)
    assert _login(sa).status_code == 200

    sa_stations = sa.get("/api/stations").json()
    assert all(s["id"] != client_station_id for s in sa_stations)

    assert sa.get(f"/api/stations/{client_station_id}/config").status_code == 403
    assert sa.put(
        f"/api/stations/{client_station_id}/config",
        json={"shifts": shifts, "employees": employees},
    ).status_code == 403
    assert sa.post(
        f"/api/stations/{client_station_id}/generate",
        json={"start_date": "2027-01-04", "num_days": 30, "shifts": shifts, "employees": employees},
    ).status_code == 403
    assert sa.get(f"/api/stations/{client_station_id}/crew").status_code == 403
    assert sa.post(
        f"/api/stations/{client_station_id}/absences",
        json={"employee_id": "E1", "start": "2027-01-10", "end": "2027-01-12", "type": "atestado"},
    ).status_code == 403
    assert sa.get(f"/api/schedules/{client_schedule_id}").status_code == 403
    assert sa.get(f"/api/schedules/{client_schedule_id}/export.json").status_code == 403
    assert sa.get(f"/api/schedules/{client_schedule_id}/export-payroll.csv").status_code == 403
    assert sa.get(f"/api/schedules/{client_schedule_id}/export-rep.csv").status_code == 403


def test_frontend_superadmin_interface_separada_vs_admin_e_gerente():
    """Superadmin abre direto em 'superadmin' sem seletor/menus operacionais; admin e gerente preservam o fluxo."""
    import json
    import shutil
    import subprocess

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    app_js = STATIC / "app.js"
    harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    _set: set,
    add(...c) { c.forEach((x) => set.add(x)); },
    remove(...c) { c.forEach((x) => set.delete(x)); },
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

function runScenario(userPayload) {
  const elements = {};
  function makeEl(id) {
    const initialHidden = [
      "nav-wizard", "nav-team", "nav-absences", "navAdminSection", "navSuperadminSection",
      "sidebarOrgCard", "btnSidebarBetaFeedback", "nextActionBar", "view-overview", "view-superadmin",
    ].includes(id) ? ["hidden"] : [];
    const cls = makeClassList(initialHidden);
    let _innerHTML = "";
    const el = {
      id,
      get innerHTML() { return _innerHTML; },
      set innerHTML(v) {
        _innerHTML = String(v || "");
        if (id === "stationSelect") {
          const m = _innerHTML.match(/value="(\d+)"/);
          if (m) el.value = m[1];
        }
      },
      textContent: "", value: "", checked: false, disabled: false,
      get className() { return Array.from(cls._set).join(" "); },
      set className(v) { cls._set.clear(); String(v || "").split(/\s+/).filter(Boolean).forEach((c) => cls._set.add(c)); },
      classList: cls, dataset: {},
      style: {},
      setAttribute() {}, getAttribute() { return null; },
      querySelector() { return null; },
      querySelectorAll() { return []; },
      addEventListener() {},
    };
    return el;
  }
  const doc = {
    documentElement: { classList: makeClassList() },
    body: { classList: makeClassList() },
    getElementById(id) { if (!elements[id]) elements[id] = makeEl(id); return elements[id]; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    addEventListener() {},
  };

  const fetched = [];
  const fakeFetch = async (url) => {
    fetched.push(url);
    if (url === "/api/me") return { ok: true, status: 200, json: async () => userPayload };
    if (url === "/api/stations") {
      return { ok: true, status: 200, json: async () => [{ id: 10, name: "Posto Matriz", code: "PM", unit_type: "posto_pista" }] };
    }
    if (url === "/api/stations/10/config") {
      return { ok: true, status: 200, json: async () => ({ shifts: [], employees: [], history: [], holidays: [] }) };
    }
    if (url === "/api/stations/10/crew") return { ok: true, status: 200, json: async () => ({ employees: [] }) };
    if (url === "/api/stations/10/crew-requests") return { ok: true, status: 200, json: async () => [] };
    if (url === "/api/users") return { ok: true, status: 200, json: async () => [] };
    if (url === "/api/billing/status") return { ok: false, status: 404, json: async () => ({}) };
    if (url === "/api/superadmin/launch-overview") return { ok: true, status: 200, json: async () => ({ summary: {}, setup_funnel: {}, clients: [] }) };
    if (url === "/api/superadmin/support-requests") return { ok: true, status: 200, json: async () => ({ requests: [], counts: {} }) };
    if (url === "/api/superadmin/beta-feedback") return { ok: true, status: 200, json: async () => ({ feedbacks: [], counts: {} }) };
    if (url === "/api/superadmin/organizations") return { ok: true, status: 200, json: async () => [] };
    if (url === "/api/superadmin/waitlist") return { ok: true, status: 200, json: async () => ({ leads: [], pending_count: 0, total_count: 0, counts_by_status: {} }) };
    if (url === "/api/superadmin/beta-coupons") return { ok: true, status: 200, json: async () => [] };
    if (url === "/api/superadmin/campaigns") return { ok: true, status: 200, json: async () => [] };
    if (url === "/api/superadmin/settings") return { ok: true, status: 200, json: async () => ({ public_signup_enabled: true, signup_org_limit: 50 }) };
    if (url === "/api/superadmin/legal-acceptances") return { ok: true, status: 200, json: async () => [] };
    return { ok: true, status: 200, json: async () => ({}) };
  };

  const sandbox = {
    console, document: doc,
    window: { innerWidth: 1440, innerHeight: 900, location: { origin: "https://escalaposto.com.br" }, addEventListener() {} },
    location: { hash: "", search: "", pathname: "/app", reload() {} },
    history: { replaceState() {} },
    localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
    sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
    URLSearchParams,
    fetch: fakeFetch,
    setTimeout, clearTimeout, setInterval: () => 1, clearInterval() {},
    Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
    encodeURIComponent, decodeURIComponent,
  };
  sandbox.globalThis = sandbox;
  const ctx = vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx, { filename: "static/app.js" });

  return vm.runInContext(`
    (async () => {
      await init();
      const afterInitView = currentView;
      const redirected = {};
      for (const v of ["overview", "schedule", "team", "absences", "history", "wizard", "admin"]) {
        navigateTo(v);
        redirected[v] = currentView;
      }
      navigateTo(afterInitView);
      const isHidden = (id) => document.getElementById(id).classList.contains("hidden");
      return {
        afterInitView,
        redirected,
        hidden: {
          sidebarStationSelector: isHidden("sidebarStationSelector"),
          navOperationalSection: isHidden("navOperationalSection"),
          navWizard: isHidden("nav-wizard"),
          navAdminSection: isHidden("navAdminSection"),
          navSuperadminSection: isHidden("navSuperadminSection"),
          sidebarOrgCard: isHidden("sidebarOrgCard"),
          btnSidebarSupport: isHidden("btnSidebarSupport"),
          btnSidebarBetaFeedback: isHidden("btnSidebarBetaFeedback"),
          nextActionBar: isHidden("nextActionBar"),
          viewSuperadmin: isHidden("view-superadmin"),
          viewOverview: isHidden("view-overview"),
        },
        nextActionHtml: document.getElementById("nextActionBar").innerHTML,
      };
    })()
  `, ctx).then((out) => ({ ...out, fetched }));
}

(async () => {
  const sa = await runScenario({
    id: 1, username: "admin", role: "superadmin", is_superadmin: true,
    organization_id: 1,
    organization: { id: 1, name: "Organização Principal", plan: "corporativo", status: "active", max_stations: 999, billing_mode: "active" },
  });
  const adm = await runScenario({
    id: 2, username: "dono", role: "admin", is_superadmin: false,
    organization_id: 2,
    organization: { id: 2, name: "Posto Cliente", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial" },
  });
  const ger = await runScenario({
    id: 3, username: "gerente1", role: "gerente", is_superadmin: false,
    organization_id: 2,
    organization: { id: 2, name: "Posto Cliente", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial" },
  });
  process.stdout.write(JSON.stringify({ sa, adm, ger }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"APP_JS_PATH": str(app_js)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    data = json.loads(proc.stdout)

    # 1) Superadmin: abre em 'superadmin', redireciona visões operacionais, sem chamadas nem menus de posto
    sa = data["sa"]
    assert sa["afterInitView"] == "superadmin"
    assert all(v == "superadmin" for v in sa["redirected"].values())
    assert sa["hidden"]["sidebarStationSelector"] is True
    assert sa["hidden"]["navOperationalSection"] is True
    assert sa["hidden"]["navWizard"] is True
    assert sa["hidden"]["navAdminSection"] is True
    assert sa["hidden"]["navSuperadminSection"] is False
    assert sa["hidden"]["sidebarOrgCard"] is True
    assert sa["hidden"]["btnSidebarSupport"] is True
    assert sa["hidden"]["btnSidebarBetaFeedback"] is True
    assert sa["hidden"]["nextActionBar"] is True
    assert sa["nextActionHtml"] == ""
    assert sa["hidden"]["viewSuperadmin"] is False
    assert sa["hidden"]["viewOverview"] is True
    assert "/api/stations" not in sa["fetched"]
    assert "/api/users" not in sa["fetched"]
    assert "/api/billing/status" not in sa["fetched"]
    assert "/api/superadmin/launch-overview" in sa["fetched"]

    # 2) Admin cliente: fluxo operacional + gestão preservados
    adm = data["adm"]
    assert adm["afterInitView"] == "overview"
    assert adm["redirected"]["overview"] == "overview"
    assert adm["redirected"]["admin"] == "admin"
    assert adm["hidden"]["sidebarStationSelector"] is False
    assert adm["hidden"]["navOperationalSection"] is False
    assert adm["hidden"]["navWizard"] is False
    assert adm["hidden"]["navAdminSection"] is False
    assert adm["hidden"]["navSuperadminSection"] is True
    assert adm["hidden"]["sidebarOrgCard"] is False
    assert adm["hidden"]["btnSidebarSupport"] is False
    assert adm["hidden"]["viewOverview"] is False
    assert adm["hidden"]["nextActionBar"] is False
    assert "/api/stations" in adm["fetched"]

    # 3) Gerente: fluxo operacional preservado, sem gestão de org nem superadmin
    ger = data["ger"]
    assert ger["afterInitView"] == "overview"
    assert ger["redirected"]["team"] == "team"
    assert ger["redirected"]["admin"] == "overview"
    assert ger["hidden"]["sidebarStationSelector"] is False
    assert ger["hidden"]["navOperationalSection"] is False
    assert ger["hidden"]["navWizard"] is False
    assert ger["hidden"]["navAdminSection"] is True
    assert ger["hidden"]["navSuperadminSection"] is True
    assert ger["hidden"]["sidebarOrgCard"] is False
    assert ger["hidden"]["btnSidebarSupport"] is False
    assert ger["hidden"]["viewOverview"] is False
    assert "/api/stations" in ger["fetched"]

