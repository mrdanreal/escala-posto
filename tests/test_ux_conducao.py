"""Testes da condução do usuário leigo: "Próximo passo" fixo, feriados nacionais pré-marcados
e linguagem simples (jargão jurídico/técnico recolhido em <details>)."""

import importlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = REPO_ROOT / "static" / "app.js"


def _run(script_body: str) -> dict:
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
      if (force === undefined) { if (set.has(c)) { set.delete(c); return false; } set.add(c); return true; }
      if (force) set.add(c); else set.delete(c);
      return !!force;
    },
    contains(c) { return set.has(c); },
  };
}

function makeElement(id, initialClasses = []) {
  const attrs = {};
  return {
    id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false,
    className: initialClasses.join(" "),
    classList: makeClassList(initialClasses),
    dataset: {}, style: {},
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k] ?? null; },
    querySelector() { return makeElement("child"); },
    querySelectorAll() { return []; },
    appendChild() {}, remove() {}, addEventListener() {},
  };
}

const elements = {};
for (const id of ["ovOperationalCard", "ovNextCycleCard", "nextActionBar", "loginView", "appShell", "genericModal"]) {
  elements[id] = makeElement(id, ["hidden"]);
}
const doc = {
  documentElement: { classList: makeClassList() },
  getElementById(id) { if (!elements[id]) elements[id] = makeElement(id); return elements[id]; },
  createElement(tag) { return makeElement(tag); },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
};

const store = new Map();
const sandbox = {
  console, document: doc,
  window: { innerWidth: 1366, innerHeight: 768, location: { origin: "http://localhost:8000" } },
  location: { hash: "", search: "", pathname: "/app", reload() {} },
  localStorage: {
    getItem(k) { return store.has(k) ? store.get(k) : null; },
    setItem(k, v) { store.set(k, String(v)); },
    removeItem(k) { store.delete(k); },
  },
  fetch: async () => ({ ok: false, status: 401, json: async () => ({}) }),
  setTimeout, clearTimeout, Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};
sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx, { filename: "static/app.js" });
const run = (src) => vm.runInContext(src, ctx);

(async function scenario() {
  await new Promise((r) => setTimeout(r, 5));
""" + script_body + r"""
})().then((result) => {
  process.stdout.write(JSON.stringify(result), () => process.exit(0));
}).catch((err) => { console.error(err); process.exit(1); });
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


BASE_STATION = """
  run(`
    currentUser = { username: "ger", role: "gerente" };
    stations = [{ id: 1, name: "Posto Central", code: "PC" }];
    adminUsers = [];
    currentStationId = 1;
    teamDirty = false;
    latestScheduleRoster = null;
  `);
"""


def test_proximo_passo_segue_a_jornada_real_do_posto():
    res = _run(
        BASE_STATION
        + """
  const keys = {};
  const step = (label) => { const na = run("computeNextAction()"); keys[label] = na && { key: na.key, step: na.step, label: na.label, action: na.action }; };

  run(`shifts = []; persistedShifts = []; employees = []; stationHistory = []; crewAccessSummary = null;`);
  step("semTurnos");

  run(`
    shifts = [{ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:20", break_minutes: 60, min_staff: 2, regime: "5x2" }];
    persistedShifts = shifts;
  `);
  step("semEquipe");

  run(`employees = ["Ana","Bia","Caio","Davi"].map((n, i) => ({ id: "E" + i, name: n, gender: i < 2 ? "F" : "M", fixed_shift: null, work_regime: "5x2", absences: [] }));`);
  step("semEscala");

  run(`stationHistory = [{ id: 5, start_date: toISODateLocal(new Date()), num_days: 35, status: "draft" }];`);
  step("rascunho");

  run(`
    stationHistory[0].status = "published";
    crewAccessSummary = { pending_requests: 0, employees: [
      { employee_id: "E0", name: "Ana", has_link: true, pending_acknowledgements: 0 },
      { employee_id: "E1", name: "Bia", has_link: false, pending_acknowledgements: 1 },
    ] };
  `);
  step("semLinks");

  run(`crewAccessSummary.employees[1].has_link = true; crewAccessSummary.pending_requests = 2;`);
  step("pedidos");

  run(`crewAccessSummary.pending_requests = 0;`);
  step("ciencia");

  run(`crewAccessSummary.employees[1].pending_acknowledgements = 0;`);
  step("emDia");

  run(`stationHistory[0].start_date = addDaysISO(toISODateLocal(new Date()), -30);`);
  step("perto do fim");

  run(`currentUser = { username: "leitor", role: "usuario" };`);
  step("somenteLeitura");

  return keys;
"""
    )
    assert res["semTurnos"]["key"] == "shifts" and res["semTurnos"]["step"] == 1
    assert res["semEquipe"]["key"] == "team"
    assert res["semEscala"]["key"] == "generate"
    assert res["semEscala"]["action"] == "abrirWizardNovaEscala('fresh')"
    # Rascunho NÃO é tratado como escala pronta: o próximo passo é publicar
    assert res["rascunho"]["key"] == "publish"
    assert res["rascunho"]["action"] == "irParaPublicarEscala(5)"
    assert res["semLinks"]["key"] == "links"
    assert res["semLinks"]["action"] == "abrirModalAppEquipe()"
    assert res["pedidos"]["key"] == "requests"
    assert res["ciencia"]["key"] == "acks"
    assert res["emDia"]["key"] == "next" and res["emDia"]["step"] == 6
    assert res["perto do fim"]["key"] == "next"
    assert res["perto do fim"]["action"] == "abrirWizardNovaEscala('continue')"
    assert res["somenteLeitura"] is None


