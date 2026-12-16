"""Testes de contrato e regressão contra redundância de botões/CTAs nas telas da SPA.

Garante que cada tela da SPA (/app) exiba apenas uma instância clara de cada ação principal,
eliminando duplicações entre o cabeçalho (#topbarActions) e o corpo da própria tela, bem como
duplicações internas em sub-abas e banners contextuais.
"""

import importlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = REPO_ROOT / "static" / "app.js"


def _run_app_harness(script_body: str) -> dict:
    """Executa static/app.js em Node (vm) com DOM mínimo para validar o comportamento real."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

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
    toArray() { return Array.from(set); },
  };
}

function makeElement(id, initialClasses = []) {
  const attrs = {};
  return {
    id,
    innerHTML: "",
    textContent: "",
    value: "",
    checked: false,
    disabled: false,
    className: initialClasses.join(" "),
    classList: makeClassList(initialClasses),
    dataset: {},
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k] ?? null; },
    querySelectorAll() { return []; },
    addEventListener() {},
  };
}

const elements = {};
const doc = {
  documentElement: { classList: makeClassList() },
  getElementById(id) {
    if (!elements[id]) elements[id] = makeElement(id);
    return elements[id];
  },
  querySelector() { return null; },
  addEventListener() {},
};

const sandbox = {
  console,
  document: doc,
  window: { innerWidth: 1440, innerHeight: 900, location: { origin: "http://localhost:8000" } },
  location: { hash: "", search: "", pathname: "/app", reload() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  fetch: async () => ({ ok: false, status: 401, json: async () => ({}) }),
  setTimeout,
  clearTimeout,
  Date,
  Math,
  JSON,
  Map,
  Set,
  Array,
  Object,
  Number,
  String,
  Boolean,
  RegExp,
  Promise,
  encodeURIComponent,
  decodeURIComponent,
};
sandbox.globalThis = sandbox;

const code = fs.readFileSync(process.env.APP_JS_PATH, "utf8");
const ctx = vm.createContext(sandbox);
vm.runInContext(code, ctx, { filename: "static/app.js" });

const result = (function runScenario() {
""" + script_body + r"""
})();

process.stdout.write(JSON.stringify(result));
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"APP_JS_PATH": str(APP_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node harness failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    return json.loads(proc.stdout)


def test_html_e_js_sem_ctas_redundantes_nas_telas(tmp_path, monkeypatch):
    monkeypatch.setenv("ESCALA_DB_PATH", str(tmp_path / "ui_ctas.db"))
    monkeypatch.setenv("ESCALA_SECRET_KEY", "test-secret-ui-ctas")

    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    client = TestClient(main.app)

    r_index = client.get("/app")
    assert r_index.status_code == 200
    html = r_index.text

    # Redundâncias removidas no HTML
    assert 'id="btnNextFromSchedule"' not in html
    assert 'id="btnNewFromHistory"' not in html
    assert "+ Nova Escala Consecutiva" not in html
    assert "Ir para Nova Escala" not in html

    # Controles essenciais preservados
    assert 'id="topbarActions"' in html
    assert 'id="nav-wizard"' in html
    assert 'id="scheduleEmptyCta"' in html
    assert 'id="btnPublishSchedule"' in html
    assert 'id="btnReopenSchedule"' in html
    assert 'id="btnQuickMedicalLeave"' in html
    assert 'id="btnToggleManualEdit"' in html
    assert 'id="btnPrint"' in html
    assert 'id="btnExport"' in html
    assert 'id="btnExportPayrollCsv"' in html
    assert 'id="btnExportRepCsv"' in html
    assert 'onclick="exportarLaudoJSON()"' in html

    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    js = r_js.text
    assert "btnNextFromSchedule" not in js
    assert "btnNewFromHistory" not in js
    assert "Exportar JSON (RH / Folha)" not in js
    assert "imprimirLaudoLegal()" in js


@pytest.mark.parametrize("role", ["admin", "gerente", "superadmin"])
def test_topbar_actions_sem_duplicacao_em_todas_as_telas_com_e_sem_historico(role):
    res = _run_app_harness(f"""
  vm.runInContext(`
    currentUser = {{ username: "{role}_user", role: "{role}" }};
    stations = [{{ id: 1, name: "Posto Central", code: "PC" }}];
    adminUsers = [];
    currentStationId = 1;
    shifts = [{{ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:20", break_minutes: 60, min_staff: 2, regime: "5x2" }}];
    employees = [{{ id: "E1", name: "Ana", gender: "F", fixed_shift: "Manhã", work_regime: "5x2", absences: [] }}];
    stationHistory = [{{ id: 10, start_date: "2026-12-01", num_days: 31, created_by: "{role}_user" }}];
  `, ctx);

  const views = ["overview", "schedule", "team", "absences", "history", "wizard", "admin", "superadmin"];
  const withHistory = {{}};
  for (const v of views) {{
    vm.runInContext(`renderTopbarActions("${{v}}")`, ctx);
    withHistory[v] = elements.topbarActions.innerHTML;
  }}

  vm.runInContext(`stationHistory = [];`, ctx);
  const withoutHistory = {{}};
  for (const v of views) {{
    vm.runInContext(`renderTopbarActions("${{v}}")`, ctx);
    withoutHistory[v] = elements.topbarActions.innerHTML;
  }}

  vm.runInContext(`renderScheduleEmptyCta();`, ctx);
  const emptyScheduleCta = elements.scheduleEmptyCta.innerHTML;

  return {{ withHistory, withoutHistory, emptyScheduleCta }};
