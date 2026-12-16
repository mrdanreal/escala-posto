"""Testes de contrato e comportamento da tela inicial do posto (Início & Fluxo).

Cobre:
- Remoção do quadro redundante "Primeiro Ciclo do Posto" antes da 1ª escala salva.
- Exibição condicional do card de Virada de Mês / alerta de consistência apenas após a 1ª escala salva.
- Comportamento do quadro "Configuração Inicial do Posto": expandido por padrão no setup incompleto,
  colapsado por padrão após o setup concluído e expansível/recolhível sob demanda.
- Equivalência e regras específicas para perfis `admin`, `gerente` e `usuario`.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = REPO_ROOT / "static" / "app.js"
INDEX_HTML_PATH = REPO_ROOT / "static" / "index.html"


def _run_overview_harness(script_body: str) -> dict:
    """Executa o código real de static/app.js em Node (vm) com DOM mínimo e retorna o resultado JSON."""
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
    querySelector() { return makeElement("child"); },
    querySelectorAll() { return []; },
    appendChild() {},
    remove() {},
    addEventListener() {},
  };
}

const initialElements = {
  ovStationCode: [],
  ovStationName: [],
  ovStatusText: [],
  ovHeroActions: [],
  ovKpiGrid: [],
  ovOperationalCard: ["hidden"],
  ovSetupCard: ["p-5", "sm:p-6"],
  ovSetupToggleBtn: [],
  ovSetupSubtitle: [],
  ovProgressBadge: [],
  ovSetupToggleLabel: [],
  ovSetupChevron: ["rotate-180"],
  ovSetupBody: [],
  ovChecklist: [],
  ovNextCycleCard: ["hidden"],
  ovShiftsSummary: [],
  ovManageTeamBtn: [],
  btnToggleDensity: [],
  loginView: ["hidden"],
  appShell: ["hidden"],
  absenceModal: ["hidden"],
  cellEditPopover: ["hidden"],
  genericModal: ["hidden"],
};

const elements = {};
for (const [id, cls] of Object.entries(initialElements)) {
  elements[id] = makeElement(id, cls);
}

const doc = {
  documentElement: { classList: makeClassList() },
  getElementById(id) {
    if (!elements[id]) elements[id] = makeElement(id);
    return elements[id];
  },
  createElement(tag) {
    return makeElement(tag);
  },
  addEventListener() {},
};

const sandbox = {
  console,
  document: doc,
  window: { innerWidth: 1440, innerHeight: 900 },
  location: { hash: "", reload() {} },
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

function snapshot() {
  return {
    setupComplete: vm.runInContext("isStationSetupComplete()", ctx),
    opCardHidden: elements.ovOperationalCard.classList.contains("hidden"),
    opCardHtml: elements.ovOperationalCard.innerHTML,
    setupCardHidden: elements.ovSetupCard.classList.contains("hidden"),
    setupBodyHidden: elements.ovSetupBody.classList.contains("hidden"),
    setupAriaExpanded: elements.ovSetupToggleBtn.getAttribute("aria-expanded"),
    setupToggleLabel: elements.ovSetupToggleLabel.textContent,
    setupChevronRotated: elements.ovSetupChevron.classList.contains("rotate-180"),
    setupBadgeText: elements.ovProgressBadge.textContent,
    setupBadgeClass: elements.ovProgressBadge.className,
    setupSubtitle: elements.ovSetupSubtitle.textContent,
    checklistHtml: elements.ovChecklist.innerHTML,
    kpiGridHtml: elements.ovKpiGrid.innerHTML,
    shiftsSummaryHtml: elements.ovShiftsSummary.innerHTML,
    nextCycleHidden: elements.ovNextCycleCard.classList.contains("hidden"),
    nextCycleHtml: elements.ovNextCycleCard.innerHTML,
    heroActionsHtml: elements.ovHeroActions.innerHTML,
    wizTeamStatusBannerHtml: doc.getElementById("wizTeamStatusBanner").innerHTML,
    wizShiftsContainerHtml: doc.getElementById("wizShiftsContainer").innerHTML,
    teamCapacityBannerHtml: doc.getElementById("teamCapacityBanner").innerHTML,
    shiftsContainerHtml: doc.getElementById("shiftsContainer").innerHTML,
    teamDirty: vm.runInContext("teamDirty", ctx),
    shiftsCount: vm.runInContext("shifts.length", ctx),
    persistedShiftsCount: vm.runInContext("getPersistedShiftsForOverview().length", ctx),
  };
}

(async function runScenario() {
""" + script_body + r"""
})().then((result) => {
  process.stdout.write(JSON.stringify(result), () => process.exit(0));
}).catch((err) => {
  console.error(err);
  process.exit(1);
});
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


def test_html_e_js_sem_quadro_primeiro_ciclo_e_com_toggle_setup(tmp_path, monkeypatch):
    monkeypatch.setenv("ESCALA_DB_PATH", str(tmp_path / "overview_ui.db"))
    monkeypatch.setenv("ESCALA_SECRET_KEY", "test-secret-overview-ui")

    import importlib
    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    client = TestClient(main.app)

    r_index = client.get("/app")
    assert r_index.status_code == 200
    html = r_index.text
    assert 'id="ovSetupCard"' in html
    assert 'id="ovSetupToggleBtn"' in html
    assert 'id="ovSetupBody"' in html
    assert 'id="ovSetupToggleLabel"' in html
    assert 'id="ovSetupChevron"' in html
    assert 'id="ovOperationalCard"' in html
    assert 'id="ovNextCycleCard" class="hidden ' in html

    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    js = r_js.text
    assert "Primeiro Ciclo do Posto" not in js
    assert "Configure e gere sua 1ª escala" not in js
    assert "Abrir Assistente de Nova Escala" not in js


@pytest.mark.parametrize("role", ["admin", "gerente"])
def test_overview_setup_incompleto_sem_primeiro_ciclo_e_checklist_expandido(role):
    res = _run_overview_harness(f"""
  vm.runInContext(`
    currentUser = {{ username: "{role}_user", role: "{role}" }};
    stations = [{{ id: 1, name: "Posto Central", code: "PC" }}];
    adminUsers = [];
    currentStationId = 1;
    shifts = [
      {{ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:20", break_minutes: 60, min_staff: 2, regime: "5x2" }},
      {{ name: "Tarde", start_hhmm: "14:00", end_hhmm: "22:20", break_minutes: 60, min_staff: 2, regime: "5x2" }},
    ];
    employees = [];
    stationHistory = [];
    latestScheduleRoster = null;
    ovSetupExpandedOverride = null;
    ovSetupLastCompleteState = null;
    renderOverview();
  `, ctx);
  const initial = snapshot();

  vm.runInContext("toggleOverviewSetupCard();", ctx);
  const afterCollapse = snapshot();

  vm.runInContext("toggleOverviewSetupCard();", ctx);
  const afterReexpand = snapshot();

  return {{ initial, afterCollapse, afterReexpand }};