def test_proximo_passo_titulos_em_linguagem_simples():
    res = _run(
        BASE_STATION
        + """
  run(`
    shifts = [{ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:20", break_minutes: 60, min_staff: 1, regime: "5x2" }];
    persistedShifts = shifts;
    employees = [{ id: "E1", name: "Ana", gender: "F", work_regime: "5x2", absences: [] }, { id: "E2", name: "Caio", gender: "M", work_regime: "5x2", absences: [] }];
    stationHistory = [{ id: 5, start_date: "2026-12-21", num_days: 35, status: "draft" }];
    renderNextActionBar("overview");
  `);
  return { html: elements.nextActionBar.innerHTML, title: run("computeNextAction().title"), key: elements.nextActionBar.dataset.nextAction };
"""
    )
    assert res["key"] == "publish"
    assert "Publique a escala para a equipe ver" == res["title"]
    assert "Próximo passo · 4 de 6" in res["html"]
    assert "SHA" not in res["html"]


def test_inicio_rascunho_nao_conta_como_publicado():
    res = _run(
        BASE_STATION
        + """
  run(`
    shifts = [{ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:20", break_minutes: 60, min_staff: 1, regime: "5x2" }];
    persistedShifts = shifts;
    employees = [{ id: "E1", name: "Ana", gender: "F", work_regime: "5x2", absences: [] }, { id: "E2", name: "Caio", gender: "M", work_regime: "5x2", absences: [] }];
    stationHistory = [{ id: 7, start_date: "2026-12-01", num_days: 31, status: "draft" }];
    latestScheduleRoster = { schedule_id: 7, start_date: "2026-12-01", end_date: "2026-12-31", consistency: { error_count: 0, warning_count: 0 } };
    renderOverview();
  `);
  const draft = {
    badge: elements.ovProgressBadge.textContent,
    checklist: elements.ovChecklist.innerHTML,
    status: elements.ovStatusText.innerHTML + elements.ovStatusText.textContent,
    hero: elements.ovHeroActions.innerHTML,
    op: elements.ovOperationalCard.innerHTML,
  };
  run(`stationHistory[0].status = "published"; renderOverview();`);
  const published = {
    badge: elements.ovProgressBadge.textContent,
    checklist: elements.ovChecklist.innerHTML,
    op: elements.ovOperationalCard.innerHTML,
  };
  return { draft, published };
"""
    )
    d, p = res["draft"], res["published"]
    assert "Falta publicar (3/4)" in d["badge"]
    assert "Setup concluído" not in d["badge"]
    assert "Publicar agora" in d["checklist"]
    assert "rascunho" in d["status"]
    assert "Rascunho — equipe ainda não vê" in d["op"]
    # Início não compete com o "Próximo passo": nenhum CTA primário no topo do Início
    assert "Nova Escala" not in d["hero"]
    assert "Iniciar" not in d["hero"]

    assert "Setup concluído (4/4)" in p["badge"]
    assert "Publicar agora" not in p["checklist"]
    assert "Publicada" in p["op"]