""")

    # Telas que já têm CTA próprio (overview) ou não devem exibir o CTA de nova escala (wizard, admin, superadmin)
    for v in ("overview", "wizard", "admin", "superadmin"):
        assert res["withHistory"][v] == "", f"topbarActions deveria ficar vazio em {v}"
        assert res["withoutHistory"][v] == "", f"topbarActions deveria ficar vazio em {v}"

    # Telas operacionais exibem exatamente 1 botão no topbar com rótulo e modo corretos
    for v in ("schedule", "team", "absences", "history"):
        html_with = res["withHistory"][v]
        assert html_with.count("<button") == 1
        assert "+ Próximo Período" in html_with
        assert "abrirWizardNovaEscala('continue')" in html_with

        html_without = res["withoutHistory"][v]
        assert html_without.count("<button") == 1
        assert "+ Nova Escala" in html_without
        assert "abrirWizardNovaEscala('fresh')" in html_without

    # Empty state da tela de Escalas continua preservado
    assert "+ Criar Primeira Escala" in res["emptyScheduleCta"]


def test_topbar_actions_vazio_para_perfil_somente_leitura():
    res = _run_app_harness("""
  vm.runInContext(`
    currentUser = { username: "leitor", role: "usuario" };
    stations = [{ id: 1, name: "Posto Central", code: "PC" }];
    currentStationId = 1;
    stationHistory = [{ id: 10, start_date: "2026-12-01", num_days: 31, created_by: "admin" }];
  `, ctx);

  const views = ["overview", "schedule", "team", "absences", "history"];
  const out = {};
  for (const v of views) {
    vm.runInContext(`renderTopbarActions("${v}")`, ctx);
    out[v] = elements.topbarActions.innerHTML;
  }
  return out;
""")

    for v, html in res.items():
        assert html == "", f"Usuário somente leitura não deveria ver CTA em {v}"


def test_auditoria_legal_sem_botao_json_duplicado_e_com_impressao_laudo():
    res = _run_app_harness("""
  vm.runInContext(`
    currentUser = { username: "admin", role: "admin" };
    stations = [{ id: 1, name: "Posto Central", code: "PC" }];
    currentStationId = 1;
    activeScheduleId = 10;
    renderLegalReport({
      schedule_status: "draft",
      legal_hash: "abc123",
      legal_report: {
        overall_status: "conforme",
        rules_passed: 7,
        rules_total: 7,
        rules_failed: 0,
        rules_warning: 0,
        period_start_br: "01/12/2026",
        period_end_br: "31/12/2026",
        num_days: 31,
        weekly_cap_hours: 42,
        active_employees_count: 6,
        holidays_count: 1,
        holiday_shifts_worked: 4,
        total_night_hours: 0,
        total_absence_days: 0,
        rules: [{ title: "Teto semanal", legal_basis: "EC 141", status: "ok", summary: "OK" }],
      },
    });
  `, ctx);
  return { html: elements.legalReportSection.innerHTML };
""")

    html = res["html"]
    assert "imprimirLaudoLegal()" in html
    assert "Imprimir Laudo &amp; Auditoria" in html
    assert "exportarJSONIntegracao" not in html
    assert "exportarLaudoJSON" not in html


def test_banner_consistencia_evita_duplicar_resolver_automaticamente():
    res = _run_app_harness("""
  const baseData = {
    schedule_status: "draft",
    consistency: { status: "error", error_count: 2, warning_count: 0, issues: [] },
  };
  vm.runInContext(`
    currentUser = { username: "admin", role: "admin" };
    activeScheduleId = 10;
  `, ctx);

  // 1) Rascunho fora da edição manual: exibe Corrigir Manualmente + Resolver Automaticamente
  vm.runInContext(`
    manualEditMode = false;
    lastResult = ${JSON.stringify(baseData)};
    renderConsistencyBanner(lastResult);
  `, ctx);
  const draftNormal = elements.scheduleConsistencyBanner.innerHTML;

  // 2) Durante edição manual: manualEditBar já exibe Resolver automaticamente -> banner não duplica
  vm.runInContext(`
    manualEditMode = true;
    renderConsistencyBanner(lastResult);
  `, ctx);
  const draftManual = elements.scheduleConsistencyBanner.innerHTML;

  // 3) Escala publicada fora da edição manual: frozenScheduleBanner já exibe Resolver / Retificar -> banner não duplica
  vm.runInContext(`
    manualEditMode = false;
    lastResult = ${JSON.stringify({ ...baseData, schedule_status: "published" })};
    renderConsistencyBanner(lastResult);
  `, ctx);
  const publishedNormal = elements.scheduleConsistencyBanner.innerHTML;

  return { draftNormal, draftManual, publishedNormal };
""")

    assert "Corrigir Manualmente" in res["draftNormal"]
    assert "Resolver Automaticamente" in res["draftNormal"]

    assert "Corrigir Manualmente" not in res["draftManual"]
    assert "Resolver Automaticamente" not in res["draftManual"]
    assert "Ver Inconsistências (2)" in res["draftManual"]

    assert "Corrigir Manualmente" in res["publishedNormal"]
    assert "Resolver Automaticamente" not in res["publishedNormal"]