""")

    initial = res["initial"]
    assert initial["setupComplete"] is False
    # Sem escala salva: quadro "Primeiro Ciclo do Posto" não existe mais e ovNextCycleCard fica oculto
    assert initial["nextCycleHidden"] is True
    assert initial["nextCycleHtml"] == ""
    assert "Primeiro Ciclo" not in initial["nextCycleHtml"]
    # Painel operacional oculto no setup inicial
    assert initial["opCardHidden"] is True
    # Quadro de passos da configuração inicia expandido por padrão
    assert initial["setupCardHidden"] is False
    assert initial["setupBodyHidden"] is False
    assert initial["setupAriaExpanded"] == "true"
    assert initial["setupToggleLabel"] == "Ocultar passos"
    assert initial["setupChevronRotated"] is True
    # Admin vê 5 passos (inclui acesso de gerente opcional); gerente vê 4 passos
    if role == "admin":
        assert "2/5 concluídas" in initial["setupBadgeText"]
        assert "Acesso de gerente" in initial["checklistHtml"]
    else:
        assert "2/4 concluídas" in initial["setupBadgeText"]
        assert "Acesso de gerente" not in initial["checklistHtml"]
        assert "Gerenciar postos" not in initial["checklistHtml"]

    # Toggle manual recolhe e expande corretamente mesmo no estado incompleto
    assert res["afterCollapse"]["setupBodyHidden"] is True
    assert res["afterCollapse"]["setupAriaExpanded"] == "false"
    assert res["afterCollapse"]["setupToggleLabel"] == "Mostrar passos"
    assert res["afterReexpand"]["setupBodyHidden"] is False
    assert res["afterReexpand"]["setupAriaExpanded"] == "true"
    assert res["afterReexpand"]["setupToggleLabel"] == "Ocultar passos"


@pytest.mark.parametrize("role", ["admin", "gerente"])
def test_overview_setup_concluido_colapsado_por_padrao_e_expansivel_sob_demanda(role):
    res = _run_overview_harness(f"""
  vm.runInContext(`
    currentUser = {{ username: "{role}_user", role: "{role}" }};
    stations = [{{ id: 1, name: "Posto Central", code: "PC" }}];
    adminUsers = [{{ id: 2, username: "ger1", role: "gerente", station_ids: [1] }}];
    currentStationId = 1;
    shifts = [
      {{ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:20", break_minutes: 60, min_staff: 2, regime: "5x2" }},
      {{ name: "Tarde", start_hhmm: "14:00", end_hhmm: "22:20", break_minutes: 60, min_staff: 2, regime: "5x2" }},
    ];
    employees = [
      {{ id: "E1", name: "Ana", gender: "F", fixed_shift: "Manhã", work_regime: "5x2", absences: [] }},
      {{ id: "E2", name: "Bia", gender: "F", fixed_shift: "Manhã", work_regime: "5x2", absences: [] }},
      {{ id: "E3", name: "Caio", gender: "M", fixed_shift: "Manhã", work_regime: "5x2", absences: [] }},
      {{ id: "E4", name: "Davi", gender: "M", fixed_shift: "Tarde", work_regime: "5x2", absences: [] }},
      {{ id: "E5", name: "Eva", gender: "F", fixed_shift: "Tarde", work_regime: "5x2", absences: [] }},
      {{ id: "E6", name: "Gil", gender: "M", fixed_shift: "Tarde", work_regime: "5x2", absences: [] }},
    ];
    stationHistory = [
      {{ id: 42, start_date: "2026-12-01", num_days: 31, created_by: "{role}_user", status: "published" }},
    ];
    latestScheduleRoster = {{
      schedule_id: 42,
      start_date: "2026-12-01",
      end_date: "2026-12-31",
      consistency: {{ error_count: 1, warning_count: 0 }},
    }};
    ovSetupExpandedOverride = null;
    ovSetupLastCompleteState = null;
    renderOverview();
  `, ctx);
  const initial = snapshot();

  vm.runInContext("toggleOverviewSetupCard();", ctx);
  const afterExpand = snapshot();

  vm.runInContext("toggleOverviewSetupCard();", ctx);
  const afterCollapseAgain = snapshot();

  return {{ initial, afterExpand, afterCollapseAgain }};