PERIOD_SETUP = """
  run(`
    shifts = [{ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:20", break_minutes: 60, min_staff: 1, regime: "5x2" }];
    persistedShifts = shifts;
    employees = [{ id: "E1", name: "Ana", gender: "F", work_regime: "5x2", absences: [] }, { id: "E2", name: "Caio", gender: "M", work_regime: "5x2", absences: [] }];
    stationHistory = [];
    selectedHolidays = new Map();
    document.getElementById("preferLunchBackup").checked = true;
    document.getElementById("prevent24hOvertime").checked = true;
  `);
"""


def test_feriados_nacionais_pre_marcados_e_desmarcacao_respeitada():
    res = _run(
        BASE_STATION
        + PERIOD_SETUP
        + """
  run(`document.getElementById("startDate").value = "2026-12-21"; document.getElementById("numDays").value = "35";`);
  const added = run("preMarcarFeriadosNacionais()");
  const marked = run("Array.from(selectedHolidays.keys())");
  const names = run("Array.from(selectedHolidays.values()).map((v) => v.name || v)");

  run(`renderWizardReview();`);
  const reviewOk = elements.wizReadinessAlerts.innerHTML;

  // Gerente desmarca o Natal: pré-marcação seguinte respeita a escolha e a revisão alerta
  run(`selectedHolidays.delete("2026-12-25"); setHolidayDismissed("2026-12-25", true);`);
  const addedAgain = run("preMarcarFeriadosNacionais()");
  run(`renderWizardReview();`);
  const reviewMissing = elements.wizReadinessAlerts.innerHTML;

  // "Marcar feriados nacionais" na revisão remarca e limpa a desmarcação
  await run("sugerirFeriadosPeriodo(false)");
  const afterRemark = run("selectedHolidays.has('2026-12-25')");
  const dismissedAfter = run("Array.from(getDismissedHolidaySet())");

  // Feriado móvel (Sexta-Feira Santa 2027 = 26/03) e Corpus Christi apenas sugerido
  run(`selectedHolidays = new Map(); document.getElementById("startDate").value = "2027-03-15"; document.getElementById("numDays").value = "30";`);
  run("preMarcarFeriadosNacionais()");
  const easterMarked = run("Array.from(selectedHolidays.keys())");
  run(`selectedHolidays = new Map(); document.getElementById("startDate").value = "2027-05-10"; document.getElementById("numDays").value = "30";`);
  run("preMarcarFeriadosNacionais()");
  const ccMarked = run("Array.from(selectedHolidays.keys())");
  run(`renderWizardReview();`);
  const reviewCorpus = elements.wizReadinessAlerts.innerHTML;

  run(`selectedHolidays = new Map(); document.getElementById("startDate").value = "2027-07-01"; document.getElementById("numDays").value = "30";`);
  run(`renderWizardReview();`);
  const reviewNone = elements.wizReadinessAlerts.innerHTML;

  return { added, marked, names, reviewOk, addedAgain, reviewMissing, afterRemark, dismissedAfter, easterMarked, ccMarked, reviewCorpus, reviewNone };
"""
    )
    assert sorted(res["marked"]) == ["2026-12-25", "2027-01-01"]
    assert "Natal" in res["names"] and "Confraternização Universal" in res["names"]
    assert "reviewHolidaysPanel" in res["reviewOk"]
    assert "25/12/2026" in res["reviewOk"] and "Natal" in res["reviewOk"]
    assert "reviewHolidayMissingAlert" not in res["reviewOk"]

    assert res["addedAgain"] == []
    assert "reviewHolidayMissingAlert" in res["reviewMissing"]
    assert "Natal (25/12/2026)" in res["reviewMissing"]
    assert "Marcar feriados nacionais" in res["reviewMissing"]

    assert res["afterRemark"] is True
    assert "2026-12-25" not in res["dismissedAfter"]

    assert res["easterMarked"] == ["2027-03-26"]
    assert res["ccMarked"] == []
    assert "Corpus Christi (27/05/2027)" in res["reviewCorpus"]
    assert "só é feriado em algumas cidades" in res["reviewCorpus"]
    assert "reviewHolidayMissingAlert" not in res["reviewCorpus"]

    assert "Nenhum feriado nacional neste período" in res["reviewNone"]


