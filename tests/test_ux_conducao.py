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
    assert "Domingos seguidos" in html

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