""")

    initial = res["initial"]
    assert initial["setupComplete"] is True
    # Painel operacional exibido normalmente
    assert initial["opCardHidden"] is False
    assert "Operação da Escala Vigente" in initial["opCardHtml"]
    # Quadro de passos fica colapsado por padrão após setup concluído
    assert initial["setupCardHidden"] is False
    assert initial["setupBodyHidden"] is True
    assert initial["setupAriaExpanded"] == "false"
    assert initial["setupToggleLabel"] == "Mostrar passos"
    assert initial["setupChevronRotated"] is False
    expected_ratio = "5/5" if role == "admin" else "4/4"
    assert f"Setup concluído ({expected_ratio})" in initial["setupBadgeText"]
    # Conteúdo do checklist já está atualizado e pronto para expansão sob demanda
    assert "1. Posto cadastrado" in initial["checklistHtml"]
    assert "Gerar próximo mês" in initial["checklistHtml"]
    # Card de Virada de Mês e alerta de consistência continuam funcionando quando há escala salva
    assert initial["nextCycleHidden"] is False
    assert "Próximo período" in initial["nextCycleHtml"]
    assert "abrirEscalaComRevisao(42)" in initial["nextCycleHtml"]
    assert "Gerar escala a partir de 01/01/2027" in initial["nextCycleHtml"]
    assert "Virada" not in initial["nextCycleHtml"]
    assert "Primeiro Ciclo" not in initial["nextCycleHtml"]

    # Usuário pode expandir sob demanda e recolher novamente
    assert res["afterExpand"]["setupBodyHidden"] is False
    assert res["afterExpand"]["setupAriaExpanded"] == "true"
    assert res["afterExpand"]["setupToggleLabel"] == "Ocultar passos"
    assert res["afterExpand"]["setupChevronRotated"] is True

    assert res["afterCollapseAgain"]["setupBodyHidden"] is True
    assert res["afterCollapseAgain"]["setupAriaExpanded"] == "false"
    assert res["afterCollapseAgain"]["setupToggleLabel"] == "Mostrar passos"


@pytest.mark.parametrize("role", ["admin", "gerente"])
def test_overview_transicao_incompleto_para_concluido_colapsa_automaticamente(role):
    res = _run_overview_harness(f"""
  vm.runInContext(`
    currentUser = {{ username: "{role}_user", role: "{role}" }};
    stations = [{{ id: 1, name: "Posto Rodovia", code: "PR" }}];
    adminUsers = [];
    currentStationId = 1;
    shifts = [
      {{ name: "Diurno", start_hhmm: "08:00", end_hhmm: "17:00", break_minutes: 60, min_staff: 1, regime: "5x2" }},
    ];
    employees = [
      {{ id: "E1", name: "Ana", gender: "F", fixed_shift: "Diurno", work_regime: "5x2", absences: [] }},
      {{ id: "E2", name: "Caio", gender: "M", fixed_shift: "Diurno", work_regime: "5x2", absences: [] }},
    ];
    stationHistory = [];
    latestScheduleRoster = null;
    ovSetupExpandedOverride = null;
    ovSetupLastCompleteState = null;
    renderOverview();
  `, ctx);
  const beforeComplete = snapshot();

  // Simula conclusão do setup ao salvar a primeira escala
  vm.runInContext(`
    stationHistory = [{{ id: 7, start_date: "2026-12-01", num_days: 30, created_by: "{role}_user" }}];
    latestScheduleRoster = {{ schedule_id: 7, start_date: "2026-12-01", end_date: "2026-12-30", consistency: {{ error_count: 0, warning_count: 0 }} }};
    renderOverview();
  `, ctx);
  const afterComplete = snapshot();

  // Simula remoção da última escala (volta para setup incompleto -> expande automaticamente)
  vm.runInContext(`
    stationHistory = [];
    latestScheduleRoster = null;
    renderOverview();
  `, ctx);
  const backToIncomplete = snapshot();

  return {{ beforeComplete, afterComplete, backToIncomplete }};