def test_revisao_e_regras_em_linguagem_simples_com_padrao_recomendado():
    res = _run(
        BASE_STATION
        + PERIOD_SETUP
        + """
  run(`document.getElementById("startDate").value = "2026-12-21"; document.getElementById("numDays").value = "35";`);
  run(`renderWizardReview();`);
  const summaryDefault = elements.wizReviewSummary.innerHTML;
  run(`document.getElementById("allow30Break").checked = true; renderWizardReview();`);
  const summaryChanged = elements.wizReviewSummary.innerHTML;
  run(`aplicarRegrasRecomendadas();`);
  const backToDefault = run("isRulesAtRecommendedDefaults()");
  const allow30 = run('document.getElementById("allow30Break").checked');
  return { summaryDefault, summaryChanged, backToDefault, allow30 };
"""
    )
    s = res["summaryDefault"]
    assert "Limite por semana" in s
    assert "Regras no padrão recomendado" in s
    assert "Feriado trabalhado (5x2)" in s
    for jargon in ("EC 141", "Teto 5x2", "Apurar p/ dobro", "Virada automática", "(1x1)"):
        assert jargon not in s, jargon
    assert "Regras alteradas do padrão recomendado" in res["summaryChanged"]
    assert res["backToDefault"] is True
    assert res["allow30"] is False


def test_html_principal_sem_jargao_e_com_base_legal_recolhida(tmp_path, monkeypatch):
    monkeypatch.setenv("ESCALA_DB_PATH", str(tmp_path / "ux.db"))
    monkeypatch.setenv("ESCALA_SECRET_KEY", "test-secret-ux")
    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    client = TestClient(main.app)
    html = client.get("/app").text
    js = client.get("/static/app.js").text

    # Botões principais em linguagem simples
    assert "Publicar para a equipe" in html
    assert "Reabrir para edição" in html
    assert "Publicar &amp; Congelar" not in html
    assert "Publicar & Assinar SHA-256" not in js
    assert "Publicar &amp; Assinar" not in js

    # Jargão fora da camada principal (cabeçalhos de tabela, títulos de cards de regra)
    for jargon in ("Dom. ant.", ">Virada</th>", "Pool 5x2", "Virada Consecutiva Disponível", "CLT 5x2, CCT e almoço"):
        assert jargon not in html, jargon
    assert "Pool 5x2" not in js and "Pool 12x36" not in js
    assert "CP-SAT" not in js
    # Colunas transitórias removidas do cadastro permanente da equipe e substituídas pelo bloco condicional na Etapa 2
    assert ">Domingos seguidos</th>" not in html
    assert ">Dias seguidos</th>" not in html
    assert 'id="wizContinuitySection"' in html
    assert "Continuidade da escala anterior" in html

    # Padrão recomendado explícito na etapa de regras + base legal em <details>
    assert 'id="wizRecommendedBanner"' in html
    assert "aplicarRegrasRecomendadas()" in html
    assert html.count("Recomendado: ligado") == 2
    assert html.count("Recomendado: desligado") == 3
    assert html.count('class="legal-details') >= 6
    step4 = html[html.index('id="wizardStep-4"') : html.index('id="wizardStep-5"')]
    # Súmula/OJ/CCT só aparecem dentro de <details> nos cards de regra 5x2
    rules_grid = step4[step4.index('id="card-prevent24hOvertime"') :]
    visible = rules_grid
    while "<details" in visible:
        a = visible.index("<details")
        b = visible.index("</details>", a) + len("</details>")
        visible = visible[:a] + visible[b:]
    for jargon in ("Súmula", "OJ 360", "CCT", "SHA-256"):
        assert jargon not in visible, jargon

    # Etapa de feriados avisa que nacionais já vêm marcados
    assert "Os feriados nacionais do período já vêm marcados." in html


def test_app_da_equipe_mobile_sem_zoom_ios_e_alvos_de_toque():
    html = (REPO_ROOT / "static" / "crew.html").read_text(encoding="utf-8")
    js = (REPO_ROOT / "static" / "crew.js").read_text(encoding="utf-8")
    css = (REPO_ROOT / "static" / "styles.css").read_text(encoding="utf-8")

    # Sem "comfortable-ui", a regra de telas compactas reduz a fonte raiz para 13px no celular
    assert '<html lang="pt-BR" class="comfortable-ui">' in html
    assert "min-h-dvh" in html
    assert ".crew-page .crew-tab" in css and "min-height: 44px" in css
    assert ".crew-page input" in css and "font-size: 16px" in css

    for field in ("reqStart", "reqEnd", "reqType", "reqNote"):
        tag = js[js.index(f'id="{field}"') :]
        tag = tag[: tag.index(">")]
        assert "text-base" in tag, field
    # Datas do pedido começam vazias (antes vinham com "amanhã", que levava a pedidos errados)
    assert "addDays(d.today, 1)" not in js
    assert "Escolha a data em “De”." in js