""")

    assert res["beforeComplete"]["setupBodyHidden"] is False
    assert res["beforeComplete"]["nextCycleHidden"] is True

    assert res["afterComplete"]["setupBodyHidden"] is True
    assert res["afterComplete"]["setupAriaExpanded"] == "false"
    assert res["afterComplete"]["opCardHidden"] is False
    assert res["afterComplete"]["nextCycleHidden"] is False

    assert res["backToIncomplete"]["setupBodyHidden"] is False
    assert res["backToIncomplete"]["setupAriaExpanded"] == "true"
    assert res["backToIncomplete"]["opCardHidden"] is True
    assert res["backToIncomplete"]["nextCycleHidden"] is True


def test_overview_perfil_usuario_somente_leitura_sem_botoes_edicao():
    res = _run_overview_harness("""
  vm.runInContext(`
    currentUser = { username: "leitor", role: "usuario" };
    stations = [{ id: 1, name: "Posto Central", code: "PC" }];
    adminUsers = [];
    currentStationId = 1;
    shifts = [
      { name: "Diurno", start_hhmm: "08:00", end_hhmm: "17:00", break_minutes: 60, min_staff: 1, regime: "5x2" },
    ];
    employees = [
      { id: "E1", name: "Ana", gender: "F", fixed_shift: "Diurno", work_regime: "5x2", absences: [] },
      { id: "E2", name: "Caio", gender: "M", fixed_shift: "Diurno", work_regime: "5x2", absences: [] },
    ];
    stationHistory = [{ id: 9, start_date: "2026-12-01", num_days: 30, created_by: "admin" }];
    latestScheduleRoster = { schedule_id: 9, start_date: "2026-12-01", end_date: "2026-12-30", consistency: { error_count: 0, warning_count: 0 } };
    ovSetupExpandedOverride = null;
    ovSetupLastCompleteState = null;
    renderOverview();
  `, ctx);
  return snapshot();
""")

    assert res["setupComplete"] is True
    assert res["setupBodyHidden"] is True
    assert res["nextCycleHidden"] is False
    assert "Gerar escala a partir de" not in res["nextCycleHtml"]
    assert "Ajustar turnos" not in res["checklistHtml"]


@pytest.mark.parametrize("role", ["admin", "gerente"])
def test_overview_posto_novo_zerado_passo_turnos_pendente_e_progresso_real(role):
    res = _run_overview_harness(f"""
  // Aguarda microtasks de boot inicial (fetch /api/me) antes de configurar o cenário
  await new Promise((r) => setTimeout(r, 10));
  let putCalls = 0;
  sandbox.fetch = async (url, opts = {{}}) => {{
    if (url === "/api/stations/1/config" && opts.method === "PUT") {{
      putCalls += 1;
      const body = JSON.parse(opts.body);
      return {{ ok: true, status: 200, json: async () => ({{ ok: true, saved: body }}) }};
    }}
    if (url === "/api/stations/1/config") {{
      const curShifts = vm.runInContext("shifts", ctx);
      const curEmps = vm.runInContext("employees", ctx);
      return {{
        ok: true,
        status: 200,
        json: async () => ({{
          shifts: curShifts,
          employees: curEmps,
          history: [],
          latest_schedule_roster: null,
        }}),
      }};
    }}
    if (url === "/api/stations" || url === "/api/users") {{
      return {{ ok: true, status: 200, json: async () => ([]) }};
    }}
    return {{ ok: true, status: 200, json: async () => ({{}}) }};
  }};

  vm.runInContext(`
    currentUser = {{ username: "{role}_user", role: "{role}" }};
    stations = [{{ id: 1, name: "Posto Novo Zero", code: "PNZ" }}];
    adminUsers = [];
    currentStationId = 1;
    shifts = [];
    persistedShifts = [];
    employees = [];
    stationHistory = [];
    latestScheduleRoster = null;
    teamDirty = false;
    ovSetupExpandedOverride = null;
    ovSetupLastCompleteState = null;
    renderOverview();
    goWizardStep(2);
  `, ctx);
  const initialZero = snapshot();

  // Usuário aplica o modelo sugerido no assistente (rascunho em memória, SEM gravar no banco)
  vm.runInContext(`
    confirmarRestaurarTurnosPadrao();
    renderOverview();
  `, ctx);
  const afterTemplateDraft = snapshot();
  const putCallsAfterTemplate = putCalls;

  // Usuário edita um turno sugerido e clica em Salvar (persiste no banco)
  await vm.runInContext(`
    shifts[0].name = "Manhã Editada";
    salvarCadastroPosto(true);
  `, ctx);
  const afterSaveShifts = snapshot();

  return {{ initialZero, afterTemplateDraft, putCallsAfterTemplate, afterSaveShifts, putCalls }};