def test_fluxo_condicional_virada_externa_etapa1_etapa2_e_etapa5():
    out = _run(
        BASE_STATION
        + r"""
        return run(`(() => {
        document.getElementById("startDate").value = "2027-01-06"; // Quarta-feira (semana ISO parcial: seg 04, ter 05)
        document.getElementById("numDays").value = "35";
        shifts = [
          normalizeShiftObj({ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:00", break_minutes: 60, min_staff: 2, regime: "5x2" }),
          normalizeShiftObj({ name: "Tarde", start_hhmm: "14:00", end_hhmm: "22:00", break_minutes: 60, min_staff: 2, regime: "5x2" }),
          normalizeShiftObj({ name: "Dia 12x36", start_hhmm: "07:00", end_hhmm: "19:00", break_minutes: 60, min_staff: 1, regime: "12x36" }),
          normalizeShiftObj({ name: "Noite 12x36", start_hhmm: "19:00", end_hhmm: "31:00", break_minutes: 60, min_staff: 1, regime: "12x36" }),
        ];
        employees = [
          { id: "E1", name: "Carlos", gender: "M", work_regime: "5x2", fixed_shift: "Manhã", prev_sundays_streak: 0, prev_consecutive_days: 0, prev_last_shift_end_offset_min: null, absences: [] },
          { id: "E2", name: "Ana", gender: "F", work_regime: "5x2", fixed_shift: null, prev_sundays_streak: 0, prev_consecutive_days: 0, prev_last_shift_end_offset_min: null, absences: [] },
          { id: "E3", name: "Marcos", gender: "M", work_regime: "12x36", fixed_shift: null, prev_sundays_streak: 0, prev_consecutive_days: 0, prev_last_shift_end_offset_min: null, absences: [] },
          { id: "E4", name: "Julia", gender: "F", work_regime: "12x36", fixed_shift: "Noite 12x36", prev_sundays_streak: 0, prev_consecutive_days: 0, prev_last_shift_end_offset_min: null, absences: [] },
        ];

        // 1. Sem escala anterior -> modo padrão "none" oculta o bloco da Etapa 2
        lastCarryoverData = { found: false, carryover: {} };
        setCarryoverMode("none");
        const step1NoneHtml = document.getElementById("carryoverStatusBox").innerHTML;
        const hiddenWhenNone = document.getElementById("wizContinuitySection").classList.contains("hidden");
        renderWizardReview();
        const revNoneHtml = document.getElementById("wizReviewSummary").innerHTML;

        // 2. Escolher "Já existe uma escala rodando" abre o bloco condicional na Etapa 2
        setCarryoverMode("external");
        const visibleWhenExternal = !document.getElementById("wizContinuitySection").classList.contains("hidden");
        const step2Html = document.getElementById("wizContinuityBody").innerHTML;

        // 3. Em quarta 06/01, últimos 6 dias são: Qui 31/12(0), Sex 01/01(1), Sáb 02/01(2), Dom 03/01(3), Seg 04/01(4), Ter 05/01(5)
        // Carlos (M, 5x2): marca penúltimo dom (27/12) + último dom (03/01) + seg 04 + ter 05
        toggleExternalSun("E1", 2);
        toggleExternalSun("E1", 1);
        const carlosSyncedDay3 = externalHistoryByEmp["E1"].prevDays[3];
        toggleExternalPrevDay("E1", 4);
        toggleExternalPrevDay("E1", 5);

        // Ana (F, 5x2, Variável): marca chip do Dom 03/01 (idx 3) + Ter 05/01 (idx 5) e turno Tarde
        toggleExternalPrevDay("E2", 3);
        const anaSyncedSun1 = externalHistoryByEmp["E2"].sun1;
        toggleExternalPrevDay("E2", 5);
        setExternalLastShift5x2("E2", "Tarde");

        // Marcos (M, 12x36, Variável): trabalhou anteontem (day=2) em Noite 12x36 (19:00-31:00 -> offset -2880+1860 = -1020)
        setExternalLast12x36("E3", 2, "Noite 12x36");

        // Julia (F, 12x36, fixa Noite 12x36): trabalhou Dom 03/01 e ontem (day=1)
        toggleExternalSun("E4", 1);
        setExternalLast12x36("E4", 1, null);

        renderWizardReview();
        const revExtHtml = document.getElementById("wizReviewSummary").innerHTML;
        const feasWarnings = validateCarryoverFeasibility();
        const e1 = { ...employees.find((e) => e.id === "E1") };
        const e2 = { ...employees.find((e) => e.id === "E2") };
        const e3 = { ...employees.find((e) => e.id === "E3") };
        const e4 = { ...employees.find((e) => e.id === "E4") };

        // 4. Modo automático (carryover.found = true) com draft exibe aviso e estado próprio na Etapa 5
        lastCarryoverData = {
          found: true,
          source_schedule_id: 99,
          source_status: "draft",
          source_end_date: "2027-01-05",
          carryover: {
            E1: { prev_sundays_streak: 1, prev_consecutive_days: 2, prev_last_shift_end_offset_min: -600, prev_iso_week_days_worked: 2, prev_iso_week_units_worked: 6720 },
          },
        };
        carryoverMode = "auto";
        carryoverAutoAdjusted = false;
        renderCarryoverStep1Panel();
        const step1AutoHtml = document.getElementById("carryoverStatusBox").innerHTML;
        renderWizardReview();
        const revAutoHtml = document.getElementById("wizReviewSummary").innerHTML;

        return {
          step1NoneHtml,
          hiddenWhenNone,
          revNoneHtml,
          visibleWhenExternal,
          step2Html,
          carlosSyncedDay3,
          anaSyncedSun1,
          e1,
          e2,
          e3,
          e4,
          revExtHtml,
          feasWarnings,
          step1AutoHtml,
          revAutoHtml,
        };
        })()`);
        """
    )

    assert "Começar do zero" in out["step1NoneHtml"]
    assert "Já existe uma escala rodando antes de 06/01/2027" in out["step1NoneHtml"]
    assert out["hiddenWhenNone"] is True
    assert "Começando do zero" in out["revNoneHtml"]

    assert out["visibleWhenExternal"] is True
    assert "Dom 27/12" in out["step2Html"]  # penúltimo domingo (para homens 5x2)
    assert "Dom 03/01" in out["step2Html"]  # último domingo
    assert "Não se aplica (12x36 masc.)" in out["step2Html"]  # homem 12x36 sem coluna de domingo

    # Sincronização bidirecional entre checkbox do último domingo e chip dos últimos 6 dias
    assert out["carlosSyncedDay3"] is True
    assert out["anaSyncedSun1"] is True

    # Valores derivados automaticamente
    assert out["e1"]["prev_sundays_streak"] == 2
    assert out["e1"]["prev_consecutive_days"] == 3  # dom 03, seg 04, ter 05
    assert out["e1"]["prev_iso_week_days_worked"] == 2  # seg 04, ter 05
    assert out["e1"]["prev_iso_week_units_worked"] > 0

    assert out["e2"]["prev_sundays_streak"] == 1
    assert out["e2"]["prev_consecutive_days"] == 1  # ter 05 (seg 04 folgou)
    assert out["e2"]["prev_last_shift_end_offset_min"] == -1440 + 22 * 60  # Tarde 14:00-22:00 ontem -> -120
    assert out["e2"]["prev_iso_week_days_worked"] == 1

    # 12x36 noturno anteontem (day=2): consec=0, offset=-2880+1860=-1020
    assert out["e3"]["prev_sundays_streak"] == 0
    assert out["e3"]["prev_consecutive_days"] == 0
    assert out["e3"]["prev_last_shift_end_offset_min"] == -1020

    # Mulher 12x36 com Dom 03/01 e plantão ontem
    assert out["e4"]["prev_sundays_streak"] == 1
    assert out["e4"]["prev_consecutive_days"] == 1
    assert out["e4"]["prev_last_shift_end_offset_min"] == -1440 + 31 * 60  # +420

    # Validação preventiva disparou pois Manhã exige 2 no 1º domingo mas Carlos(2) e Ana(1) estão bloqueados no 1º domingo
    assert any("1º domingo" in w and "Manhã" in w for w in out["feasWarnings"])

    # Etapa 5 diferencia os 3 estados e Etapa 1 avisa quando carryover vem de draft
    assert "Continua de escala externa informada" in out["revExtHtml"]
    assert "rascunho ainda não publicado" in out["step1AutoHtml"]
    assert "Revisar ou ajustar na Etapa 2" in out["step1AutoHtml"]
    assert "Continua da escala encerrada em 05/01/2027" in out["revAutoHtml"]



def test_continuidade_tem_lembrete_legenda_de_cores_e_base_legal_recolhida():
    html = (REPO_ROOT / "static" / "index.html").read_text(encoding="utf-8")
    js = APP_JS_PATH.read_text(encoding="utf-8")
    section = html[html.index('id="wizContinuitySection"') : html.index('id="wizContinuityBody"')]

    assert 'id="wizContinuityGuide"' in section
    assert (
        "marque, para cada frentista, os últimos domingos e dias trabalhados antes do início desta nova escala. "
        "Isso garante descanso semanal e domingos de folga corretos na virada." in section
    )
    assert 'id="wizContinuityTip5x2"' in section and "Últimos 6 dias" in section
    assert 'id="wizContinuityTip12x36"' in section and "último plantão" in section

    # Legenda: cada cor usada nos chips/cartões do quadro tem rótulo em linguagem simples
    for color, label in (
        ("bg-teal-700", "Dia trabalhado"),
        ("bg-amber-500", "Domingo trabalhado"),
        ("bg-slate-50", "Folga (não trabalhou)"),
        ("bg-amber-50", "Domingo de folga"),
        ("ring-teal-400", "mesma semana do 1º dia da escala"),
        ("border-indigo-300", "frentista 12x36"),
        ("bg-amber-100", "trabalhou naquele domingo"),
    ):
        assert color in section and label in section, label
    for cls in ("bg-teal-700 text-white", "bg-amber-500 text-white", "ring-2 ring-teal-400", "border-2 border-indigo-300"):
        assert cls in js, cls

    # Base legal só dentro de <details>
    visible = section
    while "<details" in visible:
        a = visible.index("<details")
        b = visible.index("</details>", a) + len("</details>")
        visible = visible[:a] + visible[b:]
    for jargon in ("CLT", "Súmula", "Art."):
        assert jargon not in visible, jargon
    assert "Art. 59-A" in section