""")

    z = res["initialZero"]
    assert z["setupComplete"] is False
    assert z["setupBodyHidden"] is False
    assert z["shiftsCount"] == 0
    assert z["persistedShiftsCount"] == 0
    # Com 0 turnos e 0 frentistas, apenas passo 1 (Posto cadastrado) está concluído
    if role == "admin":
        assert "1/5 concluídas" in z["setupBadgeText"]
    else:
        assert "1/4 concluídas" in z["setupBadgeText"]
    assert "Cadastre ao menos 1 turno" in z["checklistHtml"]
    assert "Cadastrar turnos" in z["checklistHtml"]
    assert "Nenhum turno cadastrado." in z["shiftsSummaryHtml"]
    assert "0 <span" in z["kpiGridHtml"]
    # Etapa 2 do wizard facilita cadastro rápido de turnos sem pré-gravar
    assert "Primeiro passo: defina os turnos do posto" in z["wizTeamStatusBannerHtml"]
    assert "Sugerir Turnos Padrão (Manhã + Tarde)" in z["wizTeamStatusBannerHtml"]
    assert "Nenhum turno cadastrado ainda" in z["wizShiftsContainerHtml"]

    # Após aplicar sugestão padrão (rascunho): NÃO grava no banco e passo 2 continua pendente
    d = res["afterTemplateDraft"]
    assert res["putCallsAfterTemplate"] == 0
    assert d["shiftsCount"] == 2
    assert d["persistedShiftsCount"] == 0
    assert d["teamDirty"] is True
    if role == "admin":
        assert "1/5 concluídas" in d["setupBadgeText"]
    else:
        assert "1/4 concluídas" in d["setupBadgeText"]
    assert "aguardando salvamento" in d["checklistHtml"]

    # Somente após salvar, o passo 2 é marcado como concluído
    s = res["afterSaveShifts"]
    assert res["putCalls"] == 1
    assert s["teamDirty"] is False
    assert s["persistedShiftsCount"] == 2
    if role == "admin":
        assert "2/5 concluídas" in s["setupBadgeText"]
    else:
        assert "2/4 concluídas" in s["setupBadgeText"]
    assert "Manhã Editada" in s["checklistHtml"]
    assert "Ajustar turnos" in s["checklistHtml"]


def test_wizard_e_equipe_com_zero_turnos_nao_quebram():
    res = _run_overview_harness("""
  vm.runInContext(`
    currentUser = { username: "admin_zero", role: "admin" };
    stations = [{ id: 1, name: "Posto Vazio", code: "PV" }];
    adminUsers = [];
    currentStationId = 1;
    shifts = [];
    persistedShifts = [];
    employees = [];
    stationHistory = [];
    latestScheduleRoster = null;
    teamDirty = false;
    docStart = document.getElementById("startDate");
    docStart.value = "2026-12-21";
    document.getElementById("numDays").value = "35";
    renderOverview();
    renderShifts();
    renderEmployees();
    renderWizardReview();
  `, ctx);

  const validationZero = vm.runInContext("validateTeamSetup(false)", ctx);
  const btnGenDisabledZero = doc.getElementById("btnGenerate").disabled;

  // Adicionar 1 frentista antes de cadastrar turnos não quebra e mantém Turno Variável
  vm.runInContext(`
    addEmployee();
    setEmployeeShiftMode(0, "fixed");
    renderEmployees();
  `, ctx);
  const empFixedAfterZero = vm.runInContext("employees[0].fixed_shift", ctx);

  // Adicionar 1º turno manual cria horário diurno (06:00-14:00) em vez de madrugada
  vm.runInContext("addShift();", ctx);
  const firstManualShift = vm.runInContext("shifts[0]", ctx);

  return {
    validationErrors: validationZero.errors,
    btnGenDisabledZero,
    empFixedAfterZero,
    firstManualShift,
  };
""")

    assert any("ao menos 1 turno" in e for e in res["validationErrors"])
    assert any("ao menos 1 frentista" in e for e in res["validationErrors"])
    assert res["btnGenDisabledZero"] is True
    assert res["empFixedAfterZero"] is None
    assert res["firstManualShift"]["name"] == "Turno 1"
    assert res["firstManualShift"]["start_hhmm"] == "06:00"
    assert res["firstManualShift"]["end_hhmm"] == "14:00"