def test_continuidade_legenda_mostra_so_regimes_presentes():
    out = _run(
        BASE_STATION
        + r"""
        return run(`(() => {
        document.getElementById("startDate").value = "2027-01-06";
        document.getElementById("numDays").value = "35";
        shifts = [normalizeShiftObj({ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:00", break_minutes: 60, min_staff: 1, regime: "5x2" })];
        employees = [{ id: "E1", name: "Carlos", gender: "M", work_regime: "5x2", fixed_shift: null, absences: [] }];
        lastCarryoverData = { found: false, carryover: {} };
        setCarryoverMode("external");
        const hidden = (id) => document.getElementById(id).classList.contains("hidden");
        const only5 = [hidden("wizContinuityLegend5x2"), hidden("wizContinuityLegend12x36"), hidden("wizContinuityTip12x36")];
        employees.push({ id: "E2", name: "Julia", gender: "F", work_regime: "12x36", fixed_shift: null, absences: [] });
        renderExternalContinuityPanel();
        const mixed = [hidden("wizContinuityLegend5x2"), hidden("wizContinuityLegend12x36"), hidden("wizContinuityTip12x36")];
        return { only5, mixed };
        })()`);
        """
    )
    assert out["only5"] == [False, True, True]
    assert out["mixed"] == [False, False, False]


def test_ui_min_staff_zero_preserva_tela_padrao_e_exibe_indicacao_sutil_apenas_com_zero():
    out = _run(
        BASE_STATION
        + r"""
        return run(`(() => {
        // 1) Normalização preserva 0 sem coerção || 1
        const sStd = normalizeShiftObj({ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:20", break_minutes: 60, min_staff: 2, regime: "5x2" });
        const sZero = normalizeShiftObj({ name: "Comercial", start_hhmm: "08:00", end_hhmm: "17:00", break_minutes: 60, min_staff: 2, desired_staff: 3, min_staff_by_weekday: { dom: 0 }, regime: "5x2" });
        const sAllZero = normalizeShiftObj({ name: "Zerado", start_hhmm: "08:00", end_hhmm: "17:00", break_minutes: 60, min_staff: 0, regime: "5x2" });

        const domMin = getShiftMinForWeekday(sZero, "dom");
        const domDes = getShiftDesiredForWeekday(sZero, "dom");
        const segDes = getShiftDesiredForWeekday(sZero, "seg");

        // 2) Validação aceita dom=0 e rejeita turno zerado nos 7 dias
        shifts = [sZero];
        employees = [{ id: "E1", name: "Ana", gender: "F", work_regime: "5x2", fixed_shift: "Comercial", absences: [] }];
        const errValid = validateTeamSetup().errors;
        shifts = [sAllZero];
        const errAllZero = validateTeamSetup().errors;

        // 3) Capacidade: turnos separados (seg-sex vs sáb-dom) não disparam falso alerta de >4 turnos simultâneos
        shifts = [
          normalizeShiftObj({ name: "S1", start_hhmm: "06:00", end_hhmm: "14:00", break_minutes: 60, min_staff: 1, min_staff_by_weekday: { sab: 0, dom: 0 } }),
          normalizeShiftObj({ name: "S2", start_hhmm: "14:00", end_hhmm: "22:00", break_minutes: 60, min_staff: 1, min_staff_by_weekday: { sab: 0, dom: 0 } }),
          normalizeShiftObj({ name: "S3", start_hhmm: "22:00", end_hhmm: "06:00", break_minutes: 60, min_staff: 1, min_staff_by_weekday: { sab: 0, dom: 0 } }),
          normalizeShiftObj({ name: "FDS1", start_hhmm: "08:00", end_hhmm: "16:00", break_minutes: 60, min_staff: 0, min_staff_by_weekday: { sab: 1, dom: 1 } }),
          normalizeShiftObj({ name: "FDS2", start_hhmm: "16:00", end_hhmm: "00:00", break_minutes: 60, min_staff: 0, min_staff_by_weekday: { sab: 1, dom: 1 } }),
        ];
        const capSplit = computeTeamCapacityAnalysis();

        // 4) Interface padrão (min >= 1) permanece visualmente idêntica (sem textos/banners extras de 0)
        expandedShiftCapacitySet.clear();
        shifts = [sStd];
        const htmlStdCollapsed = buildShiftCardsHtml();
        expandedShiftCapacitySet.add(0);
        const htmlStdExpanded = buildShiftCardsHtml();

        // 5) Quando algum dia está em 0, aparece apenas indicação visual sutil
        shifts = [sZero];
        const htmlZeroExpanded = buildShiftCardsHtml();
        const summaryStd = formatShiftCapacitySummary(sStd);
        const summaryZero = formatShiftCapacitySummary(sZero);

        return {
          domMin, domDes, segDes,
          errValid, errAllZero,
          capSplitDaily: capSplit.totalDailyStaff,
          capSplitAnomaly: capSplit.isHighDemandAnomaly,
          htmlStdCollapsed, htmlStdExpanded, htmlZeroExpanded,
          summaryStd, summaryZero,
        };
        })()`);
        """
    )
    assert out["domMin"] == 0
    assert out["domDes"] == 0
    assert out["segDes"] == 3
    assert out["errValid"] == []
    assert any("mínimo 1" in e for e in out["errAllZero"])
    assert out["capSplitDaily"] == 3
    assert out["capSplitAnomaly"] is False

    # Posto padrão: nenhuma menção a "Sem op" nem classe tracejada de dia 0
    assert "Sem op" not in out["htmlStdCollapsed"]
    assert "Sem op" not in out["htmlStdExpanded"]
    assert "border-dashed" not in out["htmlStdExpanded"]
    assert 'min="0"' in out["htmlStdExpanded"]
    assert "Sem op" not in out["summaryStd"]

    # Turno com dom=0: indicação visual sutil apenas quando efetivamente zerado
    assert "Sem operação neste turno: <strong>Dom</strong>" in out["htmlZeroExpanded"]
    assert "border-dashed" in out["htmlZeroExpanded"]
    assert "Sem op.: Dom" in out["summaryZero"]
    # Ações da grade semanal usam delegação data-* (sem handlers inline novos)
    assert 'data-change-action="shift-weekday-min"' in out["htmlZeroExpanded"]
    assert 'data-change-action="shift-weekday-desired"' in out["htmlZeroExpanded"]
    assert 'data-click-action="shift-reinf-preset"' in out["htmlZeroExpanded"]
    assert "onchange=\"updateShiftWeekday" not in out["htmlZeroExpanded"]
    assert "onclick=\"applyShiftReinforcementPreset" not in out["htmlZeroExpanded"]
