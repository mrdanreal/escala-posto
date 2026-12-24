let currentUser = null;
let stations = [];
let adminUsers = [];
let currentStationId = null;
let shifts = [];
let persistedShifts = null;
let employees = [];
let stationHistory = [];
let latestScheduleRoster = null;
let lastResult = null;
let activeScheduleId = null;
let editingAbsenceEmpIdx = null;
let currentView = "overview";
let currentWizardStep = 1;
let currentScheduleSubtab = "matrix";
let teamDirty = false;
let lastCarryoverData = null;
let carryoverMode = "none"; // "auto" | "external" | "none"
let carryoverAutoAdjusted = false;
let showCarryoverEditorInStep2 = false;
let externalHistoryByEmp = {};

let manualEditMode = false;
let manualDraftDays = null;
let manualPreviewResult = null;
let consistencyPanelOpen = false;
let manualValidateTimer = null;
let ovSetupExpandedOverride = null;
let ovSetupLastCompleteState = null;
let crewAccessSummary = null;

let selectedHolidays = new Map();
let calYear = 2026;
let calMonth = 11;

const WEEKDAY_SPECS = [
  { key: "seg", label: "Seg" },
  { key: "ter", label: "Ter" },
  { key: "qua", label: "Qua" },
  { key: "qui", label: "Qui" },
  { key: "sex", label: "Sex" },
  { key: "sab", label: "Sáb" },
  { key: "dom", label: "Dom" },
];
const expandedShiftCapacitySet = new Set();
let rolesModeEnabled = false;
let unitTypeSaving = false;

const UNIT_TYPE_LABELS = {
  posto_pista: "Posto de Combustível (Pista)",
  conveniencia: "Loja de Conveniência",
  comercio: "Comércio em geral",
};
const UNIT_TYPE_SHORT_LABELS = {
  posto_pista: "Posto",
  conveniencia: "Conveniência",
  comercio: "Comércio",
};
const DEFAULT_ROLE_SUGGESTIONS = ["Caixa", "Atendente", "Cozinha", "Reposição", "Frentista"];

function getCurrentStationUnitType() {
  const st = (stations || []).find((s) => s.id === currentStationId);
  return st?.unit_type || "posto_pista";
}

function isNonPostoUnitType(unitType = getCurrentStationUnitType()) {
  return unitType === "conveniencia" || unitType === "comercio";
}

function getUnitCopy(unitType = getCurrentStationUnitType()) {
  if (unitType === "conveniencia") {
    return {
      unitType: "conveniencia",
      shiftsCardTitle: "Turnos da Loja",
      teamCardTitle: "Colaboradores",
      addMemberLabel: "+ Colaborador",
      memberSingular: "colaborador",
      memberCapitalSingular: "Colaborador",
      memberPlural: "colaboradores",
      memberCapitalPlural: "Colaboradores",
      memberCountUnit: "colaborador(es)",
      unitSingular: "loja",
      unitArticleSingular: "da loja",
      unitThis: "desta loja",
      teamSubtitle: "Cadastro estrutural de turnos e colaboradores",
      wizStep2Title: "2. Configure os turnos e a equipe de colaboradores",
      wizStep2Desc: "Em lojas novas, cadastre seus turnos e colaboradores aqui antes de avançar. Em escalas seguintes, apenas confirme se houve alterações.",
      emptyMembersText: 'Nenhum colaborador cadastrado. Clique em "+ Colaborador".',
      removeMemberTitle: "Remover colaborador",
      shiftRolePlaceholder: "Qualquer (ex.: Caixa, Atendente, Cozinha)",
      primaryRolePlaceholder: "Cargo (ex.: Caixa)",
      allowedRolesPlaceholder: "Outros cargos (vírgula)",
    };
  }
  if (unitType === "comercio") {
    return {
      unitType: "comercio",
      shiftsCardTitle: "Turnos da Unidade",
      teamCardTitle: "Colaboradores",
      addMemberLabel: "+ Colaborador",
      memberSingular: "colaborador",
      memberCapitalSingular: "Colaborador",
      memberPlural: "colaboradores",
      memberCapitalPlural: "Colaboradores",
      memberCountUnit: "colaborador(es)",
      unitSingular: "unidade",
      unitArticleSingular: "da unidade",
      unitThis: "desta unidade",
      teamSubtitle: "Cadastro estrutural de turnos e colaboradores",
      wizStep2Title: "2. Configure os turnos e a equipe de colaboradores",
      wizStep2Desc: "Em unidades novas, cadastre seus turnos e colaboradores aqui antes de avançar. Em escalas seguintes, apenas confirme se houve alterações.",
      emptyMembersText: 'Nenhum colaborador cadastrado. Clique em "+ Colaborador".',
      removeMemberTitle: "Remover colaborador",
      shiftRolePlaceholder: "Qualquer (ex.: Caixa, Vendas, Estoque)",
      primaryRolePlaceholder: "Cargo (ex.: Vendas)",
      allowedRolesPlaceholder: "Outros cargos (vírgula)",
    };
  }
  return {
    unitType: "posto_pista",
    shiftsCardTitle: "Turnos do Posto",
    teamCardTitle: "Frentistas",
    addMemberLabel: "+ Frentista",
    memberSingular: "frentista",
    memberCapitalSingular: "Frentista",
    memberPlural: "frentistas",
    memberCapitalPlural: "Frentistas",
    memberCountUnit: "frentista(s)",
    unitSingular: "posto",
    unitArticleSingular: "do posto",
    unitThis: "deste posto",
    teamSubtitle: "Cadastro estrutural de turnos e frentistas",
    wizStep2Title: "2. Configure os turnos e a equipe de frentistas",
    wizStep2Desc: "Em postos novos, cadastre seus turnos e frentistas aqui antes de avançar. Em escalas seguintes, apenas confirme se houve alterações.",
    emptyMembersText: 'Nenhum frentista cadastrado. Clique em "+ Frentista".',
    removeMemberTitle: "Remover frentista",
    shiftRolePlaceholder: "Qualquer (ex.: Caixa, Cozinha)",
    primaryRolePlaceholder: "Cargo principal",
    allowedRolesPlaceholder: "Outros cargos (vírgula)",
  };
}

function normalizeRoleLabelClient(raw) {
  return String(raw || "")
    .trim()
    .replace(/\s+/g, " ")
    .slice(0, 60)
    .trim();
}

function normalizeRoleKeyClient(raw) {
  return normalizeRoleLabelClient(raw).toLowerCase();
}

function normalizeAllowedRolesClient(raw) {
  const arr = Array.isArray(raw) ? raw : String(raw || "").split(",");
  const out = [];
  const seen = new Set();
  for (const item of arr) {
    const lbl = normalizeRoleLabelClient(item);
    if (!lbl) continue;
    const key = lbl.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(lbl);
    if (out.length >= 20) break;
  }
  return out;
}

function isEmpEligibleForShiftClient(emp, shift) {
  const req = normalizeRoleKeyClient(shift?.role_tag);
  if (!req) return true;
  const p = normalizeRoleKeyClient(emp?.primary_role);
  if (p && p === req) return true;
  const allowed = Array.isArray(emp?.allowed_roles) ? emp.allowed_roles : [];
  return allowed.some((r) => normalizeRoleKeyClient(r) === req);
}

function stationHasConfiguredRoles() {
  return (
    (shifts || []).some((s) => normalizeRoleLabelClient(s?.role_tag) !== "") ||
    (employees || []).some(
      (e) =>
        normalizeRoleLabelClient(e?.primary_role) !== "" ||
        (Array.isArray(e?.allowed_roles) && e.allowed_roles.some((r) => normalizeRoleLabelClient(r) !== ""))
    )
  );
}

function isRolesUiActive() {
  return rolesModeEnabled || isNonPostoUnitType() || stationHasConfiguredRoles();
}

function syncRoleSuggestionsDatalist() {
  const dl = document.getElementById("roleSuggestionsList");
  if (!dl) return;
  const seen = new Set();
  const list = [];
  const push = (r) => {
    const lbl = normalizeRoleLabelClient(r);
    if (!lbl) return;
    const k = lbl.toLowerCase();
    if (seen.has(k)) return;
    seen.add(k);
    list.push(lbl);
  };
  DEFAULT_ROLE_SUGGESTIONS.forEach(push);
  (shifts || []).forEach((s) => push(s?.role_tag));
  (employees || []).forEach((e) => {
    push(e?.primary_role);
    (e?.allowed_roles || []).forEach(push);
  });
  dl.innerHTML = list.map((lbl) => `<option value="${esc(lbl)}"></option>`).join("");
}

function syncUnitTypeUI() {
  const unitType = getCurrentStationUnitType();
  const uc = getUnitCopy(unitType);
  const stObj = (stations || []).find((s) => s.id === currentStationId);
  const stName = stObj ? stObj.name : "Posto";

  if (currentView === "team") {
    const subEl = document.getElementById("pageSubtitle");
    if (subEl) subEl.textContent = `${uc.teamSubtitle} • ${stName}`;
  }

  const canChange = Boolean(isAdminUser()) && !unitTypeSaving;
  for (const typeKey of ["posto_pista", "conveniencia", "comercio"]) {
    const btn = document.getElementById(`teamUnitTypeBtn-${typeKey}`);
    if (!btn) continue;
    const isSelected = unitType === typeKey;
    btn.setAttribute("aria-pressed", isSelected ? "true" : "false");
    btn.disabled = !canChange;
    if (isSelected) {
      btn.classList.add("bg-white", "text-teal-900", "shadow-xs", "font-semibold");
      btn.classList.remove("text-slate-600", "hover:text-slate-900", "font-medium");
    } else {
      btn.classList.remove("bg-white", "text-teal-900", "shadow-xs", "font-semibold");
      btn.classList.add("text-slate-600", "font-medium");
      btn.classList.toggle("hover:text-slate-900", canChange);
    }
    btn.classList.toggle("cursor-pointer", canChange);
    btn.classList.toggle("cursor-not-allowed", !isAdminUser());
    btn.classList.toggle("opacity-75", !isAdminUser() && !isSelected);
    btn.title = !isAdminUser()
      ? "Apenas administradores podem alterar o tipo da unidade"
      : `Definir unidade como ${UNIT_TYPE_LABELS[typeKey]}`;
  }

  const teamShiftsTitle = document.getElementById("teamShiftsCardTitle");
  if (teamShiftsTitle) teamShiftsTitle.textContent = uc.shiftsCardTitle;
  const teamMembersTitle = document.getElementById("teamMembersCardTitleText");
  if (teamMembersTitle) teamMembersTitle.textContent = uc.teamCardTitle;
  const teamAddBtn = document.getElementById("teamAddEmployeeBtn");
  if (teamAddBtn) teamAddBtn.textContent = uc.addMemberLabel;
  const teamAppBtn = document.getElementById("teamAppCrewBtn");
  if (teamAppBtn) {
    teamAppBtn.title = `Links pessoais para cada ${uc.memberSingular} ver a escala, receber avisos e fazer solicitações`;
  }

  const wizTitle = document.getElementById("wizStep2Title");
  if (wizTitle) wizTitle.textContent = uc.wizStep2Title;
  const wizDesc = document.getElementById("wizStep2Desc");
  if (wizDesc) wizDesc.textContent = uc.wizStep2Desc;
  const wizShiftsTitle = document.getElementById("wizShiftsCardTitleText");
  if (wizShiftsTitle) wizShiftsTitle.textContent = uc.shiftsCardTitle;
  const wizMembersTitle = document.getElementById("wizMembersCardTitleText");
  if (wizMembersTitle) wizMembersTitle.textContent = uc.teamCardTitle;
  const wizAddBtn = document.getElementById("wizAddEmployeeBtn");
  if (wizAddBtn) wizAddBtn.textContent = uc.addMemberLabel;

  const rolesActive = isRolesUiActive();
  const teamMainGrid = document.getElementById("teamMainGrid");
  if (teamMainGrid) teamMainGrid.classList.toggle("roles-active", rolesActive);
  const teamTable = document.getElementById("teamEmployeesTable");
  if (teamTable) teamTable.classList.toggle("roles-active", rolesActive);
}

async function setCurrentStationUnitType(nextUnitType) {
  if (!isAdminUser()) return;
  if (!["posto_pista", "conveniencia", "comercio"].includes(nextUnitType)) return;
  const st = (stations || []).find((s) => s.id === currentStationId);
  if (!st || unitTypeSaving) return;
  if ((st.unit_type || "posto_pista") === nextUnitType) return;

  unitTypeSaving = true;
  syncUnitTypeUI();
  try {
    const res = await fetch(`/api/stations/${st.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: st.name,
        code: st.code || "",
        unit_type: nextUnitType,
      }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(body, "Não foi possível alterar o tipo da unidade."), "error");
      return;
    }
    st.unit_type = body.unit_type || nextUnitType;
    if (st.unit_type === "posto_pista" && !stationHasConfiguredRoles()) {
      rolesModeEnabled = false;
    }
    syncUnitTypeUI();
    renderShifts();
    renderEmployees();
    renderNextActionBar(currentView);
    showToast(`Tipo da unidade alterado para ${UNIT_TYPE_LABELS[st.unit_type] || st.unit_type}.`, "success");
  } catch (_) {
    showToast("Erro de conexão ao alterar o tipo da unidade.", "error");
  } finally {
    unitTypeSaving = false;
    syncUnitTypeUI();
  }
}

function syncRolesToggleUI() {
  const active = isRolesUiActive();
  const nonPosto = isNonPostoUnitType();
  const hasFilled = stationHasConfiguredRoles();
  for (const id of ["wizRolesToggleBtn", "teamRolesToggleBtn"]) {
    const btn = document.getElementById(id);
    if (!btn) continue;
    if (nonPosto) {
      btn.textContent = "Cargos/funções ativos nesta unidade";
      btn.disabled = true;
      btn.classList.add("text-teal-800", "cursor-default");
      btn.classList.remove("text-slate-500", "cursor-pointer", "hover:underline");
    } else {
      btn.disabled = false;
      btn.textContent = active
        ? hasFilled
          ? "Cargos/funções ativos"
          : "Ocultar campos de cargo/função"
        : "Separar por cargos/funções (opcional)";
      btn.classList.toggle("text-teal-800", active);
      btn.classList.toggle("text-slate-500", !active);
      btn.classList.add("cursor-pointer", "hover:underline");
      btn.classList.remove("cursor-default");
    }
  }
  for (const id of ["wizRolesHint", "teamRolesHint"]) {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("hidden", !active);
  }
  for (const id of ["wizRoleColHeader", "teamRoleColHeader"]) {
    const th = document.getElementById(id);
    if (th) th.classList.toggle("hidden", !active);
  }
  const teamMainGrid = document.getElementById("teamMainGrid");
  if (teamMainGrid) teamMainGrid.classList.toggle("roles-active", active);
  const teamTable = document.getElementById("teamEmployeesTable");
  if (teamTable) teamTable.classList.toggle("roles-active", active);
}

function toggleRolesMode() {
  if (isNonPostoUnitType()) {
    showToast("Em lojas de conveniência e comércio, os campos de cargo ficam ativos automaticamente.", "info");
    return;
  }
  if (isRolesUiActive()) {
    if (stationHasConfiguredRoles()) {
      showToast("Há cargos preenchidos nos turnos ou na equipe. Limpe os campos de cargo para ocultar esta opção.", "info");
      return;
    }
    rolesModeEnabled = false;
  } else {
    rolesModeEnabled = true;
  }
  renderShifts();
  renderEmployees();
}

function updateShiftRoleTag(idx, rawValue) {
  if (!shifts[idx]) return;
  shifts[idx].role_tag = normalizeRoleLabelClient(rawValue);
  markTeamDirty();
  renderShifts();
  renderEmployees();
}

function updateEmpPrimaryRole(idx, rawValue) {
  if (!employees[idx]) return;
  employees[idx].primary_role = normalizeRoleLabelClient(rawValue);
  markTeamDirty();
  renderEmployees();
}

function updateEmpAllowedRoles(idx, rawValue) {
  if (!employees[idx]) return;
  employees[idx].allowed_roles = normalizeAllowedRolesClient(rawValue);
  markTeamDirty();
  renderEmployees();
}

function _safeShiftStaff(raw, fallback = 1) {
  if (raw == null || raw === "") return fallback;
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(0, Math.min(50, Math.floor(n)));
}

function normalizeShiftObj(s) {
  const minSt = _safeShiftStaff(s.min_staff, 1);
  const rawDes = s.desired_staff;
  const desSt = rawDes != null && rawDes !== "" && Number.isFinite(+rawDes)
    ? Math.max(minSt, Math.min(50, Math.floor(+rawDes)))
    : null;
  return {
    ...s,
    min_staff: minSt,
    desired_staff: desSt,
    min_staff_by_weekday:
      s.min_staff_by_weekday && typeof s.min_staff_by_weekday === "object"
        ? { ...s.min_staff_by_weekday }
        : {},
    desired_staff_by_weekday:
      s.desired_staff_by_weekday && typeof s.desired_staff_by_weekday === "object"
        ? { ...s.desired_staff_by_weekday }
        : {},
    regime: s.regime || "5x2",
    intrajornada_mode: s.intrajornada_mode || "granted",
    role_tag: normalizeRoleLabelClient(s.role_tag || ""),
  };
}

function getShiftMinForWeekday(s, wdKey) {
  const base = _safeShiftStaff(s.min_staff, 1);
  const ov = s.min_staff_by_weekday?.[wdKey];
  if (ov != null && ov !== "" && Number.isFinite(+ov)) {
    return Math.max(0, Math.min(50, Math.floor(+ov)));
  }
  return base;
}

function getShiftDesiredForWeekday(s, wdKey) {
  const minReq = getShiftMinForWeekday(s, wdKey);
  const ov = s.desired_staff_by_weekday?.[wdKey];
  if (ov != null && ov !== "" && Number.isFinite(+ov)) {
    return Math.max(minReq, Math.min(50, Math.floor(+ov)));
  }
  const minOv = s.min_staff_by_weekday?.[wdKey];
  if (minOv != null && minOv !== "" && Number.isFinite(+minOv) && minReq === 0) {
    return 0;
  }
  if (s.desired_staff != null && s.desired_staff !== "" && Number.isFinite(+s.desired_staff)) {
    return Math.max(minReq, Math.min(50, Math.floor(+s.desired_staff)));
  }
  return minReq;
}

function shiftHasCustomCapacity(s) {
  const base = _safeShiftStaff(s.min_staff, 1);
  if (s.desired_staff != null && +s.desired_staff > base) return true;
  for (const { key } of WEEKDAY_SPECS) {
    const minW = getShiftMinForWeekday(s, key);
    const desW = getShiftDesiredForWeekday(s, key);
    if (minW !== base || desW > minW || minW === 0) return true;
  }
  return false;
}

function formatShiftCapacitySummary(s) {
  const base = _safeShiftStaff(s.min_staff, 1);
  const rows = WEEKDAY_SPECS.map((w) => ({
    ...w,
    min: getShiftMinForWeekday(s, w.key),
    des: getShiftDesiredForWeekday(s, w.key),
  }));
  const anyCustomMin = rows.some((r) => r.min !== base);
  const reinfDays = rows.filter((r) => r.des > r.min);
  const inactiveDays = rows.filter((r) => r.min === 0 && r.des === 0);
  const parts = [];
  if (anyCustomMin) {
    const lo = Math.min(...rows.map((r) => r.min));
    const hi = Math.max(...rows.map((r) => r.min));
    parts.push(`Mín. ${lo}–${hi}/dia`);
  } else {
    parts.push(`Mín. ${base}/dia`);
  }
  if (reinfDays.length === 7 && reinfDays.every((r) => r.des === reinfDays[0].des)) {
    parts.push(`Des. ${reinfDays[0].des}/dia`);
  } else if (reinfDays.length > 0) {
    parts.push(`Reforço: ${reinfDays.map((r) => `${r.label} ${r.des}`).join(", ")}`);
  }
  if (inactiveDays.length > 0) {
    parts.push(`Sem op.: ${inactiveDays.map((r) => r.label).join(", ")}`);
  }
  return parts.join(" • ");
}

const noCache = { cache: "no-store" };

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (m) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[m]));

function extractApiError(body, fallback) {
  if (!body) return fallback;
  if (typeof body.detail === "string" && body.detail.trim()) return body.detail;
  if (Array.isArray(body.detail) && body.detail.length) {
    return body.detail
      .map((item) => {
        if (typeof item === "string") return item;
        const field = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : "";
        return field ? `${field}: ${item.msg || "valor inválido"}` : item.msg || "valor inválido";
      })
      .join(" • ");
  }
  return fallback;
}

/* ===================== DATAS LOCAIS (SEM UTC SHIFT) ===================== */

function parseISODateLocal(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

function toISODateLocal(dt) {
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
}

function addDaysISO(iso, deltaDays) {
  const dt = parseISODateLocal(iso);
  dt.setDate(dt.getDate() + deltaDays);
  return toISODateLocal(dt);
}

function formatBR(iso) {
  if (!iso || !iso.includes("-")) return iso || "";
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}/${y}`;
}

function formatDateTimeBR(iso) {
  if (!iso) return "";
  try {
    const dt = new Date(iso.endsWith("Z") || /[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
    if (Number.isNaN(dt.getTime())) return formatBR(iso);
    return dt.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
  } catch {
    return formatBR(iso);
  }
}

function legalWeeklyHoursForISO(iso) {
  if (!iso) return 42;
  if (iso < "2026-12-16") return 44;
  if (iso < "2027-12-16") return 42;
  return 40;
}

/* ===================== DENSIDADE DE INTERFACE (HD / W7 / COMPACTO) ===================== */

function applyUIDensity(mode) {
  const root = document.documentElement;
  root.classList.remove("compact-ui", "comfortable-ui");
  if (mode === "compact") root.classList.add("compact-ui");
  else if (mode === "comfortable") root.classList.add("comfortable-ui");

  const btn = document.getElementById("btnToggleDensity");
  if (btn) {
    const labels = { auto: "Visualização: Auto", compact: "Visualização: Compacta", comfortable: "Visualização: Ampla" };
    btn.textContent = labels[mode] || labels.auto;
  }
}

function initUIDensity() {
  const saved = localStorage.getItem("escala_ui_density") || "auto";
  applyUIDensity(saved);
}

function alternarDensidadeUI() {
  const cur = localStorage.getItem("escala_ui_density") || "auto";
  const next = cur === "auto" ? "compact" : cur === "compact" ? "comfortable" : "auto";
  localStorage.setItem("escala_ui_density", next);
  applyUIDensity(next);
}

/* ===================== TOASTS & MODAIS CUSTOMIZADOS ===================== */

function showToast(message, type = "info") {
  const container = document.getElementById("toastContainer");
  const styles = {
    success: "bg-emerald-700 text-white border-emerald-800",
    error: "bg-red-700 text-white border-red-800",
    warning: "bg-amber-600 text-white border-amber-700",
    info: "bg-slate-900 text-white border-slate-800",
  };
  const el = document.createElement("div");
  el.className = `toast-item pointer-events-auto rounded-xl border px-4 py-3 text-xs sm:text-sm font-medium shadow-lg flex items-start justify-between gap-3 ${styles[type] || styles.info}`;
  el.innerHTML = `<span>${esc(message)}</span><button type="button" class="opacity-80 hover:opacity-100 font-bold leading-none cursor-pointer">&times;</button>`;
  el.querySelector("button").onclick = () => el.remove();
  container.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

function openGenericModal({ title, bodyHtml, footerHtml, wide = false }) {
  billingActiveModalMode = null;
  billingIntegrationsStationId = null;
  const box = document.querySelector("#genericModal > div");
  if (box) {
    box.classList.remove("max-w-xl");
    box.classList.toggle("max-w-md", !wide);
    box.classList.toggle("max-w-3xl", wide);
  }
  const body = document.getElementById("genericModalBody");
  body.classList.toggle("max-h-[70vh]", wide);
  body.classList.toggle("overflow-y-auto", wide);
  document.getElementById("genericModalTitle").textContent = title;
  document.getElementById("genericModalBody").innerHTML = bodyHtml;
  document.getElementById("genericModalFooter").innerHTML = footerHtml;
  document.getElementById("genericModal").classList.remove("hidden");
}

function closeGenericModal() {
  billingActiveModalMode = null;
  billingIntegrationsStationId = null;
  document.getElementById("genericModal").classList.add("hidden");
  if (pendingFirstPublishFeedbackPrompt) {
    pendingFirstPublishFeedbackPrompt = false;
    maybePromptFeedbackAfterFirstPublish();
  }
}

function legalDetailsHtml(summary, innerHtml) {
  return `<details class="legal-details"><summary>${esc(summary)}</summary><div class="legal-details-body">${innerHtml}</div></details>`;
}

function openConfirmModal({ title, message, confirmLabel = "Confirmar", danger = false, onConfirm, detailsHtml = "" }) {
  openGenericModal({
    title,
    bodyHtml: `<p class="text-slate-600 leading-relaxed">${esc(message)}</p>${detailsHtml ? `<div class="mt-3">${detailsHtml}</div>` : ""}`,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 hover:bg-slate-100 cursor-pointer">Cancelar</button>
      <button type="button" id="genericConfirmBtn" class="px-4 py-2 rounded-lg text-xs font-semibold text-white cursor-pointer ${danger ? "bg-red-600 hover:bg-red-700" : "bg-teal-700 hover:bg-teal-800"}">${esc(confirmLabel)}</button>
    `,
  });
  document.getElementById("genericConfirmBtn").onclick = async () => {
    closeGenericModal();
    await onConfirm();
  };
}

/* ===================== CÁLCULO DE TURNOS (PREVIEW LEGAL) ===================== */

function parseHHMM(hhmm) {
  const parts = String(hhmm || "").trim().split(":");
  if (parts.length !== 2) return null;
  const h = Number(parts[0]);
  const m = Number(parts[1]);
  if (!Number.isInteger(h) || !Number.isInteger(m) || m < 0 || m >= 60 || h < 0) return null;
  return h * 60 + m;
}

function computeShiftPreview(s) {
  const regime = s.regime || "5x2";
  const intraMode = regime === "12x36" ? s.intrajornada_mode || "granted" : "granted";
  const start = parseHHMM(s.start_hhmm);
  const end = parseHHMM(s.end_hhmm);
  const brk = Number(s.break_minutes) || 0;
  if (start === null || end === null || end <= start || brk < 0 || brk >= end - start) {
    return { valid: false, regime, label: "Horário ou intervalo inválido" };
  }
  const spanMin = end - start;
  const effectiveBrk = regime === "12x36" && intraMode === "indemnified" ? 0 : brk;
  const indemnifiedMin = regime === "12x36" && intraMode === "indemnified" ? (brk > 0 ? brk : 60) : 0;
  const mid = Math.floor((start + end) / 2);
  const bStart = mid - Math.floor(effectiveBrk / 2);
  const bEnd = bStart + effectiveBrk;
  let rawMin = 0;
  let nightMin = 0;
  let nightProrogMin = 0;
  let units = 0;
  let hasNightCore = false;
  for (let m = start; m < end; m++) {
    if (m >= bStart && m < bEnd) continue;
    const md = m % 1440;
    if (md >= 1320 || md < 300) hasNightCore = true;
  }
  const applyProrog = hasNightCore && start < 1740 && end > 1740;
  for (let m = start; m < end; m++) {
    if (m >= bStart && m < bEnd) continue;
    rawMin += 1;
    const md = m % 1440;
    if (md >= 1320 || md < 300) {
      nightMin += 1;
      units += 8;
    } else if (applyProrog && m >= 1740) {
      nightProrogMin += 1;
      units += 8;
    } else {
      units += 7;
    }
  }
  const compMin = units / 7.0;
  const fmtH = (mins) => `${Math.floor(mins / 60)}h${String(Math.round(mins % 60)).padStart(2, "0")}`;
  const warnBreak = regime === "5x2" && rawMin > 360 && brk < 60;
  const exceeds12h = regime === "12x36" && spanMin > 720;
  if (regime === "12x36") {
    const parts = [`12x36 • ${fmtH(spanMin)} relógio`];
    if (intraMode === "indemnified") parts.push(`+${fmtH(indemnifiedMin)} indeniz. 50%`);
    else parts.push(`${fmtH(rawMin)} trab.`);
    if (nightMin > 0) parts.push(`${fmtH(nightMin)} not.`);
    if (nightProrogMin > 0) parts.push(`+${fmtH(nightProrogMin)} pós-05h`);
    return {
      valid: !exceeds12h,
      regime,
      spanMin,
      rawMin,
      nightMin,
      nightProrogMin,
      indemnifiedMin,
      compMin,
      warnBreak: false,
      exceeds12h,
      label: exceeds12h ? `${fmtH(spanMin)} excede teto 12h (Art. 59-A CLT)` : parts.join(" • "),
    };
  }
  return {
    valid: true,
    regime,
    spanMin,
    rawMin,
    nightMin,
    nightProrogMin: 0,
    indemnifiedMin: 0,
    compMin,
    warnBreak,
    exceeds12h: false,
    label: `${fmtH(rawMin)} trab.${nightMin > 0 ? ` • ${fmtH(nightMin)} noturna -> ${fmtH(compMin)} comp.` : ""}`,
  };
}

function has12x36InConfig() {
  return (
    shifts.some((s) => (s.regime || "5x2") === "12x36") ||
    employees.some((e) => (e.work_regime || "5x2") === "12x36")
  );
}

function syncWizard12x36Section() {
  const sec = document.getElementById("wizard12x36Section");
  if (!sec) return;
  sec.classList.toggle("hidden", !has12x36InConfig());
}

/* ===================== FERIADOS NACIONAIS ===================== */

function getEasterDate(year) {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31);
  const day = ((h + l - 7 * m + 114) % 31) + 1;
  return new Date(year, month - 1, day);
}

function getKnownHolidaysForYear(year) {
  const map = new Map([
    [`${year}-01-01`, "Confraternização Universal"],
    [`${year}-04-21`, "Tiradentes"],
    [`${year}-05-01`, "Dia do Trabalho"],
    [`${year}-09-07`, "Independência do Brasil"],
    [`${year}-10-12`, "Nossa Sra. Aparecida"],
    [`${year}-11-02`, "Finados"],
    [`${year}-11-15`, "Proclamação da República"],
    [`${year}-11-20`, "Consciência Negra"],
    [`${year}-12-25`, "Natal"],
  ]);
  const easter = getEasterDate(year);
  const gf = new Date(easter);
  gf.setDate(easter.getDate() - 2);
  const cc = new Date(easter);
  cc.setDate(easter.getDate() + 60);
  map.set(toISODateLocal(gf), "Sexta-Feira Santa");
  map.set(toISODateLocal(cc), "Corpus Christi (sugestão)");
  return map;
}

function getAllKnownHolidaysMap(years) {
  const merged = new Map();
  for (const y of years) {
    for (const [k, v] of getKnownHolidaysForYear(y)) merged.set(k, v);
  }
  return merged;
}

// Corpus Christi é ponto facultativo nacional (feriado só onde lei municipal define): nunca pré-marcar.
function isOfficialNationalHolidayLabel(label) {
  return !/sugest/i.test(String(label || ""));
}

function holidayDismissStorageKey() {
  return `escala_feriados_desmarcados_${currentStationId || 0}`;
}

function getDismissedHolidaySet() {
  try {
    const raw = localStorage.getItem(holidayDismissStorageKey());
    const arr = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(arr) ? arr : []);
  } catch {
    return new Set();
  }
}

function saveDismissedHolidaySet(set) {
  try {
    localStorage.setItem(holidayDismissStorageKey(), JSON.stringify(Array.from(set).sort()));
  } catch {
    /* localStorage indisponível: desmarcação vale só nesta sessão */
  }
}

function setHolidayDismissed(iso, dismissed) {
  const set = getDismissedHolidaySet();
  if (dismissed) set.add(iso);
  else set.delete(iso);
  saveDismissedHolidaySet(set);
}

function getNationalHolidaysInPeriod() {
  const { startIso, endIso } = getCurrentPeriodBounds();
  if (!startIso) return [];
  const known = getAllKnownHolidaysMap([parseISODateLocal(startIso).getFullYear(), parseISODateLocal(endIso).getFullYear()]);
  return Array.from(known.entries())
    .filter(([iso]) => iso >= startIso && iso <= endIso)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([iso, name]) => ({ iso, name, official: isOfficialNationalHolidayLabel(name), marked: selectedHolidays.has(iso) }));
}

function preMarcarFeriadosNacionais() {
  const dismissed = getDismissedHolidaySet();
  const added = [];
  for (const h of getNationalHolidaysInPeriod()) {
    if (h.official && !h.marked && !dismissed.has(h.iso)) {
      setHolidayEntry(h.iso, h.name, false);
      added.push(h.iso);
    }
  }
  return added;
}

function getHolidayEntry(iso) {
  const v = selectedHolidays.get(iso);
  if (v == null) return null;
  if (typeof v === "string") return { name: v, closed: false };
  return { name: String(v.name || ""), closed: !!v.closed };
}

function setHolidayEntry(iso, name = "", closed = false) {
  selectedHolidays.set(iso, { name: String(name || "").trim(), closed: !!closed });
}

function countClosedDatesInMap() {
  let c = 0;
  for (const iso of selectedHolidays.keys()) {
    if (getHolidayEntry(iso)?.closed) c++;
  }
  return c;
}

function holidaysPayloadArray() {
  return Array.from(selectedHolidays.keys())
    .sort((a, b) => a.localeCompare(b))
    .map((date) => {
      const entry = getHolidayEntry(date);
      return { date, name: entry ? entry.name : "", closed: !!(entry && entry.closed) };
    });
}

/* ===================== PERMISSÕES & NAVEGAÇÃO ===================== */

function canEditCurrent() {
  return currentUser && (currentUser.role === "superadmin" || currentUser.role === "admin" || currentUser.role === "gerente");
}

function isAdminUser() {
  return currentUser && (currentUser.role === "admin" || currentUser.role === "superadmin");
}

function isSuperadminUser() {
  return currentUser && currentUser.role === "superadmin";
}

function isStationLimitExempt(bs = null) {
  return Boolean(
    isSuperadminUser() ||
    currentUser?.station_limit_exempt ||
    bs?.station_limit_exempt ||
    bs?.is_superadmin
  );
}

function formatStationQuotaText(count, maxStations, bs = null) {
  const safeCount = Number.isFinite(Number(count)) ? Number(count) : 0;
  if (isStationLimitExempt(bs)) {
    return `${safeCount} posto(s) • ilimitado (Superadmin)`;
  }
  const maxSt = Number(maxStations) || 1;
  return `${safeCount} / ${maxSt} posto(s)`;
}

function _updateAdminStationQuotaBadge(count, maxStations, bs = null) {
  const quotaBadge = document.getElementById("adminStationQuotaBadge");
  if (!quotaBadge) return;
  const exempt = isStationLimitExempt(bs);
  quotaBadge.textContent = formatStationQuotaText(count, maxStations, bs);
  if (quotaBadge.classList) {
    quotaBadge.classList.toggle("bg-amber-50", exempt);
    quotaBadge.classList.toggle("border-amber-200", exempt);
    quotaBadge.classList.toggle("text-amber-900", exempt);
    quotaBadge.classList.toggle("bg-slate-100", !exempt);
    quotaBadge.classList.toggle("border-slate-200", !exempt);
    quotaBadge.classList.toggle("text-slate-700", !exempt);
  }
}

function toggleMobileSidebar(open) {
  const sb = document.getElementById("sidebar");
  const bd = document.getElementById("mobileMenuBackdrop");
  if (open) {
    sb.classList.remove("-translate-x-full");
    bd.classList.remove("hidden");
  } else {
    sb.classList.add("-translate-x-full");
    bd.classList.add("hidden");
  }
}

/* ===================== PRÓXIMO PASSO (FLUXO GUIADO) ===================== */

const JOURNEY_STEPS = ["Turnos", "Equipe", "Gerar", "Publicar", "Enviar à equipe", "Acompanhar"];

function isLatestSchedulePublished() {
  return (stationHistory[0]?.status || "draft") === "published";
}

function hasAnyPublishedSchedule() {
  return stationHistory.some((h) => h.status === "published");
}

function daysUntilISO(iso) {
  const today = toISODateLocal(new Date());
  return Math.round((parseISODateLocal(iso) - parseISODateLocal(today)) / 86400000);
}

function computeNextAction() {
  if (!currentStationId || !canEditCurrent()) return null;
  const savedShifts = getPersistedShiftsForOverview();
  const savedCap = computeTeamCapacityAnalysis(savedShifts);
  const latest = getLatestScheduleMeta();

  if (!savedShifts.length) {
    return {
      key: "shifts",
      step: 1,
      title: "Cadastre os turnos do posto",
      desc: "Diga os horários de trabalho (ex.: Manhã e Tarde) e quantas pessoas cada turno precisa.",
      label: "Cadastrar turnos",
      action: "abrirAssistenteNaEtapa(2)",
      tone: "primary",
    };
  }
  const uc = getUnitCopy();
  if (employees.length < Math.max(2, savedCap.totalDailyStaff)) {
    return {
      key: "team",
      step: 2,
      title: `Cadastre os ${uc.memberPlural}`,
      desc: `Hoje há ${employees.length} ${uc.memberCountUnit}. Cadastre a equipe para o sistema montar as folgas.`,
      label: "Cadastrar equipe",
      action: "abrirAssistenteNaEtapa(2)",
      tone: "primary",
    };
  }
  if (!latest) {
    return {
      key: "generate",
      step: 3,
      title: "Gere a primeira escala",
      desc: "O assistente monta a escala do mês respeitando as regras da CLT.",
      label: "Gerar escala",
      action: "abrirWizardNovaEscala('fresh')",
      tone: "primary",
    };
  }
  if (latest.status !== "published") {
    return {
      key: "publish",
      step: 4,
      title: "Publique a escala para a equipe ver",
      desc: `A escala de ${formatBR(latest.start_date)} a ${formatBR(latest.end_date)} ainda é rascunho: os ${uc.memberPlural} não a enxergam.`,
      label: "Publicar escala",
      action: `irParaPublicarEscala(${latest.id})`,
      tone: "urgent",
    };
  }
  if (crewAccessSummary) {
    const crew = crewAccessSummary.employees || [];
    const noLink = crew.filter((e) => !e.has_link).length;
    if (crew.length && noLink > 0) {
      return {
        key: "links",
        step: 5,
        title: "Envie a escala para o celular da equipe",
        desc: `${noLink} de ${crew.length} ${uc.memberCountUnit} ainda não receberam o link pessoal (pode mandar pelo WhatsApp).`,
        label: "Enviar links",
        action: "abrirModalAppEquipe()",
        tone: "urgent",
      };
    }
    const pendingRequests = +crewAccessSummary.pending_requests || 0;
    if (pendingRequests > 0) {
      return {
        key: "requests",
        step: 6,
        title: `Responda ${pendingRequests} pedido(s) da equipe`,
        desc: `${uc.memberCapitalPlural} pediram folga, troca ou férias pelo celular.`,
        label: "Ver pedidos",
        action: "abrirSolicitacoesEquipe()",
        tone: "urgent",
      };
    }
    const pendingAcks = crew.filter((e) => e.has_link && (+e.pending_acknowledgements || 0) > 0).length;
    if (pendingAcks > 0) {
      return {
        key: "acks",
        step: 6,
        title: "Acompanhe quem já viu a escala",
        desc: `${pendingAcks} ${uc.memberCountUnit} ainda não confirmaram que viram a escala publicada.`,
        label: "Ver confirmações",
        action: "abrirModalAppEquipe()",
        tone: "calm",
      };
    }
  }
  const daysLeft = daysUntilISO(latest.end_date);
  const soon = daysLeft <= 10;
  return {
    key: "next",
    step: 6,
    title: soon ? "Gere a escala do próximo período" : "Tudo em dia",
    desc: soon
      ? `A escala atual termina em ${formatBR(latest.end_date)}. A próxima começa em ${formatBR(latest.next_start_date)}.`
      : `Escala publicada até ${formatBR(latest.end_date)}. Volte perto dessa data para gerar a próxima.`,
    label: "Gerar próximo período",
    action: "abrirWizardNovaEscala('continue')",
    tone: soon ? "primary" : "calm",
  };
}

function renderNextActionBar(view = currentView) {
  const bar = document.getElementById("nextActionBar");
  if (!bar) return;
  const na = isSuperadminUser() || view === "wizard" || view === "superadmin" ? null : computeNextAction();
  if (!na) {
    bar.classList.add("hidden");
    bar.classList.remove("flex");
    bar.innerHTML = "";
    return;
  }
  const toneCls = {
    urgent: { box: "border-amber-300 bg-amber-50", label: "text-amber-800", btn: "bg-amber-600 hover:bg-amber-700 text-white" },
    primary: { box: "border-teal-300 bg-teal-50", label: "text-teal-800", btn: "bg-teal-700 hover:bg-teal-800 text-white" },
    calm: { box: "border-slate-200 bg-slate-50", label: "text-slate-600", btn: "bg-white hover:bg-slate-100 border border-slate-300 text-slate-800" },
  }[na.tone || "primary"];
  const dots = JOURNEY_STEPS.map((name, i) => {
    const n = i + 1;
    const cls = n < na.step ? "bg-emerald-500" : n === na.step ? "bg-amber-500" : "bg-slate-300";
    return `<span class="h-1.5 w-4 rounded-full ${cls}" title="${n}. ${esc(name)}"></span>`;
  }).join("");
  bar.dataset.nextAction = na.key;
  bar.className = `flex items-center gap-3 rounded-xl border px-3 py-1.5 min-w-0 max-w-full ${toneCls.box}`;
  bar.innerHTML = `
    <div class="min-w-0 hidden md:block" title="${esc(na.desc)}">
      <div class="flex items-center gap-2">
        <span class="text-[11px] font-bold uppercase tracking-wide ${toneCls.label}">Próximo passo · ${na.step} de ${JOURNEY_STEPS.length}</span>
        <span class="hidden xl:inline-flex items-center gap-1" aria-hidden="true">${dots}</span>
      </div>
      <div id="nextActionTitle" class="text-sm font-semibold text-slate-900 truncate">${esc(na.title)}</div>
    </div>
    <button type="button" id="nextActionBtn" onclick="${na.action}" class="shrink-0 ${toneCls.btn} text-sm font-semibold px-4 py-2 rounded-lg shadow-xs transition cursor-pointer whitespace-nowrap">${esc(na.label)} &rarr;</button>
  `;
}

async function abrirAssistenteNaEtapa(step) {
  await abrirWizardNovaEscala(stationHistory.length ? "auto" : "fresh");
  goWizardStep(step);
}

async function irParaPublicarEscala(scheduleId) {
  await abrirEscalaSalva(scheduleId, true);
  const pubBtn = document.getElementById("btnPublishSchedule");
  if (pubBtn && !pubBtn.disabled && !pubBtn.classList.contains("hidden")) {
    publicarEscalaAtual();
  } else {
    showToast("Antes de publicar, corrija os problemas apontados no mural.", "warning", 6000);
  }
}

function abrirSolicitacoesEquipe() {
  navigateTo("absences");
  if (typeof switchAbsencesTab === "function") switchAbsencesTab("requests");
}

async function carregarResumoAcessosEquipe() {
  if (!currentStationId || !canEditCurrent()) {
    crewAccessSummary = null;
    return;
  }
  try {
    const res = await fetch(`/api/stations/${currentStationId}/crew`, noCache);
    crewAccessSummary = res.ok ? await res.json() : null;
  } catch {
    crewAccessSummary = null;
  }
  renderNextActionBar();
}

function navigateTo(view) {
  if (isSuperadminUser()) {
    view = "superadmin";
  } else {
    if ((view === "wizard" || view === "team" || view === "absences") && !canEditCurrent()) view = "schedule";
    if (view === "admin" && !isAdminUser()) view = "overview";
    if (view === "superadmin") view = "overview";
  }
  closeCellEditPopover();
  currentView = view;
  toggleMobileSidebar(false);

  const views = ["overview", "wizard", "schedule", "absences", "team", "history", "admin", "superadmin"];
  for (const v of views) {
    const el = document.getElementById(`view-${v}`);
    if (el) el.classList.toggle("hidden", v !== view);
    const navBtn = document.getElementById(`nav-${v}`);
    if (navBtn && v !== "wizard") {
      navBtn.classList.toggle("active", v === view);
    }
  }

  const stObj = stations.find((s) => s.id === currentStationId);
  const stName = stObj ? stObj.name : "Posto";
  const uc = getUnitCopy();
  const titles = {
    overview: ["Início & Fluxo", `Resumo operacional e próximos passos • ${stName}`],
    wizard: ["Nova Escala", `Assistente passo a passo CLT 5x2 • ${stName}`],
    schedule: ["Escala & Mural", `Visualização, auditoria legal, impressão e CSV • ${stName}`],
    absences: ["Férias & Atestados", `Férias parceláveis futuras e atestados na escala vigente • ${stName}`],
    team: ["Equipe & Turnos", `${uc.teamSubtitle} • ${stName}`],
    history: ["Histórico de Escalas", `Escalas salvas e viradas consecutivas • ${stName}`],
    admin: ["Postos & Usuários", "Administração dos postos e perfis de acesso da organização"],
    superadmin: ["Painel Superadmin", "Controle global de contas, campanhas promocionais, parâmetros e termos legais"],
  };

  const [t, sub] = titles[view] || ["Escala Legal", ""];
  document.getElementById("pageTitle").textContent = t;
  document.getElementById("pageSubtitle").textContent = sub;

  if (view !== "superadmin") syncUnitTypeUI();
  renderNextActionBar(view);

  if (view === "overview") renderOverview();
  if (view === "absences") {
    const isVac = currentAbsencesTab !== "medical";
    document.getElementById("absPanel-vacations")?.classList.toggle("hidden", !isVac);
    document.getElementById("absPanel-medical")?.classList.toggle("hidden", isVac);
    renderAbsencesView();
    if (!teamDirty) refreshAbsencesFromServer();
  }
  if (view === "history") renderHistoryTable();
  if (view === "team") {
    renderShifts();
    renderEmployees();
  }
  if (view === "admin") carregarAdminDados();
  if (view === "superadmin") carregarSuperadminDados();
}

/* ===================== AUTENTICAÇÃO, SIGNUP, TERMOS & RECUPERAÇÃO ===================== */

let publicSignupConfig = null;
let signupValidatedKind = "";
let signupBetaFormMode = false;
let waitlistSubmittedData = null;

const TURNSTILE_SCRIPT_SRC = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
const TURNSTILE_REQUIRED_MSG = "Conclua a verificação de segurança antes de continuar.";

let turnstileScriptPromise = null;
const turnstileState = {
  signup: {
    wrapId: "signupTurnstileWrap",
    containerId: "signupTurnstileWidget",
    statusId: "signupTurnstileStatus",
    action: "signup",
    widgetId: null,
    token: "",
    siteKey: "",
    rendering: false,
  },
  waitlist: {
    wrapId: "waitlistTurnstileWrap",
    containerId: "waitlistTurnstileWidget",
    statusId: "waitlistTurnstileStatus",
    action: "waitlist",
    widgetId: null,
    token: "",
    siteKey: "",
    rendering: false,
  },
};

function _isTurnstileActive() {
  return !!(
    publicSignupConfig &&
    publicSignupConfig.turnstile_enabled &&
    String(publicSignupConfig.turnstile_site_key || "").trim()
  );
}

function _getTurnstileToken(slotKey) {
  if (!_isTurnstileActive()) return "";
  return String(turnstileState[slotKey]?.token || "").trim();
}

function _setTurnstileStatus(slotKey, message) {
  const slot = turnstileState[slotKey];
  if (!slot) return;
  const el = document.getElementById(slot.statusId);
  if (!el) return;
  const text = String(message || "").trim();
  el.textContent = text;
  el.classList.toggle("hidden", !text);
}

function _resetTurnstileWidget(slotKey) {
  const slot = turnstileState[slotKey];
  if (!slot) return;
  slot.token = "";
  if (
    slot.widgetId !== null &&
    slot.widgetId !== undefined &&
    typeof window !== "undefined" &&
    window.turnstile &&
    typeof window.turnstile.reset === "function"
  ) {
    try {
      window.turnstile.reset(slot.widgetId);
    } catch {
      // silencioso
    }
  }
}

function _ensureTurnstileScriptLoaded() {
  if (typeof window !== "undefined" && window.turnstile && typeof window.turnstile.render === "function") {
    return Promise.resolve(window.turnstile);
  }
  if (turnstileScriptPromise) return turnstileScriptPromise;
  if (typeof document === "undefined" || typeof document.createElement !== "function") {
    return Promise.resolve(null);
  }
  turnstileScriptPromise = new Promise((resolve, reject) => {
    const existing =
      typeof document.querySelector === "function"
        ? document.querySelector('script[data-turnstile-script="1"]')
        : null;
    if (existing) {
      existing.addEventListener("load", () => {
        if (typeof window !== "undefined" && window.turnstile && typeof window.turnstile.render === "function") {
          resolve(window.turnstile);
        } else {
          turnstileScriptPromise = null;
          reject(new Error("Turnstile indisponível após carregar script."));
        }
      });
      existing.addEventListener("error", () => {
        turnstileScriptPromise = null;
        reject(new Error("Falha ao carregar script do Cloudflare Turnstile."));
      });
      return;
    }
    const script = document.createElement("script");
    script.src = TURNSTILE_SCRIPT_SRC;
    script.async = true;
    script.defer = true;
    if (script.dataset) script.dataset.turnstileScript = "1";
    else if (typeof script.setAttribute === "function") script.setAttribute("data-turnstile-script", "1");
    script.addEventListener("load", () => {
      if (typeof window !== "undefined" && window.turnstile && typeof window.turnstile.render === "function") {
        resolve(window.turnstile);
      } else {
        turnstileScriptPromise = null;
        reject(new Error("Turnstile indisponível após carregar script."));
      }
    });
    script.addEventListener("error", () => {
      turnstileScriptPromise = null;
      if (script.parentNode && typeof script.parentNode.removeChild === "function") {
        script.parentNode.removeChild(script);
      }
      reject(new Error("Falha ao carregar script do Cloudflare Turnstile."));
    });
    const host = document.head || document.documentElement || document.body;
    if (!host || typeof host.appendChild !== "function") {
      turnstileScriptPromise = null;
      resolve(null);
      return;
    }
    host.appendChild(script);
  });
  return turnstileScriptPromise;
}

async function _renderTurnstileWidget(slotKey) {
  const slot = turnstileState[slotKey];
  if (!slot || !_isTurnstileActive()) return;
  const siteKey = String(publicSignupConfig.turnstile_site_key || "").trim();
  const wrap = document.getElementById(slot.wrapId);
  const container = document.getElementById(slot.containerId);
  if (!wrap || !container) return;

  wrap.classList.remove("hidden");

  if (slot.widgetId !== null && slot.widgetId !== undefined && slot.siteKey === siteKey) {
    return;
  }
  if (slot.rendering) return;
  slot.rendering = true;
  try {
    const turnstile = await _ensureTurnstileScriptLoaded();
    if (!_isTurnstileActive()) {
      wrap.classList.add("hidden");
      return;
    }
    if (!turnstile || typeof turnstile.render !== "function") {
      _setTurnstileStatus(slotKey, "Não foi possível carregar a verificação de segurança. Recarregue a página e tente novamente.");
      return;
    }
    if (slot.widgetId !== null && slot.widgetId !== undefined && typeof turnstile.remove === "function") {
      try {
        turnstile.remove(slot.widgetId);
      } catch {
        // silencioso
      }
      slot.widgetId = null;
      slot.token = "";
    }
    container.innerHTML = "";
    _setTurnstileStatus(slotKey, "");
    slot.siteKey = siteKey;
    slot.token = "";
    slot.widgetId = turnstile.render(container, {
      sitekey: siteKey,
      action: slot.action,
      theme: "light",
      language: "pt-br",
      size: "flexible",
      callback(token) {
        slot.token = String(token || "").trim();
        _setTurnstileStatus(slotKey, "");
      },
      "expired-callback": function () {
        slot.token = "";
        _setTurnstileStatus(slotKey, "Verificação de segurança expirada. Conclua o desafio novamente.");
      },
      "timeout-callback": function () {
        slot.token = "";
        _setTurnstileStatus(slotKey, "Tempo da verificação esgotado. Conclua o desafio novamente.");
      },
      "error-callback": function () {
        slot.token = "";
        _setTurnstileStatus(slotKey, "Falha na verificação de segurança. Tente novamente.");
      },
    });
  } catch {
    slot.token = "";
    _setTurnstileStatus(slotKey, "Não foi possível carregar a verificação de segurança. Verifique sua conexão e tente novamente.");
  } finally {
    slot.rendering = false;
  }
}

function _syncTurnstileWidgets() {
  if (!_isTurnstileActive()) {
    ["signup", "waitlist"].forEach((key) => {
      const slot = turnstileState[key];
      const wrap = document.getElementById(slot.wrapId);
      if (wrap) wrap.classList.add("hidden");
      _setTurnstileStatus(key, "");
      slot.token = "";
      if (
        slot.widgetId !== null &&
        slot.widgetId !== undefined &&
        typeof window !== "undefined" &&
        window.turnstile &&
        typeof window.turnstile.remove === "function"
      ) {
        try {
          window.turnstile.remove(slot.widgetId);
        } catch {
          // silencioso
        }
      }
      slot.widgetId = null;
      slot.siteKey = "";
    });
    return;
  }

  const signupPanel = document.getElementById("authSignupPanel");
  if (signupPanel && signupPanel.classList.contains("hidden")) {
    return;
  }

  const limitReached = !!(publicSignupConfig && publicSignupConfig.signup_limit_reached);
  const showWaitlist = limitReached && !signupBetaFormMode;

  if (showWaitlist && !waitlistSubmittedData) {
    _renderTurnstileWidget("waitlist");
  } else if (!showWaitlist) {
    _renderTurnstileWidget("signup");
  }
}

function _updateSignupSubmitButtonLabel() {
  const btn = document.getElementById("btnSignupSubmit");
  if (!btn) return;
  if (signupValidatedKind === "beta_coupon") {
    btn.textContent = "Criar Conta com Cortesia Beta Gratuita";
  } else if (publicSignupConfig && publicSignupConfig.signup_limit_reached) {
    btn.textContent = "Criar Conta com Convite Beta";
  } else {
    btn.textContent = "Criar Conta e Começar Teste Grátis";
  }
}

function _syncSignupWaitlistVisibility() {
  const limitReached = !!(publicSignupConfig && publicSignupConfig.signup_limit_reached);
  const showWaitlist = limitReached && !signupBetaFormMode;

  document.getElementById("signupWaitlistSection")?.classList.toggle("hidden", !showWaitlist);
  document.getElementById("signupAccountForm")?.classList.toggle("hidden", showWaitlist);
  document.getElementById("signupBackToWaitlistBar")?.classList.toggle("hidden", !(limitReached && signupBetaFormMode));

  const wlForm = document.getElementById("waitlistForm");
  const wlSuccess = document.getElementById("waitlistSuccessCard");
  if (wlForm) wlForm.classList.toggle("hidden", !!waitlistSubmittedData);
  if (wlSuccess) wlSuccess.classList.toggle("hidden", !waitlistSubmittedData);

  const titleEl = document.getElementById("signupPanelTitle");
  if (titleEl) {
    titleEl.textContent = showWaitlist ? "Fila de espera" : "Criar conta grátis";
  }

  const sub = document.getElementById("signupTrialSubtitle");
  if (sub && publicSignupConfig) {
    if (showWaitlist) {
      sub.textContent = "O lote atual foi preenchido — entre na fila de espera para receber prioridade assim que abrir vaga.";
    } else if (limitReached) {
      sub.textContent = "As vagas públicas deste lote foram preenchidas — cadastros com convite beta continuam liberados.";
    } else {
      sub.textContent = `Teste gratuito de ${publicSignupConfig.default_trial_days} dias (até ${publicSignupConfig.default_max_stations_trial} posto(s)) — sem cartão.`;
    }
  }
  _syncTurnstileWidgets();
}

function alternarModoCadastroBeta(showBetaForm) {
  signupBetaFormMode = !!showBetaForm;
  ["signupError", "waitlistError"].forEach((id) => {
    document.getElementById(id)?.classList.add("hidden");
  });
  _syncSignupWaitlistVisibility();
  if (signupBetaFormMode) {
    const promoEl = document.getElementById("signupPromoCode");
    if (promoEl && !promoEl.value && typeof promoEl.focus === "function") {
      promoEl.focus();
    }
  }
}

function switchAuthMode(mode) {
  const panels = {
    login: "authLoginPanel",
    signup: "authSignupPanel",
    forgot: "authForgotPanel",
    reset: "authResetPanel",
  };
  Object.entries(panels).forEach(([k, id]) => {
    document.getElementById(id)?.classList.toggle("hidden", k !== mode);
  });
  ["loginError", "signupError", "waitlistError", "forgotFeedback", "resetFeedback"].forEach((id) => {
    document.getElementById(id)?.classList.add("hidden");
  });
  if (mode === "signup") {
    if (!publicSignupConfig) {
      carregarConfigSignupPublico();
    } else {
      _syncSignupWaitlistVisibility();
    }
  }
}

async function carregarConfigSignupPublico() {
  try {
    const res = await fetch("/api/public/signup-config", noCache);
    if (!res.ok) return;
    publicSignupConfig = await res.json();
    const enabled = !!publicSignupConfig.public_signup_enabled;
    const limitReached = !!publicSignupConfig.signup_limit_reached;
    const supportEmail = (publicSignupConfig.support_email || "suporte@escalalegal.com.br").trim();

    if (!limitReached) {
      signupBetaFormMode = false;
      waitlistSubmittedData = null;
    }

    document.getElementById("signupCtaBox")?.classList.toggle("hidden", !enabled);
    const badge = document.getElementById("signupCtaTrialBadge");
    const ctaText = document.getElementById("signupCtaText");
    const ctaBtn = document.getElementById("signupCtaBtn");
    if (badge) {
      badge.textContent = limitReached ? "Lote atual completo" : `${publicSignupConfig.default_trial_days} dias grátis`;
      badge.classList.toggle("bg-amber-600", limitReached);
      badge.classList.toggle("bg-teal-700", !limitReached);
    }
    if (ctaText) {
      ctaText.textContent = limitReached
        ? "As vagas públicas deste lote foram preenchidas. Entre na nossa fila de espera em segundos ou use seu código de convite beta."
        : "Crie sua organização e monte a primeira escala CLT 5x2 auditada em menos de 3 minutos — sem cartão.";
    }
    if (ctaBtn) {
      ctaBtn.textContent = limitReached ? "Entrar na Fila de Espera / Convite Beta →" : "Criar Conta Grátis →";
    }

    const limitBanner = document.getElementById("signupLimitBanner");
    if (limitBanner) {
      if (limitReached) {
        limitBanner.innerHTML = `
          <div class="font-bold text-amber-950">Vagas do lote atual preenchidas</div>
          <p class="leading-relaxed">O cadastro público atingiu o limite de organizações deste lote. Preencha a fila de espera abaixo ou fale com <a href="mailto:${esc(supportEmail)}" class="font-semibold underline text-amber-950">${esc(supportEmail)}</a>.</p>
          <p class="text-[11px] text-amber-900">Já recebeu um <strong>código de convite beta</strong>? Clique em <em>"Já tenho um código de convite beta"</em> para criar sua conta normalmente.</p>
        `;
        limitBanner.classList.remove("hidden");
      } else {
        limitBanner.innerHTML = "";
        limitBanner.classList.add("hidden");
      }
    }

    const promoLabel = document.getElementById("signupPromoCodeLabel");
    if (promoLabel) {
      promoLabel.textContent = limitReached
        ? "Código de convite beta (necessário para este lote)"
        : "Código de convite / cupom (opcional)";
    }
    const promoWrapper = document.getElementById("signupPromoWrapper");
    if (promoWrapper) {
      promoWrapper.classList.toggle("p-2.5", limitReached);
      promoWrapper.classList.toggle("bg-indigo-50/70", limitReached);
      promoWrapper.classList.toggle("border", limitReached);
      promoWrapper.classList.toggle("border-indigo-200", limitReached);
    }

    _syncSignupWaitlistVisibility();
    _updateSignupSubmitButtonLabel();

    const terms = publicSignupConfig.legal_terms;
    if (terms) {
      const verBadge = document.getElementById("signupTermsVersionBadge");
      if (verBadge) verBadge.textContent = `v${terms.terms_version}`;
      const box = document.getElementById("signupTermsBox");
      if (box) {
        box.innerHTML = (terms.sections || [])
          .map((s) => `<div><div class="font-bold text-slate-900">${esc(s.title)}</div><p class="mt-0.5">${esc(s.body)}</p></div>`)
          .join("");
      }
      const lbl = document.getElementById("signupTermsCheckboxLabel");
      if (lbl && terms.acknowledgment_checkbox_text) lbl.textContent = terms.acknowledgment_checkbox_text;
    }
  } catch {
    // silencioso
  }
}

async function enviarFilaEspera() {
  const errEl = document.getElementById("waitlistError");
  const btn = document.getElementById("btnWaitlistSubmit");
  const successCard = document.getElementById("waitlistSuccessCard");
  if (errEl) errEl.classList.add("hidden");

  const name = (document.getElementById("waitlistName")?.value || "").trim();
  const stationName = (document.getElementById("waitlistStationName")?.value || "").trim();
  const email = (document.getElementById("waitlistEmail")?.value || "").trim();
  const whatsapp = (document.getElementById("waitlistWhatsapp")?.value || "").trim();

  if (name.length < 2 || stationName.length < 2 || !email) {
    if (errEl) {
      errEl.textContent = "Preencha seu nome, o nome do posto e um e-mail válido.";
      errEl.classList.remove("hidden");
    }
    return;
  }

  const turnstileToken = _getTurnstileToken("waitlist");
  if (_isTurnstileActive() && !turnstileToken) {
    if (errEl) {
      errEl.textContent = TURNSTILE_REQUIRED_MSG;
      errEl.classList.remove("hidden");
    }
    if (turnstileState.waitlist.widgetId === null || turnstileState.waitlist.widgetId === undefined) {
      _renderTurnstileWidget("waitlist");
    }
    return;
  }

  if (btn) {
    btn.disabled = true;
    btn.textContent = "Enviando...";
  }
  try {
    const res = await fetch("/api/public/waitlist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        station_name: stationName,
        email,
        whatsapp,
        source: "signup_limit",
        turnstile_token: turnstileToken,
      }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      _resetTurnstileWidget("waitlist");
      if (errEl) {
        errEl.textContent = extractApiError(body, `Não foi possível registrar seu interesse (HTTP ${res.status}).`);
        errEl.classList.remove("hidden");
      }
      return;
    }
    _resetTurnstileWidget("waitlist");
    waitlistSubmittedData = body;
    const supportEmail = (body.support_email || publicSignupConfig?.support_email || "suporte@escalalegal.com.br").trim();
    const lead = body.lead || { name, station_name: stationName, email, whatsapp };
    if (successCard) {
      successCard.innerHTML = `
        <div class="flex items-center gap-2 font-bold text-emerald-950 text-sm">
          <span>&#10003;</span>
          <span>Você está na fila de espera!</span>
        </div>
        <p class="leading-relaxed text-emerald-900">${esc(body.message || "Recebemos seus dados e entraremos em contato assim que uma nova vaga abrir.")}</p>
        <div class="rounded-lg bg-white/80 border border-emerald-200 p-2.5 text-[11px] text-slate-700 space-y-0.5">
          <div><strong>Nome:</strong> ${esc(lead.name || name)}</div>
          <div><strong>Posto:</strong> ${esc(lead.station_name || stationName)}</div>
          <div><strong>E-mail:</strong> ${esc(lead.email || email)}</div>
          ${lead.whatsapp ? `<div><strong>WhatsApp:</strong> ${esc(lead.whatsapp)}</div>` : ""}
        </div>
        <p class="text-[11px] text-emerald-900">Precisa falar com nossa equipe antes? Escreva para <a href="mailto:${esc(supportEmail)}" class="font-semibold underline text-emerald-950">${esc(supportEmail)}</a>.</p>
        <button type="button" onclick="switchAuthMode('login')"
          class="w-full bg-white hover:bg-emerald-100 border border-emerald-300 text-emerald-950 font-semibold py-2 rounded-lg text-xs transition cursor-pointer">
          Voltar para o Login
        </button>
      `;
    }
    _syncSignupWaitlistVisibility();
  } catch {
    _resetTurnstileWidget("waitlist");
    if (errEl) {
      errEl.textContent = "Erro de conexão ao enviar seus dados. Tente novamente.";
      errEl.classList.remove("hidden");
    }
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Entrar na fila de espera";
    }
  }
}

function _getInviteCodeFromUrl() {
  try {
    const search = (typeof location !== "undefined" && location && location.search) || "";
    if (!search || typeof URLSearchParams !== "function") return "";
    const params = new URLSearchParams(search);
    return (params.get("convite") || params.get("cupom") || "").trim().toUpperCase();
  } catch {
    return "";
  }
}

async function validarCupomSignup() {
  const input = document.getElementById("signupPromoCode");
  const fb = document.getElementById("signupPromoFeedback");
  const code = (input?.value || "").trim().toUpperCase();
  if (!fb) return;
  if (!code) {
    signupValidatedKind = "";
    fb.classList.add("hidden");
    _updateSignupSubmitButtonLabel();
    return;
  }
  const res = await fetch(`/api/public/promo/${encodeURIComponent(code)}`, noCache);
  const body = await res.json().catch(() => ({}));
  fb.classList.remove(
    "hidden",
    "bg-emerald-50",
    "text-emerald-800",
    "border",
    "border-emerald-200",
    "bg-indigo-50",
    "text-indigo-900",
    "border-indigo-200",
    "bg-amber-50",
    "text-amber-900",
    "border-amber-200",
    "bg-red-50",
    "text-red-700",
    "border-red-200"
  );
  if (!res.ok) {
    signupValidatedKind = "";
    fb.classList.add("bg-red-50", "text-red-700", "border", "border-red-200");
    fb.textContent = extractApiError(body, "Código de convite ou cupom inválido.");
    _updateSignupSubmitButtonLabel();
    return;
  }
  if (body.kind === "beta_coupon") {
    signupValidatedKind = "beta_coupon";
    fb.classList.add("bg-indigo-50", "text-indigo-900", "border", "border-indigo-200");
    const planLbl = body.plan === "rede" ? "Rede" : body.plan === "corporativo" ? "Corporativo" : "Posto Único";
    fb.textContent = `Convite Beta ${body.code} válido! Cortesia gratuita de ${body.complimentary_days} dias no plano ${planLbl} (até ${body.max_stations} posto(s)) — acesso completo imediato, sem cartão.`;
    _updateSignupSubmitButtonLabel();
    return;
  }
  signupValidatedKind = "promo_campaign";
  if (publicSignupConfig && publicSignupConfig.signup_limit_reached) {
    const supportEmail = (publicSignupConfig.support_email || "suporte@escalalegal.com.br").trim();
    fb.classList.add("bg-amber-50", "text-amber-900", "border", "border-amber-200");
    fb.textContent = `Cupom promocional ${body.code} encontrado, mas o lote público atual está cheio. Apenas códigos de convite beta liberam cadastro agora — fale com ${supportEmail}.`;
    _updateSignupSubmitButtonLabel();
    return;
  }
  fb.classList.add("bg-emerald-50", "text-emerald-800", "border", "border-emerald-200");
  const extras = [];
  if (body.extra_trial_days > 0) extras.push(`+${body.extra_trial_days} dias (total ${body.total_trial_days} dias de trial)`);
  if (body.discount_percent > 0) extras.push(`${body.discount_percent}% de desconto`);
  if (body.grant_max_stations) extras.push(`até ${body.grant_max_stations} postos`);
  fb.textContent = `Cupom ${body.code} válido! ${extras.join(" • ") || body.description || "Benefício aplicado."}`;
  _updateSignupSubmitButtonLabel();
}

async function fazerSignup() {
  const err = document.getElementById("signupError");
  const btn = document.getElementById("btnSignupSubmit");
  err.classList.add("hidden");
  const accepted = !!document.getElementById("signupAcceptTerms")?.checked;
  if (!accepted) {
    err.textContent = "É obrigatório ler e aceitar o Marco Legal e os Termos de Uso para criar a conta.";
    err.classList.remove("hidden");
    return;
  }
  const turnstileToken = _getTurnstileToken("signup");
  if (_isTurnstileActive() && !turnstileToken) {
    err.textContent = TURNSTILE_REQUIRED_MSG;
    err.classList.remove("hidden");
    if (turnstileState.signup.widgetId === null || turnstileState.signup.widgetId === undefined) {
      _renderTurnstileWidget("signup");
    }
    return;
  }
  btn.disabled = true;
  btn.textContent = "Criando sua conta...";
  try {
    const codeVal = (document.getElementById("signupPromoCode").value || "").trim().toUpperCase();
    const res = await fetch("/api/signup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        organization_name: document.getElementById("signupOrgName").value.trim(),
        station_name: document.getElementById("signupStationName").value.trim(),
        station_code: document.getElementById("signupStationCode").value.trim(),
        username: document.getElementById("signupUsername").value.trim(),
        email: document.getElementById("signupEmail").value.trim(),
        password: document.getElementById("signupPassword").value,
        promo_code: codeVal,
        invite_code: codeVal,
        accepted_terms: true,
        terms_version: publicSignupConfig?.active_terms_version || null,
        turnstile_token: turnstileToken,
      }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      _resetTurnstileWidget("signup");
      err.textContent = extractApiError(body, `Não foi possível concluir o cadastro (HTTP ${res.status}).`);
      err.classList.remove("hidden");
      if (res.status === 403) {
        await carregarConfigSignupPublico();
      }
      return;
    }
    _resetTurnstileWidget("signup");
    if (body.complimentary_active) {
      const untilTxt = body.complimentary_until ? ` válida até ${formatBR(body.complimentary_until)}` : "";
      showToast(`Bem-vindo! Cortesia Beta ativada${untilTxt} — acesso completo liberado sem cartão.`, "success", 6000);
    } else {
      showToast(`Bem-vindo! Organização criada com ${body.trial_days} dias de teste gratuito.`, "success");
    }
    await init();
  } catch {
    _resetTurnstileWidget("signup");
    err.textContent = "Erro de conexão ao criar conta. Tente novamente.";
    err.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    _updateSignupSubmitButtonLabel();
  }
}

async function solicitarRecuperacaoSenha() {
  const fb = document.getElementById("forgotFeedback");
  const btn = document.getElementById("btnForgotSubmit");
  fb.classList.add("hidden");
  btn.disabled = true;
  btn.textContent = "Enviando...";
  try {
    const res = await fetch("/api/auth/forgot-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ identifier: document.getElementById("forgotIdentifier").value.trim() }),
    });
    const body = await res.json().catch(() => ({}));
    fb.classList.remove("hidden", "bg-red-50", "text-red-700", "border-red-200", "bg-emerald-50", "text-emerald-800", "border-emerald-200", "border");
    if (!res.ok) {
      fb.classList.add("bg-red-50", "text-red-700", "border", "border-red-200");
      fb.textContent = extractApiError(body, "Erro ao solicitar recuperação.");
      return;
    }
    fb.classList.add("bg-emerald-50", "text-emerald-800", "border", "border-emerald-200");
    fb.textContent = body.message || "Instruções enviadas para o e-mail cadastrado.";
  } catch {
    fb.classList.remove("hidden");
    fb.classList.add("bg-red-50", "text-red-700", "border", "border-red-200");
    fb.textContent = "Erro de conexão com o servidor.";
  } finally {
    btn.disabled = false;
    btn.textContent = "Enviar Instruções de Recuperação";
  }
}

async function confirmarRedefinicaoSenha() {
  const fb = document.getElementById("resetFeedback");
  const btn = document.getElementById("btnResetSubmit");
  const token = document.getElementById("resetToken").value.trim();
  const pw = document.getElementById("resetNewPassword").value;
  const confirmPw = document.getElementById("resetConfirmPassword").value;
  fb.classList.add("hidden");
  fb.classList.remove("bg-red-50", "text-red-700", "border-red-200", "bg-emerald-50", "text-emerald-800", "border-emerald-200", "border");

  if (pw !== confirmPw) {
    fb.classList.remove("hidden");
    fb.classList.add("bg-red-50", "text-red-700", "border", "border-red-200");
    fb.textContent = "As senhas informadas não coincidem.";
    return;
  }
  btn.disabled = true;
  btn.textContent = "Redefinindo...";
  try {
    const res = await fetch("/api/auth/reset-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token, new_password: pw }),
    });
    const body = await res.json().catch(() => ({}));
    fb.classList.remove("hidden");
    if (!res.ok) {
      fb.classList.add("bg-red-50", "text-red-700", "border", "border-red-200");
      fb.textContent = extractApiError(body, "Não foi possível redefinir a senha.");
      return;
    }
    fb.classList.add("bg-emerald-50", "text-emerald-800", "border", "border-emerald-200");
    fb.textContent = body.message || "Senha redefinida com sucesso!";
    if (
      typeof history !== "undefined" &&
      typeof history.replaceState === "function" &&
      ((location.hash || "").includes("reset-token=") || (location.search || "").includes("token="))
    ) {
      history.replaceState(null, "", location.pathname || "/app");
    }
    setTimeout(() => switchAuthMode("login"), 1600);
  } catch {
    fb.classList.remove("hidden");
    fb.classList.add("bg-red-50", "text-red-700", "border", "border-red-200");
    fb.textContent = "Erro de conexão com o servidor.";
  } finally {
    btn.disabled = false;
    btn.textContent = "Redefinir Senha";
  }
}

async function abrirModalAceiteLegalObrigatorio() {
  const modal = document.getElementById("legalAcceptModal");
  if (!modal) return;
  const res = await fetch("/api/legal/terms", noCache);
  const terms = res.ok ? await res.json() : null;
  const ver = terms?.terms_version || currentUser?.active_terms_version || "2026.1";
  document.getElementById("legalModalVersionBadge").textContent = `v${ver}`;
  document.getElementById("legalModalTitle").textContent = terms?.title || "Termos de Uso e Marco Legal Trabalhista";
  const prevVer = currentUser?.accepted_terms_version;
  document.getElementById("legalModalSubtitle").textContent = prevVer
    ? `Os termos foram atualizados da versão ${prevVer} para a versão ${ver}. Leia e confirme o novo aceite para continuar operando.`
    : `Primeiro acesso: leia o Marco Legal e confirme sua ciência para liberar o acesso operacional à plataforma.`;
  const bodyEl = document.getElementById("legalModalBody");
  bodyEl.innerHTML = (terms?.sections || [])
    .map(
      (s) => `
      <div class="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-1">
        <div class="font-bold text-slate-900">${esc(s.title)}</div>
        <p class="text-slate-700">${esc(s.body)}</p>
      </div>
    `
    )
    .join("");
  const cb = document.getElementById("legalModalCheckbox");
  if (cb) cb.checked = false;
  document.getElementById("legalModalCheckboxText").textContent =
    terms?.acknowledgment_checkbox_text ||
    `Li e aceito integralmente os Termos de Uso e Marco Legal (versão ${ver}).`;
  modal.dataset.termsVersion = ver;
  modal.classList.remove("hidden");
}

async function confirmarAceiteTermosModal() {
  const modal = document.getElementById("legalAcceptModal");
  const cb = document.getElementById("legalModalCheckbox");
  const btn = document.getElementById("btnConfirmLegalAccept");
  if (!cb?.checked) {
    showToast("Marque a caixa de ciência para aceitar os termos e liberar o acesso.", "warning");
    return;
  }
  btn.disabled = true;
  btn.textContent = "Registrando aceite...";
  try {
    const res = await fetch("/api/legal/accept", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ accepted: true, terms_version: modal?.dataset.termsVersion || null }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(body, "Erro ao registrar aceite legal."), "error");
      return;
    }
    modal.classList.add("hidden");
    showToast(`Aceite da versão ${body.terms_version} registrado com sucesso!`, "success");
    await init();
  } finally {
    btn.disabled = false;
    btn.textContent = "Li e Aceito — Liberar Acesso";
  }
}

function exibirTelaContaSuspensa(user) {
  const el = document.getElementById("suspendedView");
  if (!el) return;
  const org = user.organization || {};
  document.getElementById("suspendedOrgName").textContent = org.name || "Organização";
  document.getElementById("suspendedReasonBox").innerHTML = `
    <div class="font-bold text-red-950 mb-1">Motivo informado:</div>
    <div>${esc(org.suspended_reason || "Conta suspensa pela administração da plataforma.")}</div>
    ${org.suspended_at ? `<div class="text-[11px] text-red-700 mt-2">Suspensa em: ${esc(formatDateTimeBR(org.suspended_at))}</div>` : ""}
  `;
  document.getElementById("suspendedSupportText").textContent = `Para regularização ou reativação, entre em contato com ${user.support_email || "suporte@escalalegal.com.br"}.`;
  el.classList.remove("hidden");
}

function renderSidebarOrgCard() {
  const card = document.getElementById("sidebarOrgCard");
  if (!card || !currentUser?.organization) return;
  const org = currentUser.organization;
  document.getElementById("sidebarOrgName").textContent = org.name || "Organização";
  const mode = org.billing_mode || org.status || "trial";
  const modeBadges = {
    complimentary: {
      text:
        org.complimentary_days_remaining !== null && org.complimentary_days_remaining !== undefined
          ? `Cortesia Beta • ${org.complimentary_days_remaining}d`
          : "Cortesia Beta",
      cls: org.complimentary_expiring_soon
        ? "bg-amber-500/20 text-amber-200 border-amber-400/40"
        : "bg-indigo-500/25 text-indigo-200 border-indigo-400/40",
    },
    asaas_active: { text: "Assinatura Ativa", cls: "bg-emerald-500/20 text-emerald-200 border-emerald-400/30" },
    active: { text: "Ativo", cls: "bg-emerald-500/20 text-emerald-200 border-emerald-400/30" },
    complimentary_expired: { text: "Cortesia expirada", cls: "bg-amber-500/20 text-amber-200 border-amber-400/30" },
    trial: {
      text: org.trial_expired
        ? "Trial expirado"
        : org.trial_days_remaining !== null && org.trial_days_remaining !== undefined
          ? `Trial • ${org.trial_days_remaining}d`
          : "Trial",
      cls: org.trial_expired ? "bg-red-500/20 text-red-200 border-red-400/30" : "bg-amber-500/20 text-amber-200 border-amber-400/30",
    },
    past_due: { text: "Inadimplente", cls: "bg-amber-500/20 text-amber-200 border-amber-400/30" },
    suspended: { text: "Suspenso", cls: "bg-red-500/20 text-red-200 border-red-400/30" },
  };
  const st = modeBadges[mode] || modeBadges.trial;
  const limitExempt = isStationLimitExempt();
  document.getElementById("sidebarOrgMeta").innerHTML = `
    <span class="px-1.5 py-0.5 rounded border font-bold ${st.cls}">${esc(st.text)}</span>
    <span class="uppercase">${esc(org.plan || "trial")}</span>
    <span>${limitExempt ? "• postos ilimitados (Superadmin)" : `• até ${org.max_stations} posto(s)`}</span>
  `;
  const btnBill = document.getElementById("btnSidebarBilling");
  if (btnBill) {
    if (limitExempt) {
      btnBill.textContent = "Plano & Assinatura";
    } else if (mode === "trial" || mode === "past_due" || mode === "complimentary_expired") {
      btnBill.textContent = mode === "past_due" ? "Regularizar Assinatura" : "Assinar Plano";
    } else if (mode === "complimentary") {
      btnBill.textContent = org.complimentary_expiring_soon ? "Cortesia vencendo • Ver plano" : "Cortesia Beta • Ver plano";
    } else {
      btnBill.textContent = "Plano & Assinatura";
    }
  }
  card.classList.toggle("hidden", isSuperadminUser());
  renderBillingTrialBanners();
}

let betaFeedbackSelectedRating = 0;
let betaFeedbackSelectedIntent = "talvez";
let betaFeedbackTriggerContext = "manual";
let betaFeedbackDismissedSession = false;
let billingExpiredModalDismissedSession = false;
let pendingFirstPublishFeedbackPrompt = false;
let pendingPostLoginFeedbackDeepLink = false;

function _readSessionFlag(key) {
  try {
    if (typeof sessionStorage !== "undefined" && sessionStorage && typeof sessionStorage.getItem === "function") {
      return sessionStorage.getItem(key) === "1";
    }
  } catch {
    // ignore storage errors
  }
  return false;
}

function _writeSessionFlag(key, val) {
  try {
    if (typeof sessionStorage !== "undefined" && sessionStorage) {
      if (val && typeof sessionStorage.setItem === "function") {
        sessionStorage.setItem(key, "1");
      } else if (!val && typeof sessionStorage.removeItem === "function") {
        sessionStorage.removeItem(key);
      }
    }
  } catch {
    // ignore storage errors
  }
}

function isBillingExpiredLock() {
  if (!currentUser || isSuperadminUser()) return false;
  const org = currentUser.organization || {};
  if (org.status === "suspended") return false;
  if (typeof currentUser.billing_expired_lock === "boolean") {
    return currentUser.billing_expired_lock;
  }
  const mode = org.billing_mode || org.status || "";
  if (org.status === "active" || mode === "active" || mode === "asaas_active" || mode === "complimentary") {
    return false;
  }
  return Boolean(
    org.status === "past_due" ||
      mode === "past_due" ||
      (org.status === "trial" && org.trial_expired) ||
      mode === "complimentary_expired" ||
      org.complimentary_expired
  );
}

function _hasSubmittedBetaFeedback() {
  return Boolean(currentUser && currentUser.beta_feedback_submitted);
}

function _wasFeedbackPromptDismissed() {
  return betaFeedbackDismissedSession || _readSessionFlag("beta_feedback_dismissed_session");
}

function _canAutoPromptBetaFeedback() {
  if (!currentUser || isSuperadminUser()) return false;
  if (currentUser.organization?.status === "suspended") return false;
  if (_hasSubmittedBetaFeedback()) return false;
  if (_wasFeedbackPromptDismissed()) return false;
  return true;
}

function renderBillingTrialBanners() {
  const countdownEl = document.getElementById("trialCountdownBanner");
  const countdownText = document.getElementById("trialCountdownText");
  const countdownSubBtn = document.getElementById("btnTrialCountdownSubscribe");
  const countdownFbBtn = document.getElementById("btnTrialCountdownFeedback");
  const expiredEl = document.getElementById("billingExpiredBanner");
  const expiredText = document.getElementById("billingExpiredBannerText");
  const expiredFbBtn = document.getElementById("btnExpiredBannerFeedback");
  const sidebarFbBtn = document.getElementById("btnSidebarBetaFeedback");
  const sidebarFbLbl = document.getElementById("lblSidebarBetaFeedback");

  const isClient = Boolean(currentUser && !isSuperadminUser());
  if (sidebarFbBtn) {
    sidebarFbBtn.classList.toggle("hidden", !isClient);
  }
  if (sidebarFbLbl && isClient) {
    sidebarFbLbl.textContent = _hasSubmittedBetaFeedback() ? "Feedback enviado ✓" : "Avaliar Beta";
  }

  if (!isClient || currentUser?.organization?.status === "suspended") {
    countdownEl?.classList.add("hidden");
    expiredEl?.classList.add("hidden");
    return;
  }

  const org = currentUser.organization || {};
  const mode = org.billing_mode || org.status || "";
  const feedbackSubmitted = _hasSubmittedBetaFeedback();

  if (isBillingExpiredLock()) {
    countdownEl?.classList.add("hidden");
    if (expiredEl) {
      if (expiredText) {
        expiredText.textContent =
          mode === "past_due" || org.status === "past_due"
            ? "Sua assinatura está pendente ou cancelada. Regularize o pagamento em Plano & Assinatura para voltar a gerar e publicar escalas."
            : mode === "complimentary_expired" || org.complimentary_expired
              ? "Sua Cortesia Beta terminou. Seu histórico continua disponível para consulta; efetive uma assinatura para gerar, editar, publicar ou exportar escalas."
              : "Seu período de teste gratuito terminou. Seu histórico continua disponível para consulta; efetive uma assinatura para gerar, editar, publicar ou exportar escalas.";
      }
      if (expiredFbBtn) expiredFbBtn.classList.toggle("hidden", feedbackSubmitted);
      expiredEl.classList.remove("hidden");
    }
    return;
  }

  expiredEl?.classList.add("hidden");

  let showCountdown = false;
  let countdownMsg = "";
  let isComp = false;

  if (mode === "trial" && !org.trial_expired) {
    const rawDays = currentUser.trial_days_remaining !== undefined && currentUser.trial_days_remaining !== null
      ? currentUser.trial_days_remaining
      : org.trial_days_remaining;
    if (rawDays !== null && rawDays !== undefined && Number.isFinite(Number(rawDays))) {
      const days = Math.max(0, Math.floor(Number(rawDays)));
      if (days <= 5) {
        showCountdown = true;
        countdownMsg =
          days === 0
            ? "Seu período de teste gratuito termina hoje. Efetive sua assinatura para continuar operando sem interrupção."
            : days === 1
              ? "Falta 1 dia para o fim do seu período de teste gratuito. Efetive agora para não interromper a operação do posto."
              : `Faltam ${days} dias para o fim do seu período de teste gratuito. Efetive agora para continuar operando sem interrupção.`;
      }
    }
  } else if (mode === "complimentary") {
    const rawDays = currentUser.complimentary_days_remaining !== undefined && currentUser.complimentary_days_remaining !== null
      ? currentUser.complimentary_days_remaining
      : org.complimentary_days_remaining;
    if (rawDays !== null && rawDays !== undefined && Number.isFinite(Number(rawDays))) {
      const days = Math.max(0, Math.floor(Number(rawDays)));
      if (days <= 5) {
        showCountdown = true;
        isComp = true;
        countdownMsg =
          days === 0
            ? "Sua Cortesia Beta termina hoje. Efetive sua assinatura para manter o posto liberado sem interrupção."
            : days === 1
              ? "Falta 1 dia para o fim da sua Cortesia Beta. Efetive sua assinatura para continuar sem interrupção."
              : `Faltam ${days} dias para o fim da sua Cortesia Beta. Efetive sua assinatura para continuar sem interrupção.`;
      }
    }
  }

  if (countdownEl) {
    if (showCountdown) {
      if (countdownText) countdownText.textContent = countdownMsg;
      if (countdownSubBtn) {
        countdownSubBtn.setAttribute("onclick", `abrirModalAssinatura(${isComp ? "true" : "false"})`);
      }
      if (countdownFbBtn) countdownFbBtn.classList.toggle("hidden", feedbackSubmitted);
      countdownEl.classList.remove("hidden");
    } else {
      countdownEl.classList.add("hidden");
    }
  }
}

function abrirModalBillingExpirado(customDetail = "") {
  if (!currentUser || isSuperadminUser()) return;
  const modal = document.getElementById("billingExpiredModal");
  if (!modal) return;
  const org = currentUser.organization || {};
  const isPastDue = org.status === "past_due" || org.billing_mode === "past_due";
  const isComp = !isPastDue && (org.billing_mode === "complimentary_expired" || Boolean(org.complimentary_expired));
  const titleEl = document.getElementById("billingExpiredModalTitle");
  const descEl = document.getElementById("billingExpiredModalDesc");
  const fbBtn = document.getElementById("btnExpiredModalFeedback");
  if (titleEl) {
    titleEl.textContent = isPastDue
      ? "Assinatura pendente ou cancelada"
      : isComp
        ? "Sua Cortesia Beta foi encerrada"
        : "Seu período de teste terminou";
  }
  if (descEl) {
    descEl.textContent =
      (customDetail || "").trim() ||
      (isPastDue
        ? "Sua assinatura está pendente ou cancelada. Seu histórico continua disponível para consulta; regularize o pagamento em Plano & Assinatura para voltar a gerar e publicar escalas."
        : isComp
          ? "Sua Cortesia Beta chegou ao fim. Todas as escalas e laudos já gerados continuam disponíveis no seu histórico para consulta."
          : "Seu período de teste gratuito chegou ao fim. Todas as escalas e laudos já gerados continuam disponíveis no seu histórico para consulta.");
  }
  if (fbBtn) {
    fbBtn.classList.toggle("hidden", _hasSubmittedBetaFeedback());
  }
  modal.classList.remove("hidden");
}

function fecharModalBillingExpirado() {
  billingExpiredModalDismissedSession = true;
  document.getElementById("billingExpiredModal")?.classList.add("hidden");
}

function abrirAssinaturaPeloModalExpirado() {
  fecharModalBillingExpirado();
  abrirModalAssinatura(false);
}

function abrirFeedbackPeloModalExpirado() {
  fecharModalBillingExpirado();
  abrirModalFeedbackBeta("trial_expired");
}

function tratarErro402Vencimento(res, data) {
  if (!res || res.status !== 402 || isSuperadminUser()) return false;
  const detail = extractApiError(data, "");
  if (/^Limite do plano atingido/i.test(detail)) {
    showToast(detail, "warning");
    return true;
  }
  if (currentUser) {
    currentUser.billing_expired_lock = true;
  }
  renderBillingTrialBanners();
  abrirModalBillingExpirado(detail);
  return true;
}

function selecionarNotaFeedbackBeta(rating) {
  const val = Math.max(1, Math.min(5, Number(rating) || 0));
  betaFeedbackSelectedRating = val;
  document.querySelectorAll(".beta-rating-btn").forEach((btn) => {
    const r = Number(btn.dataset?.rating || btn.getAttribute("data-rating") || 0);
    const active = r === val;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

function selecionarIntencaoFeedbackBeta(intent) {
  const norm = ["sim", "talvez", "nao"].includes(intent) ? intent : "talvez";
  betaFeedbackSelectedIntent = norm;
  document.querySelectorAll(".beta-intent-btn").forEach((btn) => {
    const it = btn.dataset?.intent || btn.getAttribute("data-intent") || "";
    const active = it === norm;
    btn.classList.toggle("active-sim", active && norm === "sim");
    btn.classList.toggle("active-talvez", active && norm === "talvez");
    btn.classList.toggle("active-nao", active && norm === "nao");
    btn.setAttribute("aria-pressed", String(active));
  });
}

function abrirModalFeedbackBeta(triggerContext = "manual") {
  if (!currentUser || isSuperadminUser()) return;
  const modal = document.getElementById("betaFeedbackModal");
  if (!modal) return;
  const validTriggers = ["first_publish", "trial_ending", "trial_expired", "manual", "email_link"];
  betaFeedbackTriggerContext = validTriggers.includes(triggerContext) ? triggerContext : "manual";
  betaFeedbackSelectedRating = 0;
  document.querySelectorAll(".beta-rating-btn").forEach((btn) => {
    btn.classList.remove("active");
    btn.setAttribute("aria-pressed", "false");
  });
  selecionarIntencaoFeedbackBeta("talvez");
  const bestEl = document.getElementById("betaFbBestPart");
  const blockEl = document.getElementById("betaFbBlocker");
  if (bestEl) bestEl.value = "";
  if (blockEl) blockEl.value = "";
  modal.classList.remove("hidden");
}

function fecharModalFeedbackBeta(dismissed = false) {
  const modal = document.getElementById("betaFeedbackModal");
  if (modal) modal.classList.add("hidden");
  if (dismissed) {
    betaFeedbackDismissedSession = true;
    _writeSessionFlag("beta_feedback_dismissed_session", true);
  }
}

function maybePromptFeedbackAfterFirstPublish() {
  if (!_canAutoPromptBetaFeedback()) return false;
  abrirModalFeedbackBeta("first_publish");
  return true;
}

async function enviarFeedbackBeta() {
  if (!betaFeedbackSelectedRating || betaFeedbackSelectedRating < 1 || betaFeedbackSelectedRating > 5) {
    showToast("Escolha uma nota de 1 a 5 para enviar seu feedback.", "warning");
    return;
  }
  const btn = document.getElementById("btnBetaFeedbackSubmit");
  if (btn) btn.disabled = true;
  try {
    const payload = {
      rating: betaFeedbackSelectedRating,
      would_subscribe: betaFeedbackSelectedIntent || "talvez",
      best_part: (document.getElementById("betaFbBestPart")?.value || "").trim(),
      improvement_or_blocker: (document.getElementById("betaFbBlocker")?.value || "").trim(),
      trigger_context: betaFeedbackTriggerContext || "manual",
      station_id: currentStationId || null,
    };
    const res = await fetch("/api/beta-feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(body, "Não foi possível enviar seu feedback."), "error");
      return;
    }
    if (currentUser) {
      currentUser.beta_feedback_submitted = true;
    }
    if (billingStatusCache) {
      billingStatusCache.beta_feedback_submitted = true;
    }
    fecharModalFeedbackBeta(false);
    renderBillingTrialBanners();
    showToast("Muito obrigado pelo feedback! Sua opinião ajuda a evoluir o Escala Legal.", "success", 6000);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function resolveInitialAuthRoute() {
  const rawHash = (location.hash || "").replace(/^#/, "");
  const rawSearch = (location.search || "").replace(/^\?/, "");
  const hashResetMatch = rawHash.match(/(?:^|&)reset-token=([^&]+)/);
  if (hashResetMatch && hashResetMatch[1]) {
    return { mode: "reset", token: decodeURIComponent(hashResetMatch[1]), promo: "" };
  }

  let searchMode = "";
  let searchToken = "";
  let searchPromo = "";
  if (rawSearch && typeof URLSearchParams === "function") {
    const params = new URLSearchParams(rawSearch);
    searchMode = (params.get("mode") || "").trim().toLowerCase();
    searchToken = (params.get("reset-token") || params.get("token") || "").trim();
    searchPromo = (
      params.get("convite") ||
      params.get("cupom") ||
      params.get("promo") ||
      params.get("invite") ||
      ""
    ).trim().toUpperCase();
  }

  if (searchToken) {
    return { mode: "reset", token: searchToken, promo: "" };
  }

  const normalizedHash = rawHash.split("&")[0].trim().toLowerCase();
  const target = normalizedHash || searchMode;
  if (target === "signup" || target === "cadastro" || (!target && searchPromo)) {
    return { mode: "signup", token: "", promo: searchPromo };
  }
  if (target === "forgot" || target === "recuperar") {
    return { mode: "forgot", token: "", promo: "" };
  }
  if (target === "reset") {
    return { mode: "reset", token: "", promo: "" };
  }
  return { mode: "login", token: "", promo: "" };
}

async function init() {
  document.getElementById("legalAcceptModal")?.classList.add("hidden");
  document.getElementById("suspendedView")?.classList.add("hidden");
  document.getElementById("billingExpiredModal")?.classList.add("hidden");

  const initialHashNorm = (location.hash || "").trim().toLowerCase();
  if (initialHashNorm === "#feedback") {
    pendingPostLoginFeedbackDeepLink = true;
    _writeSessionFlag("beta_feedback_deeplink", true);
  }

  const res = await fetch("/api/me", noCache);
  if (!res.ok) {
    stopBillingStatusPolling();
    currentUser = null;
    document.getElementById("loginView").classList.remove("hidden");
    document.getElementById("appShell").classList.add("hidden");
    await carregarConfigSignupPublico();
    const route = resolveInitialAuthRoute();
    const inviteCode = route.promo || _getInviteCodeFromUrl();
    if (route.mode === "reset") {
      switchAuthMode("reset");
      const tkEl = document.getElementById("resetToken");
      if (tkEl && route.token) tkEl.value = route.token;
    } else if (route.mode === "signup" && publicSignupConfig?.public_signup_enabled !== false) {
      signupBetaFormMode = !!inviteCode;
      switchAuthMode("signup");
      const promoEl = document.getElementById("signupPromoCode");
      if (promoEl && inviteCode) {
        promoEl.value = inviteCode;
        await validarCupomSignup();
      }
    } else if (route.mode === "forgot") {
      switchAuthMode("forgot");
    } else {
      switchAuthMode("login");
    }
    return;
  }

  currentUser = await res.json();
  const wantsFeedbackDeepLink =
    initialHashNorm === "#feedback" ||
    pendingPostLoginFeedbackDeepLink ||
    _readSessionFlag("beta_feedback_deeplink");

  if (
    typeof history !== "undefined" &&
    typeof history.replaceState === "function" &&
    ((location.hash || "").match(/^#(signup|cadastro|login|forgot|reset|reset-token=|feedback)/i) || (location.search || "").includes("mode="))
  ) {
    history.replaceState(null, "", location.pathname || "/app");
  }
  document.getElementById("loginView").classList.add("hidden");
  document.getElementById("appShell").classList.remove("hidden");

  document.getElementById("lblUser").textContent = currentUser.username;
  document.getElementById("lblRole").textContent = currentUser.role;
  document.getElementById("userAvatar").textContent = (currentUser.username || "U").slice(0, 1).toUpperCase();
  document.getElementById("defaultPwBanner").classList.toggle("hidden", !currentUser.must_change_password);
  renderSidebarOrgCard();

  if (currentUser.must_change_password) {
    abrirModalTrocarSenha({ forced: true });
    return;
  }

  if (!isSuperadminUser() && currentUser.organization?.status === "suspended") {
    exibirTelaContaSuspensa(currentUser);
    return;
  }

  if (currentUser.legal_acceptance_required) {
    await abrirModalAceiteLegalObrigatorio();
    return;
  }

  const isSuper = isSuperadminUser();
  const canEdit = !isSuper && canEditCurrent();
  const isAdmin = !isSuper && isAdminUser();
  document.getElementById("sidebarStationSelector")?.classList.toggle("hidden", isSuper);
  document.getElementById("navOperationalSection")?.classList.toggle("hidden", isSuper);
  document.getElementById("nav-wizard")?.classList.toggle("hidden", !canEdit);
  document.getElementById("nav-absences")?.classList.toggle("hidden", !canEdit);
  document.getElementById("nav-team")?.classList.toggle("hidden", !canEdit);
  document.getElementById("navAdminSection")?.classList.toggle("hidden", !isAdmin);
  const navSuperSec = document.getElementById("navSuperadminSection");
  if (navSuperSec) {
    navSuperSec.classList.toggle("hidden", !isSuper);
    navSuperSec.classList.toggle("pt-4", !isSuper);
    navSuperSec.classList.toggle("pt-1", isSuper);
  }
  document.getElementById("btnSidebarSupport")?.classList.toggle("hidden", isSuper);
  document.getElementById("btnQuickMedicalLeave")?.classList.toggle("hidden", !canEdit);
  document.getElementById("btnToggleManualEdit")?.classList.toggle("hidden", !canEdit);
  const ovManageBtn = document.getElementById("ovManageTeamBtn");
  if (ovManageBtn) ovManageBtn.classList.toggle("hidden", !canEdit);

  if (isSuper) {
    stopBillingStatusPolling();
    stations = [];
    currentStationId = null;
    if (wantsFeedbackDeepLink) {
      pendingPostLoginFeedbackDeepLink = false;
      _writeSessionFlag("beta_feedback_deeplink", false);
    }
    navigateTo("superadmin");
    return;
  }

  await carregarPostos();
  if (isAdmin) {
    await carregarAdminDados();
  } else if (isBillingPendingConfirmation(currentUser.organization)) {
    startBillingStatusPolling({ awaitingConfirmation: true });
  } else {
    stopBillingStatusPolling();
  }
  navigateTo(canEdit ? "overview" : "schedule");

  if (wantsFeedbackDeepLink) {
    pendingPostLoginFeedbackDeepLink = false;
    _writeSessionFlag("beta_feedback_deeplink", false);
    if (!isSuper) {
      abrirModalFeedbackBeta("email_link");
    }
  } else if (isBillingExpiredLock() && !billingExpiredModalDismissedSession) {
    abrirModalBillingExpirado();
  }
}

async function fazerLogin() {
  const err = document.getElementById("loginError");
  const btn = document.getElementById("btnLoginSubmit");
  err.classList.add("hidden");
  currentUser = null;

  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span><span>Entrando...</span>`;

  try {
    const res = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: document.getElementById("loginUser").value,
        password: document.getElementById("loginPass").value,
      }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      err.textContent = extractApiError(body, `Falha no login (HTTP ${res.status}).`);
      err.classList.remove("hidden");
      return;
    }
    await init();
    if (!currentUser) {
      err.textContent = "Login aceito, mas a sessão não foi mantida pelo navegador. Verifique cookies/HTTPS.";
      err.classList.remove("hidden");
    }
  } catch {
    err.textContent = "Erro de conexão com o servidor. Tente novamente.";
    err.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<span>Entrar no Sistema</span>`;
  }
}

async function fazerLogout() {
  stopBillingStatusPolling();
  _clearBillingPixQrState();
  await fetch("/api/logout", { method: "POST" });
  if (location.hash || location.search || (location.pathname && location.pathname !== "/app")) {
    location.href = "/app";
  } else {
    location.reload();
  }
}

function abrirModalTrocarSenha({ forced = false } = {}) {
  openGenericModal({
    title: forced ? "Defina uma nova senha para continuar" : "Alterar Minha Senha",
    bodyHtml: `
      <div class="space-y-3">
        ${forced ? `<p class="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">Sua conta ainda usa uma senha provisória. Por segurança, o sistema só libera o acesso depois que você definir uma senha pessoal.</p>` : ""}
        <div>
          <label class="block text-xs font-semibold text-slate-700 mb-1">Senha atual</label>
          <input id="modCurPw" type="password" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
        </div>
        <div>
          <label class="block text-xs font-semibold text-slate-700 mb-1">Nova senha (mínimo 8 caracteres)</label>
          <input id="modNewPw" type="password" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
        </div>
      </div>
    `,
    footerHtml: `
      ${forced
        ? `<button type="button" onclick="fazerLogout()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Sair</button>`
        : `<button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>`}
      <button type="button" id="btnSavePw" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Salvar Senha</button>
    `,
  });
  document.getElementById("btnSavePw").onclick = async () => {
    const cur = document.getElementById("modCurPw").value;
    const nw = document.getElementById("modNewPw").value;
    if (!cur || nw.length < 8) {
      showToast("Informe a senha atual e uma nova senha com ao menos 8 caracteres.", "warning");
      return;
    }
    const res = await fetch("/api/change-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ current_password: cur, new_password: nw }),
    });
    if (res.ok) {
      closeGenericModal();
      document.getElementById("defaultPwBanner").classList.add("hidden");
      if (currentUser) currentUser.must_change_password = false;
      showToast("Senha alterada com sucesso!", "success");
      if (forced) await init();
    } else {
      const body = await res.json().catch(() => ({}));
      showToast(extractApiError(body, "Não foi possível alterar a senha."), "error");
    }
  };
}

/* ===================== POSTOS E CARREGAMENTO ===================== */

async function carregarPostos() {
  const res = await fetch("/api/stations", noCache);
  if (!res.ok) return;
  stations = await res.json();
  const sel = document.getElementById("stationSelect");
  const prev = sel.value;
  sel.innerHTML = stations
    .map((s) => {
      const prefix = s.parent_station_id ? "↳ " : "";
      return `<option value="${s.id}" class="text-slate-900">${prefix}${esc(s.name)}</option>`;
    })
    .join("");
  if (prev && stations.some((s) => String(s.id) === prev)) sel.value = prev;
  if (stations.length) {
    currentStationId = +sel.value;
    await trocarPosto();
  }
}

async function trocarPosto() {
  currentStationId = +document.getElementById("stationSelect").value;
  lastCarryoverData = null;
  carryoverMode = "none";
  carryoverAutoAdjusted = false;
  showCarryoverEditorInStep2 = false;
  externalHistoryByEmp = {};
  rolesModeEnabled = false;
  manualEditMode = false;
  manualDraftDays = null;
  manualPreviewResult = null;
  consistencyPanelOpen = false;
  ovSetupExpandedOverride = null;
  ovSetupLastCompleteState = null;
  crewAccessSummary = null;
  closeCellEditPopover();
  clearWizardError();
  ["vacFilterEmp", "vacStart", "vacEnd", "medStart", "medEnd"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
  const medBanner = document.getElementById("medLastActionBanner");
  if (medBanner) medBanner.innerHTML = "";

  const res = await fetch(`/api/stations/${currentStationId}/config`, noCache);
  if (!res.ok) {
    showToast("Erro ao carregar configurações do posto.", "error");
    return;
  }
  const data = await res.json();
  const stInList = stations.find((s) => s.id === currentStationId);
  if (stInList && data.unit_type) {
    stInList.unit_type = data.unit_type;
    if ("parent_station_id" in data) stInList.parent_station_id = data.parent_station_id;
  }

  shifts = (data.shifts || []).map(normalizeShiftObj);
  persistedShifts = shifts.map((s) => ({ ...s }));
  expandedShiftCapacitySet.clear();
  employees = (data.employees || []).map((e) => ({
    ...e,
    work_regime: e.work_regime || "5x2",
    prev_last_shift_end_offset_min: e.prev_last_shift_end_offset_min ?? null,
    absences: e.absences || [],
    primary_role: normalizeRoleLabelClient(e.primary_role || ""),
    allowed_roles: normalizeAllowedRolesClient(e.allowed_roles || []),
  }));
  stationHistory = data.history || [];
  latestScheduleRoster = data.latest_schedule_roster || null;
  teamDirty = false;
  updateTeamDirtyUI();

  document.getElementById("navHistoryCount").textContent = stationHistory.length;

  if (data.default_start_date) document.getElementById("startDate").value = data.default_start_date;
  if (data.default_num_days) document.getElementById("numDays").value = data.default_num_days;

  selectedHolidays = new Map();
  for (const item of data.holidays || []) {
    if (typeof item === "string") setHolidayEntry(item, "", false);
    else if (item && item.date) setHolidayEntry(item.date, item.name || "", !!item.closed);
  }

  await onPeriodChange(false);
  syncUnitTypeUI();
  renderShifts();
  renderEmployees();
  renderSchedulePicker();

  activeScheduleId = stationHistory[0]?.id || null;
  if (activeScheduleId) {
    await abrirEscalaSalva(activeScheduleId, false);
  } else {
    lastResult = null;
    document.getElementById("resultSection").classList.add("hidden");
    document.getElementById("scheduleEmptyState").classList.remove("hidden");
    document.getElementById("btnExport").disabled = true;
    document.getElementById("btnPrint").disabled = true;
    document.getElementById("btnToggleManualEdit").disabled = true;
    renderScheduleEmptyCta();
  }

  renderOverview();
  renderHistoryTable();
  carregarResumoAcessosEquipe();
  const stObj = stations.find((s) => s.id === currentStationId);
  if (stObj && currentView) {
    if (currentView === "wizard" && canEditCurrent()) {
      await abrirWizardNovaEscala("auto");
    } else {
      navigateTo(currentView);
    }
  }
}

function getLatestScheduleMeta() {
  if (!stationHistory.length) return null;
  const latest = stationHistory[0];
  const endISO = addDaysISO(latest.start_date, latest.num_days - 1);
  const nextStartISO = addDaysISO(latest.start_date, latest.num_days);
  return { ...latest, end_date: endISO, next_start_date: nextStartISO };
}

/* ===================== VIEW: INÍCIO & FLUXO (OVERVIEW) ===================== */

function getPersistedShiftsForOverview() {
  if (persistedShifts !== null) return persistedShifts;
  return teamDirty ? [] : shifts;
}

function isStationSetupComplete() {
  const savedShifts = getPersistedShiftsForOverview();
  return savedShifts.length > 0 && employees.length > 0 && stationHistory.length > 0;
}

function syncOverviewSetupCardUI(isExpanded, isSetupComplete) {
  const card = document.getElementById("ovSetupCard");
  const body = document.getElementById("ovSetupBody");
  const btn = document.getElementById("ovSetupToggleBtn");
  const lbl = document.getElementById("ovSetupToggleLabel");
  const chev = document.getElementById("ovSetupChevron");
  const sub = document.getElementById("ovSetupSubtitle");

  if (body) body.classList.toggle("hidden", !isExpanded);
  if (btn) btn.setAttribute("aria-expanded", isExpanded ? "true" : "false");
  if (lbl) lbl.textContent = isExpanded ? "Ocultar passos" : "Mostrar passos";
  if (chev) chev.classList.toggle("rotate-180", isExpanded);
  if (card) {
    card.classList.toggle("p-4", !isExpanded);
    card.classList.toggle("sm:px-5", !isExpanded);
    card.classList.toggle("sm:py-4", !isExpanded);
    card.classList.toggle("p-5", isExpanded);
    card.classList.toggle("sm:p-6", isExpanded);
  }
  if (sub) {
    sub.textContent = isSetupComplete
      ? "Posto configurado e em operação. Expanda sob demanda para revisar os passos."
      : "Complete estas etapas uma única vez para começar a operar a escala CLT 5x2.";
  }
}

function toggleOverviewSetupCard() {
  const body = document.getElementById("ovSetupBody");
  const currentlyExpanded = body ? !body.classList.contains("hidden") : false;
  ovSetupExpandedOverride = !currentlyExpanded;
  syncOverviewSetupCardUI(ovSetupExpandedOverride, isStationSetupComplete());
}

function renderOverview() {
  const stObj = stations.find((s) => s.id === currentStationId);
  if (!stObj) return;

  const latest = getLatestScheduleMeta();
  const savedShifts = getPersistedShiftsForOverview();
  const savedCap = computeTeamCapacityAnalysis(savedShifts);
  const hasUnsavedDraftShifts = teamDirty && shifts.length > 0 && savedShifts.length === 0;
  const menCount = employees.filter((e) => e.gender === "M").length;
  const womenCount = employees.filter((e) => e.gender === "F").length;
  const totalAbsences = employees.reduce((acc, e) => acc + (e.absences?.length || 0), 0);

  document.getElementById("ovStationCode").textContent = stObj.code ? `Posto ${stObj.code}` : "Posto Ativo";
  document.getElementById("ovStationName").textContent = stObj.name;
  const nextAction = computeNextAction();
  const latestIsDraft = !!latest && latest.status !== "published";
  document.getElementById("ovStatusText").textContent = latest
    ? latestIsDraft
      ? `A escala de ${formatBR(latest.start_date)} a ${formatBR(latest.end_date)} foi gerada, mas ainda é rascunho: a equipe só vê depois de publicar.`
      : `Escala publicada de ${formatBR(latest.start_date)} a ${formatBR(latest.end_date)} (${latest.num_days} dias). A próxima começa em ${formatBR(latest.next_start_date)}.`
    : savedShifts.length
      ? "Este posto ainda não tem escala. Siga o botão “Próximo passo” no topo da tela."
      : "Este posto ainda não tem turnos nem escala. Siga o botão “Próximo passo” no topo da tela: ele mostra sempre o que fazer agora.";

  const heroActions = document.getElementById("ovHeroActions");
  if (canEditCurrent()) {
    heroActions.innerHTML =
      latest && nextAction?.key !== "publish"
        ? `<button onclick="navigateTo('schedule')" class="bg-white/10 hover:bg-white/15 border border-white/20 text-white font-semibold text-sm px-4 py-2.5 rounded-xl transition cursor-pointer">Ver Mural Atual</button>`
        : "";
  } else {
    heroActions.innerHTML = `
      <button onclick="navigateTo('schedule')" class="bg-white text-slate-900 font-bold text-sm px-5 py-2.5 rounded-xl cursor-pointer">
        Abrir Escala &amp; Mural
      </button>
    `;
  }

  document.getElementById("ovKpiGrid").innerHTML = `
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Equipe Cadastrada</div>
      <div class="font-display text-2xl font-extrabold text-slate-900 mt-1">${employees.length} <span class="text-xs font-medium text-slate-500">frentistas</span></div>
      <div class="text-xs text-slate-500 mt-1">${menCount} homem(ns) • ${womenCount} mulher(es)</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Turnos Ativos</div>
      <div class="font-display text-2xl font-extrabold text-slate-900 mt-1">${savedShifts.length} <span class="text-xs font-medium text-slate-500">turnos/dia</span></div>
      <div class="text-xs text-slate-500 mt-1">${
        savedShifts.length
          ? `Mín. diário (pico): ${savedCap.totalDailyStaff} frentistas/dia${savedShifts.some(shiftHasCustomCapacity) ? " • Reforço ativo" : ""}`
          : hasUnsavedDraftShifts
            ? `${shifts.length} rascunho(s) não salvo(s)`
            : "Nenhum turno cadastrado ainda"
      }</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Feriados &amp; Ausências</div>
      <div class="font-display text-2xl font-extrabold text-slate-900 mt-1">${selectedHolidays.size} <span class="text-xs font-medium text-slate-500">datas${countClosedDatesInMap() > 0 ? ` (${countClosedDatesInMap()} fechado)` : ""}</span></div>
      <div class="text-xs text-slate-500 mt-1">${totalAbsences} ausência(s) registrada(s) na equipe</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Histórico do Posto</div>
      <div class="font-display text-2xl font-extrabold text-teal-700 mt-1">${stationHistory.length} <span class="text-xs font-medium text-slate-500">escala(s)</span></div>
      <div class="text-xs text-slate-500 mt-1">${latest ? `Última até ${formatBR(latest.end_date)}` : "Nenhuma escala salva"}</div>
    </div>
  `;

  const isSetupComplete = isStationSetupComplete();
  if (ovSetupLastCompleteState !== null && ovSetupLastCompleteState !== isSetupComplete) {
    ovSetupExpandedOverride = null;
  }
  ovSetupLastCompleteState = isSetupComplete;

  const opCard = document.getElementById("ovOperationalCard");
  const latestCons = latestScheduleRoster?.consistency;

  if (opCard) opCard.classList.toggle("hidden", !isSetupComplete);

  if (isSetupComplete && opCard && latest) {
    const errC = latestCons?.error_count || 0;
    const warnC = latestCons?.warning_count || 0;
    const statusBadge =
      errC > 0
        ? `<span class="text-xs font-bold px-2.5 py-1 rounded-full bg-red-100 text-red-800 border border-red-200">${errC} inconsistência(s)</span>`
        : warnC > 0
          ? `<span class="text-xs font-bold px-2.5 py-1 rounded-full bg-amber-100 text-amber-900 border border-amber-200">${warnC} alerta(s)</span>`
          : `<span class="text-xs font-bold px-2.5 py-1 rounded-full bg-emerald-100 text-emerald-800 border border-emerald-200">Dentro das regras da CLT</span>`;
    const publicationBadge = latestIsDraft
      ? `<span class="text-xs font-bold px-2.5 py-1 rounded-full bg-amber-100 text-amber-900 border border-amber-300">Rascunho — equipe ainda não vê</span>`
      : `<span class="text-xs font-bold px-2.5 py-1 rounded-full bg-emerald-100 text-emerald-800 border border-emerald-200">Publicada</span>`;

    const absInPeriod = [];
    const absTypeLabels = { ferias: "Férias", atestado: "Atestado", folga: "Folga Solic." };
    for (const emp of employees) {
      for (const a of emp.absences || []) {
        if (a.start <= latest.end_date && a.end >= latest.start_date) {
          absInPeriod.push({ empName: emp.name, ...a });
        }
      }
    }

    const recentRows = stationHistory.slice(0, 3).map((h) => {
      const endISO = addDaysISO(h.start_date, h.num_days - 1);
      return `
        <div class="flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-slate-50 border border-slate-200/80 text-xs">
          <div>
            <span class="font-bold text-slate-900">${formatBR(h.start_date)} a ${formatBR(endISO)}</span>
            <span class="text-slate-500 ml-1.5">(${h.num_days}d • ${esc(h.created_by)})</span>
          </div>
          <button type="button" onclick="abrirEscalaSalva(${h.id}, true)" class="text-teal-700 hover:text-teal-900 font-semibold cursor-pointer shrink-0">Abrir &rarr;</button>
        </div>
      `;
    });

    opCard.innerHTML = `
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 class="font-display text-base font-bold text-slate-900">Operação da Escala Vigente</h3>
          <p class="text-xs text-slate-500">Período atual: <strong>${formatBR(latest.start_date)} a ${formatBR(latest.end_date)}</strong> (${latest.num_days} dias)</p>
        </div>
        <div class="flex flex-wrap items-center gap-1.5">${publicationBadge}${statusBadge}</div>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
        <button type="button" onclick="navigateTo('schedule')" class="flex flex-col items-start gap-1 p-3.5 rounded-xl border border-teal-200 bg-teal-50/60 hover:bg-teal-50 text-left transition cursor-pointer">
          <span class="text-xs font-bold text-teal-900">Mural &amp; Edição Direta</span>
          <span class="text-[11px] text-teal-800/80">Clique em qualquer turno na matriz para ajustar e validar CLT.</span>
        </button>
        ${
          canEditCurrent()
            ? `<button type="button" onclick="navigateTo('absences')" class="flex flex-col items-start gap-1 p-3.5 rounded-xl border border-amber-200 bg-amber-50/50 hover:bg-amber-50 text-left transition cursor-pointer">
                <span class="text-xs font-bold text-slate-900">Férias &amp; Atestados</span>
                <span class="text-[11px] text-slate-600">Programar férias parceladas futuras ou lançar atestado na escala vigente.</span>
              </button>`
            : ""
        }
        <button type="button" onclick="navigateTo('history')" class="flex flex-col items-start gap-1 p-3.5 rounded-xl border border-slate-200 bg-slate-50/70 hover:bg-slate-100 text-left transition cursor-pointer">
          <span class="text-xs font-bold text-slate-900">Histórico (${stationHistory.length})</span>
          <span class="text-[11px] text-slate-600">Consultar, comparar ou reimprimir escalas anteriores.</span>
        </button>
      </div>

      ${
        absInPeriod.length
          ? `<div class="space-y-1.5">
              <div class="text-[11px] font-bold uppercase tracking-wider text-slate-500">Ausências na escala vigente (${absInPeriod.length})</div>
              <div class="space-y-1.5">
                ${absInPeriod
                  .slice(0, 4)
                  .map(
                    (a) => `<div class="flex items-center justify-between gap-2 px-3 py-1.5 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-950">
                      <span><strong>${esc(a.empName)}</strong> — ${absTypeLabels[a.type] || esc(a.type)}</span>
                      <span class="text-[11px] text-amber-800">${formatBR(a.start)} a ${formatBR(a.end)}</span>
                    </div>`
                  )
                  .join("")}
              </div>
            </div>`
          : ""
      }

      <div class="space-y-1.5 pt-1">
        <div class="text-[11px] font-bold uppercase tracking-wider text-slate-500">Escalas recentes</div>
        <div class="space-y-1.5">${recentRows.join("")}</div>
      </div>
    `;
  } else if (opCard) {
    opCard.innerHTML = "";
  }

  // Checklist de configuração: expandido no setup inicial; colapsado por padrão (expansível sob demanda) após setup concluído
  const hasManager = adminUsers.some(
    (u) => u.role === "gerente" && (!(u.station_ids || []).length || (u.station_ids || []).includes(currentStationId))
  );
  const steps = [
    {
      done: true,
      title: "1. Posto cadastrado",
      desc: `${stObj.name}${stObj.code ? ` (${stObj.code})` : ""} configurado no sistema.`,
      actionLabel: isAdminUser() ? "Gerenciar postos" : null,
      action: () => navigateTo("admin"),
    },
    {
      done: savedShifts.length > 0 && savedShifts.every((s) => computeShiftPreview(s).valid),
      title: "2. Turnos de trabalho definidos",
      desc: savedShifts.length
        ? `${savedShifts.length} turno(s) ativo(s): ${savedShifts.map((s) => `${s.name} (${s.start_hhmm}-${s.end_hhmm})`).join(", ")}.`
        : hasUnsavedDraftShifts
          ? "Turnos em rascunho aguardando salvamento. Salve em Equipe & Turnos ou pelo assistente para concluir esta etapa."
          : `Cadastre ao menos 1 turno com horários e mínimo de ${getUnitCopy().memberPlural} (manualmente ou pelo assistente).`,
      actionLabel: canEditCurrent() ? (savedShifts.length ? "Ajustar turnos" : "Cadastrar turnos") : null,
      action: () => navigateTo("team"),
    },
    {
      done: employees.length >= Math.max(2, savedCap.totalDailyStaff),
      title: `3. Equipe de ${getUnitCopy().memberPlural} pronta`,
      desc: `${employees.length} ${getUnitCopy().memberCountUnit} cadastrado(s) (${menCount}H / ${womenCount}M).`,
      actionLabel: canEditCurrent() ? "Gerenciar equipe" : null,
      action: () => navigateTo("team"),
    },
  ];

  if (isAdminUser()) {
    steps.push({
      done: hasManager,
      optional: true,
      title: "4. Acesso de gerente / equipe (opcional)",
      desc: hasManager ? "Já existe gerente vinculado para operar este posto." : "Crie um usuário Gerente para delegar a geração mensal de escalas deste posto.",
      actionLabel: "Postos & Usuários",
      action: () => navigateTo("admin"),
    });
  }

  const publishedOnce = hasAnyPublishedSchedule();
  steps.push({
    done: publishedOnce,
    title: `${steps.length + 1}. Gerar e publicar a escala para a equipe`,
    desc: !latest
      ? "Use o assistente de 5 etapas para gerar a primeira escala. Depois, publique para a equipe ver no celular."
      : latestIsDraft
        ? `Escala gerada até ${formatBR(latest.end_date)}, mas ainda é rascunho: publique para a equipe ver.`
        : `Escala publicada até ${formatBR(latest.end_date)}. Pronta para impressão e para a equipe no celular.`,
    actionLabel: canEditCurrent() ? (latestIsDraft ? "Publicar agora" : latest ? "Gerar próximo mês" : "Iniciar assistente") : "Ver mural",
    action: () =>
      !canEditCurrent()
        ? navigateTo("schedule")
        : latestIsDraft
          ? irParaPublicarEscala(latest.id)
          : abrirWizardNovaEscala(latest ? "continue" : "fresh"),
  });

  const doneCount = steps.filter((s) => s.done).length;
  const requiredDone = steps.every((s) => s.done || s.optional);
  const badgeEl = document.getElementById("ovProgressBadge");
  if (badgeEl) {
    badgeEl.textContent =
      isSetupComplete && requiredDone
        ? `Setup concluído (${doneCount}/${steps.length})`
        : isSetupComplete
          ? `Falta publicar (${doneCount}/${steps.length})`
          : `${doneCount}/${steps.length} concluídas`;
    badgeEl.className =
      isSetupComplete && requiredDone
        ? "text-xs font-semibold px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-800 border border-emerald-200"
        : isSetupComplete
          ? "text-xs font-semibold px-2.5 py-1 rounded-full bg-amber-50 text-amber-900 border border-amber-300"
          : "text-xs font-semibold px-2.5 py-1 rounded-full bg-teal-50 text-teal-800 border border-teal-200";
  }

  const checklistEl = document.getElementById("ovChecklist");
  if (checklistEl) {
    checklistEl.innerHTML = steps
      .map(
        (st, idx) => `
        <div class="flex items-start justify-between gap-3 p-3.5 rounded-xl border ${st.done ? "border-emerald-200 bg-emerald-50/40" : "border-slate-200 bg-slate-50/60"}">
          <div class="flex items-start gap-3">
            <div class="w-6 h-6 rounded-full flex items-center justify-center shrink-0 mt-0.5 ${st.done ? "bg-emerald-600 text-white" : "bg-white border border-slate-300 text-slate-500 text-xs font-bold"}">
              ${st.done ? `<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="3" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7"/></svg>` : idx + 1}
            </div>
            <div>
              <div class="text-sm font-bold text-slate-900">${esc(st.title)}</div>
              <p class="text-xs text-slate-600 mt-0.5">${esc(st.desc)}</p>
            </div>
          </div>
          ${st.actionLabel ? `<button type="button" data-step-idx="${idx}" class="ov-step-btn text-xs font-semibold text-teal-700 hover:text-teal-900 bg-white border border-slate-200 px-3 py-1.5 rounded-lg shrink-0 cursor-pointer">${esc(st.actionLabel)}</button>` : ""}
        </div>
      `
      )
      .join("");

    checklistEl.querySelectorAll(".ov-step-btn").forEach((btn) => {
      btn.onclick = () => steps[+btn.dataset.stepIdx].action();
    });
  }

  const setupExpanded = ovSetupExpandedOverride !== null ? ovSetupExpandedOverride : !isSetupComplete;
  syncOverviewSetupCardUI(setupExpanded, isSetupComplete);

  // Card de Virada Consecutiva / Alerta de Consistência (apenas após a 1ª escala salva)
  const nextCard = document.getElementById("ovNextCycleCard");
  if (nextCard) {
    if (latest) {
      const consistencyWarnHtml =
        latestCons && latestCons.error_count > 0
          ? `
          <div class="p-3 rounded-xl bg-red-50 border border-red-200 text-red-900 text-xs space-y-2">
            <div class="font-bold">Atenção: ${latestCons.error_count} inconsistência(s) na escala em curso</div>
            <p class="text-red-800">Alterações recentes na equipe ou edições manuais afetaram a escala vigente.</p>
            <button type="button" onclick="abrirEscalaComRevisao(${latest.id})" class="bg-red-600 hover:bg-red-700 text-white text-xs font-semibold px-3 py-1.5 rounded-lg cursor-pointer">
              Revisar / Corrigir no Mural &rarr;
            </button>
          </div>
        `
          : "";
      nextCard.classList.remove("hidden");
      nextCard.innerHTML = `
        ${consistencyWarnHtml}
        <div class="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-amber-700">
          <span class="w-2 h-2 rounded-full bg-amber-500"></span>
          Próximo período
        </div>
        <h3 class="font-display text-base font-bold text-slate-900">Próxima escala começa em ${formatBR(latest.next_start_date)}</h3>
        <p class="text-xs text-slate-600 leading-relaxed">
          Ao gerar a próxima escala, o sistema continua de onde a escala que termina em <strong>${formatBR(latest.end_date)}</strong> parou (dias seguidos e domingos de cada frentista).
        </p>
        ${canEditCurrent() ? `<button onclick="abrirWizardNovaEscala('continue')" class="w-full bg-white hover:bg-slate-50 border border-slate-300 text-slate-800 text-xs font-semibold py-2.5 rounded-xl transition cursor-pointer">Gerar escala a partir de ${formatBR(latest.next_start_date)} &rarr;</button>` : ""}
      `;
    } else {
      nextCard.classList.add("hidden");
      nextCard.innerHTML = "";
    }
  }

  // Resumo de Turnos
  const shiftsSummaryEl = document.getElementById("ovShiftsSummary");
  shiftsSummaryEl.innerHTML = !savedShifts.length
    ? hasUnsavedDraftShifts
      ? `<p class="text-amber-700">Turnos em rascunho não salvos. Salve em Equipe &amp; Turnos ou no assistente.</p>`
      : `<p class="text-slate-400">Nenhum turno cadastrado.</p>`
    : savedShifts
        .map((s) => {
          const prev = computeShiftPreview(s);
          const countFixed = employees.filter((e) => e.fixed_shift === s.name).length;
          return `
            <div class="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-slate-50 border border-slate-200/80">
              <div>
                <div class="font-bold text-slate-900">${esc(s.name)} <span class="font-normal text-slate-500">(${esc(s.start_hhmm)} – ${esc(s.end_hhmm)})</span></div>
                <div class="text-[11px] text-slate-500">${esc(prev.label)} • ${esc(formatShiftCapacitySummary(s))}</div>
              </div>
              <span class="px-2 py-1 rounded-lg bg-white border border-slate-200 font-semibold text-slate-700">${countFixed} fixo(s)</span>
            </div>
          `;
        })
        .join("");

  renderNextActionBar();
}

/* ===================== WIZARD NOVA ESCALA (5 ETAPAS) ===================== */

async function abrirWizardNovaEscala(mode = "auto", customStartISO = null) {
  if (isSuperadminUser()) {
    navigateTo("superadmin");
    return;
  }
  if (!canEditCurrent()) return;
  clearWizardError();
  navigateTo("wizard");

  const latest = getLatestScheduleMeta();
  const continueBanner = document.getElementById("wizContinueBanner");

  if (latest) {
    continueBanner.classList.remove("hidden");
    document.getElementById("wizContinueText").textContent =
      `A última escala encerra em ${formatBR(latest.end_date)}. Próximo início sugerido: ${formatBR(latest.next_start_date)} (${latest.num_days} dias).`;
  } else {
    continueBanner.classList.add("hidden");
  }

  if (customStartISO) {
    document.getElementById("startDate").value = customStartISO;
  } else if ((mode === "continue" || mode === "auto") && latest) {
    document.getElementById("startDate").value = latest.next_start_date;
    document.getElementById("numDays").value = latest.num_days || 35;
  }

  await onPeriodChange(false);
  await aplicarViradaAutomatica(false);

  syncRuleCardStyles();
  goWizardStep(1);
}

async function usarDataConsecutiva() {
  const latest = getLatestScheduleMeta();
  if (!latest) return;
  document.getElementById("startDate").value = latest.next_start_date;
  document.getElementById("numDays").value = latest.num_days || 35;
  await onPeriodChange(true);
  showToast(`Período ajustado para iniciar em ${formatBR(latest.next_start_date)}.`, "success");
}

function setDurationPreset(days) {
  document.getElementById("numDays").value = days;
  onPeriodChange(true);
}

function goWizardStep(step) {
  clearWizardError();
  currentWizardStep = step;
  for (let s = 1; s <= 5; s++) {
    document.getElementById(`wizardStep-${s}`).classList.toggle("hidden", s !== step);
    const pill = document.getElementById(`stepBtn-${s}`);
    pill.classList.remove("active", "completed");
    if (s === step) pill.classList.add("active");
    else if (s < step) pill.classList.add("completed");
  }
  if (step === 2) {
    renderShifts();
    renderEmployees();
    renderWizardTeamStatusBanner();
    renderExternalContinuityPanel();
  }
  if (step === 3) {
    renderCalendar();
    renderWizardAbsences();
  }
  if (step === 4) {
    syncWizard12x36Section();
    syncRuleCardStyles();
  }
  if (step === 5) {
    syncWizard12x36Section();
    renderWizardReview();
  }
}

function computeTeamCapacityAnalysis(shiftList = shifts) {
  const shiftStats = (shiftList || []).map((s) => {
    const regime = s.regime || "5x2";
    const minStaff = _safeShiftStaff(s.min_staff, 1);
    const wdMins = WEEKDAY_SPECS.map((w) => getShiftMinForWeekday(s, w.key));
    const wdDesired = WEEKDAY_SPECS.map((w) => getShiftDesiredForWeekday(s, w.key));
    const weeklyMinDemand = wdMins.reduce((acc, v) => acc + v, 0);
    const weeklyDesiredExtra = wdDesired.reduce((acc, v, i) => acc + Math.max(0, v - wdMins[i]), 0);
    const minMinStaff = Math.min(...wdMins);
    const maxMinStaff = Math.max(...wdMins);
    const sundayMinStaff = wdMins[6];
    const maxPairMin12 = Math.max(...wdMins.map((v, i) => v + wdMins[(i + 1) % 7]));
    const fixedEmps = employees.filter(
      (e) =>
        e.fixed_shift === s.name &&
        (e.work_regime || "5x2") === regime &&
        isEmpEligibleForShiftClient(e, s)
    );
    const eligibleVarCount = employees.filter(
      (e) =>
        !e.fixed_shift &&
        (e.work_regime || "5x2") === regime &&
        isEmpEligibleForShiftClient(e, s)
    ).length;
    const fixedCount = fixedEmps.length;
    const fixedWomen = fixedEmps.filter((e) => e.gender === "F").length;
    const recommendedForShift = regime === "12x36" ? maxPairMin12 : Math.ceil(weeklyMinDemand / 5);
    return {
      name: s.name,
      regime,
      roleTag: normalizeRoleLabelClient(s.role_tag || ""),
      intrajornadaMode: s.intrajornada_mode || "granted",
      minStaff,
      minMinStaff,
      maxMinStaff,
      sundayMinStaff,
      weeklyMinDemand,
      weeklyDesiredExtra,
      fixedCount,
      eligibleVarCount,
      fixedWomen,
      recommendedForShift,
      isHighMinStaff: maxMinStaff > 6,
      preview: computeShiftPreview(s),
    };
  });

  const stats5 = shiftStats.filter((s) => s.regime === "5x2");
  const stats12 = shiftStats.filter((s) => s.regime === "12x36");
  const emps5 = employees.filter((e) => (e.work_regime || "5x2") === "5x2");
  const emps12 = employees.filter((e) => (e.work_regime || "5x2") === "12x36");
  const var5 = emps5.filter((e) => !e.fixed_shift).length;
  const var12 = emps12.filter((e) => !e.fixed_shift).length;

  const weekdayTotals = WEEKDAY_SPECS.map((w) =>
    (shiftList || []).reduce((acc, s) => acc + getShiftMinForWeekday(s, w.key), 0)
  );
  const totalDailyStaff = weekdayTotals.length ? Math.max(...weekdayTotals) : 0;
  const totalWeeklyMin5 = stats5.reduce((acc, s) => acc + s.weeklyMinDemand, 0);
  const totalWeeklyDesiredExtra = shiftStats.reduce((acc, s) => acc + s.weeklyDesiredExtra, 0);

  const rec5Pooled = stats5.length ? Math.max(1, Math.ceil(totalWeeklyMin5 / 5)) : 0;
  const rec5Fixed = stats5.reduce((acc, s) => acc + s.recommendedForShift, 0);
  const rec5Total = var5 > 0 ? rec5Pooled : rec5Fixed;

  const rec12Total = stats12.reduce((acc, s) => acc + s.recommendedForShift, 0);

  const recommendedPooledTotal = rec5Pooled + rec12Total;
  const recommendedFixedTotal = rec5Fixed + rec12Total;
  const variableCount = var5 + var12;
  const fixedTotalCount = employees.length - variableCount;
  const recommendedTotal = rec5Total + rec12Total;
  const shortfall5 = Math.max(0, rec5Total - emps5.length);
  const shortfall12 = Math.max(0, rec12Total - emps12.length);
  const shortfallTotal = shortfall5 + shortfall12;
  const highMinStaffShifts = shiftStats.filter((s) => s.isHighMinStaff);
  const roleGroupKeys = new Set();
  for (const s of shiftList || []) {
    roleGroupKeys.add(normalizeRoleKeyClient(s?.role_tag) || "__default__");
  }
  const roleGroupCount = Math.max(1, roleGroupKeys.size);
  const activeMaxShiftsPerRolePerDay = WEEKDAY_SPECS.reduce((mx, w) => {
    const perRole = new Map();
    for (const s of shiftList || []) {
      if (getShiftMinForWeekday(s, w.key) > 0 || getShiftDesiredForWeekday(s, w.key) > 0) {
        const rk = normalizeRoleKeyClient(s?.role_tag) || "__default__";
        perRole.set(rk, (perRole.get(rk) || 0) + 1);
      }
    }
    const dayMax = perRole.size ? Math.max(...perRole.values()) : 0;
    return Math.max(mx, dayMax);
  }, 0);
  const isHighDemandAnomaly =
    highMinStaffShifts.length > 0 ||
    totalDailyStaff > 12 * roleGroupCount ||
    activeMaxShiftsPerRolePerDay > 4;

  return {
    shiftStats,
    stats5,
    stats12,
    emps5Count: emps5.length,
    emps12Count: emps12.length,
    var5,
    var12,
    rec5Total,
    rec12Total,
    shortfall5,
    shortfall12,
    totalDailyStaff,
    totalWeeklyDesiredExtra,
    recommendedPooledTotal,
    recommendedFixedTotal,
    recommendedTotal,
    variableCount,
    fixedTotalCount,
    shortfallTotal,
    highMinStaffShifts,
    isHighDemandAnomaly,
  };
}

function validateTeamSetup(checkRules = false) {
  const errors = [];
  const warnings = [];
  if (!shifts.length) {
    errors.push("Cadastre ao menos 1 turno de trabalho.");
  }
  const max12Input = Number(document.getElementById("max12x36ShiftMinutes")?.value || 720);
  const max12Min = Math.min(720, Math.max(600, Number.isFinite(max12Input) ? max12Input : 720));
  const seenShiftNames = new Set();
  const shiftMap = new Map();
  for (const s of shifts) {
    const nm = String(s.name || "").trim();
    const regime = s.regime || "5x2";
    if (!nm) {
      errors.push("Todos os turnos precisam ter um nome preenchido.");
    } else if (seenShiftNames.has(nm)) {
      errors.push(`Existem turnos duplicados com o nome "${nm}". Use nomes únicos.`);
    } else {
      seenShiftNames.add(nm);
      shiftMap.set(nm, s);
    }
    const prev = computeShiftPreview(s);
    if (!prev.valid) {
      if (prev.exceeds12h) {
        errors.push(`Turno 12x36 "${nm || "(sem nome)"}" excede 12h00 de relógio (Art. 59-A CLT).`);
      } else {
        errors.push(`Turno "${nm || "(sem nome)"}" está com horário ou intervalo inválido.`);
      }
    } else if (regime === "12x36" && prev.spanMin > max12Min) {
      errors.push(`Turno 12x36 "${nm || "(sem nome)"}" tem ${(prev.spanMin / 60).toFixed(2)}h, acima do limite configurado (${(max12Min / 60).toFixed(2)}h).`);
    }
    const baseMin = s.min_staff != null && s.min_staff !== "" && Number.isFinite(+s.min_staff) ? Math.floor(+s.min_staff) : -1;
    if (baseMin < 0 || baseMin > 50) {
      errors.push(`Turno "${nm || "(sem nome)"}": mínimo por dia deve ficar entre 0 e 50.`);
    }
    if (s.desired_staff != null && (+s.desired_staff < Math.max(0, baseMin) || +s.desired_staff > 50)) {
      errors.push(`Turno "${nm || "(sem nome)"}": desejado (${s.desired_staff}) não pode ser menor que o mínimo (${Math.max(0, baseMin)}).`);
    }
    let hasAnyActiveWeekday = false;
    for (const w of WEEKDAY_SPECS) {
      const minW = getShiftMinForWeekday(s, w.key);
      const desW = getShiftDesiredForWeekday(s, w.key);
      if (desW >= 1) hasAnyActiveWeekday = true;
      const rawMinW = s.min_staff_by_weekday?.[w.key];
      if (rawMinW != null && rawMinW !== "" && (+rawMinW < 0 || +rawMinW > 50)) {
        errors.push(`Turno "${nm || "(sem nome)"}" (${w.label}): mínimo deve ficar entre 0 e 50.`);
      }
      const rawDesW = s.desired_staff_by_weekday?.[w.key];
      if (rawDesW != null && rawDesW !== "" && (+rawDesW < minW || +rawDesW > 50)) {
        errors.push(`Turno "${nm || "(sem nome)"}" (${w.label}): desejado (${rawDesW}) não pode ser menor que o mínimo (${minW}).`);
      }
    }
    if (!hasAnyActiveWeekday) {
      errors.push(`Turno "${nm || "(sem nome)"}" deve exigir no mínimo 1 frentista em ao menos um dia da semana.`);
    }
  }

  const uc = getUnitCopy();
  if (!employees.length) {
    errors.push(`Cadastre ao menos 1 ${uc.memberSingular} na equipe antes de gerar a escala.`);
  }
  for (const emp of employees) {
    if (!String(emp.name || "").trim()) {
      errors.push(`Todos os ${uc.memberPlural} precisam ter o nome preenchido.`);
      break;
    }
  }

  if (seenShiftNames.size > 0) {
    for (const emp of employees) {
      const empReg = emp.work_regime || "5x2";
      if (emp.fixed_shift) {
        if (!seenShiftNames.has(emp.fixed_shift)) {
          errors.push(`${uc.memberCapitalSingular} "${emp.name}" está em turno fixo inexistente ("${emp.fixed_shift}").`);
        } else {
          const sh = shiftMap.get(emp.fixed_shift);
          if (sh && (sh.regime || "5x2") !== empReg) {
            errors.push(`${uc.memberCapitalSingular} "${emp.name}" (${empReg}) não pode ter turno fixo "${emp.fixed_shift}" (${sh.regime || "5x2"}). Ajuste o regime ou o turno.`);
          } else if (sh && sh.role_tag && !isEmpEligibleForShiftClient(emp, sh)) {
            errors.push(`"${emp.name}" não possui o cargo "${sh.role_tag}" exigido pelo turno fixo "${emp.fixed_shift}".`);
          }
        }
      }
    }
  }

  const cap = computeTeamCapacityAnalysis();
  if (shifts.length && employees.length) {
    if (cap.shortfall5 > 0) {
      warnings.push(
        `Faltam ${cap.shortfall5} ${uc.memberCountUnit} para cobrir as folgas da escala 5x2: hoje há ${cap.emps5Count}, e são necessários pelo menos ${cap.rec5Total}.`
      );
    }
    if (cap.shortfall12 > 0) {
      warnings.push(
        `Faltam ${cap.shortfall12} ${uc.memberCountUnit} na escala 12x36: hoje há ${cap.emps12Count}, e são necessários pelo menos ${cap.rec12Total} (na 12x36 cada plantão precisa de 2 pessoas revezando).`
      );
    }

    for (const st of cap.shiftStats) {
      const poolVar = st.roleTag ? st.eligibleVarCount : st.regime === "12x36" ? cap.var12 : cap.var5;
      const availableForShift = st.fixedCount + poolVar;
      if (st.regime === "12x36") {
        if (availableForShift < st.recommendedForShift) {
          warnings.push(
            `Turno 12x36 "${st.name}": exige ${st.minStaff} ${uc.memberCountUnit}/dia (mínimo absoluto: ${st.recommendedForShift} ${uc.memberPlural} em 12x36 para alternar 12h/36h), mas dispõe de ${availableForShift}.`
          );
        } else if (st.recommendedForShift > 0 && availableForShift === st.recommendedForShift) {
          warnings.push(
            `Turno 12x36 "${st.name}": sem folguista reserva (${availableForShift} para ${st.minStaff}/dia). Qualquer falta, atestado ou férias exigirá cobertura externa.`
          );
        }
        if (st.intrajornadaMode === "granted" && (+(shiftMap.get(st.name)?.break_minutes) || 0) > 0 && st.minStaff === 1) {
          warnings.push(
            `Turno 12x36 "${st.name}" tem 1 ${uc.memberSingular}/dia com intervalo concedido — garanta rendição externa ou altere o intervalo para "Indenizado (+50%)".`
          );
        }
      } else {
        if (availableForShift < st.maxMinStaff) {
          warnings.push(
            `Turno "${st.name}": exige até ${st.maxMinStaff} ${uc.memberCountUnit} no dia de maior mínimo, mas só dispõe de ${availableForShift} (${st.fixedCount} fixo(s) + ${poolVar} em turno variável 5x2).`
          );
        } else if (availableForShift < st.recommendedForShift) {
          warnings.push(
            `Turno "${st.name}": precisa de ${st.minMinStaff !== st.maxMinStaff ? `${st.minMinStaff}–${st.maxMinStaff}` : st.minStaff} ${uc.memberCountUnit}/dia (mínimo recomendado: ${st.recommendedForShift} cadastrados para cobrir folgas 5x2), mas hoje dispõe de ${availableForShift} (${st.fixedCount} fixo(s) + ${poolVar} variável(is)).`
          );
        } else if (st.sundayMinStaff >= 2 && poolVar === 0 && st.fixedCount === st.recommendedForShift && st.fixedWomen > 0) {
          const sunCapacity = (st.fixedCount - st.fixedWomen) * (2 / 3) + st.fixedWomen * 0.5;
          if (sunCapacity < st.sundayMinStaff - 0.01) {
            warnings.push(
              `Turno "${st.name}" (rodízio de domingos): com ${st.fixedCount} fixos incluindo ${st.fixedWomen} mulher(es) (regra 1x1 nos domingos), pode faltar cobertura em algum domingo. Considere +1 ${uc.memberSingular} ou colocar alguém em turno variável.`
            );
          }
        }
      }
    }

    const hasNightLongShift5 = cap.stats5.some((st) => st.preview.valid && st.preview.nightMin > 0 && st.preview.compMin > 360.01);
    const allow8hRev = checkRules ? document.getElementById("allow8hRevezamento")?.checked : false;
    if (cap.var5 > 0 && cap.stats5.length >= 2 && hasNightLongShift5 && !allow8hRev) {
      warnings.push(
        `Há turno que passa das 22h com mais de 6h: os ${cap.var5} ${uc.memberCountUnit} em rodízio não poderão ser colocados nele. Dê turno fixo a alguns, ou ligue "Rodízio com turno da noite de até 8 horas" na Etapa 4 se a convenção do sindicato permitir.`
      );
    }

    if (checkRules) {
      const allow30 = document.getElementById("allow30Break")?.checked;
      for (const st of cap.stats5) {
        if (st.preview.valid && st.preview.warnBreak && !allow30) {
          warnings.push(
            `Turno 5x2 "${st.name}" tem mais de 6h com intervalo menor que 60 min — ative "Permitir intervalo de 30 min (CCT / ACT)" na Etapa 4 ou aumente o intervalo.`
          );
        }
      }
      for (const coWarn of validateCarryoverFeasibility()) {
        warnings.push(coWarn);
      }
    }
  }

  return { errors, warnings, capacity: cap };
}

function buildTeamStatusBannerHtml() {
  const uc = getUnitCopy();
  const { errors, warnings, capacity: cap } = validateTeamSetup(false);
  const shiftSummaryParts = cap.shiftStats.map(
    (s) => `${esc(s.name)} (<strong>${s.minMinStaff !== s.maxMinStaff ? `${s.minMinStaff}–${s.maxMinStaff}` : s.minStaff}/dia</strong>)`
  );
  const perShiftFixedParts = cap.shiftStats.map(
    (s) => `${s.recommendedForShift} em ${esc(s.name)}`
  );
  const desiredNote = cap.totalWeeklyDesiredExtra > 0
    ? ` <span class="text-teal-800">(+${cap.totalWeeklyDesiredExtra} vaga(s) de reforço desejado/sem conforme disponibilidade)</span>`
    : "";
  const peakMemberLabel = cap.totalDailyStaff === 1 ? uc.memberSingular : uc.memberPlural;
  const demandLine = cap.shiftStats.length
    ? `Mínimo obrigatório configurado nos turnos: ${shiftSummaryParts.join(" + ")} = <strong>${cap.totalDailyStaff} ${peakMemberLabel} no dia de pico</strong>.${desiredNote}`
    : "Nenhum turno cadastrado.";
  const regimeSummaryLabel =
    cap.stats12.length && cap.stats5.length
      ? "Nos regimes configurados (5x2 + 12x36)"
      : cap.stats12.length
        ? `Na escala 12x36 (2× ${uc.memberPlural}/dia por plantão)`
        : "Na escala 5x2 (2 folgas/semana por pessoa)";
  const targetLine = cap.recommendedTotal
    ? `${regimeSummaryLabel}, o mínimo para cobrir estes turnos${cap.variableCount === 0 ? " fixos" : ""} é <strong>${cap.recommendedTotal} ${uc.memberPlural} cadastrados</strong>${cap.variableCount === 0 && cap.shiftStats.length > 1 ? ` (${perShiftFixedParts.join(" + ")})` : ""}.`
    : "";

  if (cap.isHighDemandAnomaly) {
    const highNames = cap.highMinStaffShifts.map((s) => `"${esc(s.name)}" (${s.minStaff}/dia)`).join(", ");
    const causeHint = highNames
      ? `O campo <strong>${uc.memberCapitalPlural}/dia</strong> está muito alto em ${highNames}.`
      : shifts.length > 4
        ? `Esta unidade está com <strong>${shifts.length} turnos</strong> cadastrados simultaneamente.`
        : `A soma dos turnos exige <strong>${cap.totalDailyStaff} ${uc.memberPlural} simultâneos por dia</strong>.`;
    const displayErrors = !employees.length
      ? errors.filter((e) => !e.includes(`Cadastre ao menos 1 ${uc.memberSingular}`))
      : errors;
    const extraList = displayErrors.length
      ? `<div class="pt-2 border-t border-red-200 space-y-1 text-red-900">${displayErrors.map((e) => `<div>• ${esc(e)}</div>`).join("")}</div>`
      : warnings.length
        ? `<div class="pt-2 border-t border-red-200 space-y-1 text-red-900">${warnings.map((w) => `<div>• ${esc(w)}</div>`).join("")}</div>`
        : "";
    const secondaryCreateBtn = !employees.length
      ? `
          <button type="button" onclick="criarEquipeInicialRecomendada()" class="bg-white hover:bg-red-100 border border-red-300 text-red-900 text-xs font-semibold px-3 py-2 rounded-lg transition cursor-pointer">
            Criar ${cap.recommendedFixedTotal} mesmo assim
          </button>
          <button type="button" onclick="addEmployee()" class="bg-white hover:bg-red-100 border border-red-300 text-red-900 text-xs font-semibold px-3 py-2 rounded-lg transition cursor-pointer">
            + Apenas 1
          </button>
        `
      : "";
    return `
      <div class="rounded-xl border border-red-300 bg-red-50 p-3.5 sm:p-4 space-y-2.5 text-xs text-red-950">
        <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          <div class="space-y-1">
            <div class="font-bold uppercase tracking-wider text-red-800">Atenção: configuração incomum nos turnos ${uc.unitThis}</div>
            <div>${demandLine}</div>
            <div>${causeHint} Por isso o cálculo 5x2 resulta em <strong>${cap.recommendedTotal} ${uc.memberPlural}</strong>.</div>
            <div class="text-red-800">Para um padrão (Manhã 2/dia + Tarde 2/dia = 4/dia), o mínimo é <strong>6 ${uc.memberPlural}</strong>. Se esse valor alto foi salvo por engano, ajuste "${uc.memberCapitalPlural}/dia" nos turnos abaixo ou restaure o padrão.</div>
          </div>
          <div class="flex flex-wrap items-center gap-2 shrink-0">
            <button type="button" onclick="restaurarTurnosPadrao(true)" class="bg-red-700 hover:bg-red-800 text-white text-xs font-semibold px-3.5 py-2 rounded-lg transition cursor-pointer">
              Restaurar Padrão (2 turnos • 2/dia → 6 ${uc.memberPlural})
            </button>
            ${secondaryCreateBtn}
          </div>
        </div>
        ${extraList}
      </div>
    `;
  }

  if (!shifts.length) {
    return `
      <div class="rounded-xl border border-amber-300 bg-amber-50 p-3.5 sm:p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div class="space-y-1 text-xs text-amber-950">
          <div class="font-bold uppercase tracking-wider text-amber-900">Primeiro passo: defina os turnos ${uc.unitArticleSingular}</div>
          <div>Nenhum turno cadastrado ainda. Carregue o modelo sugerido (<strong>Manhã 05:00–13:00</strong> e <strong>Tarde 13:00–22:00</strong>, editável antes de salvar) ou adicione turnos manualmente.</div>
          <div class="text-amber-800">Nada é gravado no banco antes de você clicar em <strong>Salvar Turnos e Equipe</strong> ou avançar no assistente.</div>
        </div>
        <div class="flex flex-wrap items-center gap-2 shrink-0">
          <button type="button" onclick="confirmarRestaurarTurnosPadrao()" class="bg-amber-600 hover:bg-amber-700 text-white text-xs font-semibold px-4 py-2 rounded-lg transition cursor-pointer">
            Sugerir Turnos Padrão (Manhã + Tarde)
          </button>
          <button type="button" onclick="addShift()" class="bg-white hover:bg-amber-100 border border-amber-300 text-amber-950 text-xs font-semibold px-3 py-2 rounded-lg transition cursor-pointer">
            + Turno Manual
          </button>
          <button type="button" onclick="addShift12x36Preset()" class="bg-white hover:bg-indigo-50 border border-indigo-300 text-indigo-900 text-xs font-semibold px-3 py-2 rounded-lg transition cursor-pointer">
            + 12x36
          </button>
        </div>
      </div>
    `;
  }

  if (!employees.length) {
    const createCount = cap.recommendedFixedTotal || 6;
    return `
      <div class="rounded-xl border border-amber-300 bg-amber-50 p-3.5 sm:p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div class="space-y-1 text-xs text-amber-950">
          <div class="font-bold uppercase tracking-wider text-amber-900">Primeiro acesso ${uc.unitThis}</div>
          <div>${demandLine}</div>
          ${targetLine ? `<div>${targetLine}</div>` : ""}
          <div class="text-amber-800">Crie a equipe inicial em 1 clique e depois edite os nomes, gêneros e turnos como preferir.</div>
        </div>
        <div class="flex flex-wrap items-center gap-2 shrink-0">
          <button type="button" onclick="criarEquipeInicialRecomendada()" class="bg-amber-600 hover:bg-amber-700 text-white text-xs font-semibold px-4 py-2 rounded-lg transition cursor-pointer">
            + Criar Equipe Inicial (${createCount} ${uc.memberPlural})
          </button>
          <button type="button" onclick="addEmployee()" class="bg-white hover:bg-amber-100 border border-amber-300 text-amber-950 text-xs font-semibold px-3 py-2 rounded-lg transition cursor-pointer">
            + Apenas 1
          </button>
        </div>
      </div>
    `;
  }

  if (errors.length) {
    return `
      <div class="rounded-xl border border-red-200 bg-red-50 p-3.5 text-xs text-red-900 space-y-1">
        <div class="font-bold">Corrija antes de avançar:</div>
        ${errors.map((e) => `<div>• ${esc(e)}</div>`).join("")}
      </div>
    `;
  }

  if (warnings.length) {
    const completeBtn =
      cap.shortfallTotal > 0
        ? `<button type="button" onclick="completarEquipeRecomendada()" class="bg-amber-600 hover:bg-amber-700 text-white text-xs font-semibold px-3.5 py-1.5 rounded-lg transition cursor-pointer shrink-0">+ Completar até ${cap.recommendedTotal} ${uc.memberPlural}</button>`
        : "";
    return `
      <div class="rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-950 space-y-2">
        <div class="flex flex-wrap items-start justify-between gap-2">
          <div class="space-y-0.5">
            <div class="font-bold text-amber-900">Resumo de capacidade (${shifts.length} turno(s) • ${employees.length} ${uc.memberCountUnit}: ${cap.fixedTotalCount} fixo(s), ${cap.variableCount} variável(is))</div>
            <div>${demandLine}</div>
            ${targetLine ? `<div>${targetLine}</div>` : ""}
          </div>
          ${completeBtn}
        </div>
        <div class="pt-1.5 border-t border-amber-200/80 space-y-1 text-amber-900">
          ${warnings.map((w) => `<div>• ${esc(w)}</div>`).join("")}
        </div>
      </div>
    `;
  }

  return `
    <div class="rounded-xl border border-emerald-200 bg-emerald-50/80 p-3.5 text-xs text-emerald-950 space-y-0.5">
      <div class="font-bold text-emerald-900">Turnos e equipe prontos (${shifts.length} turno(s) • ${employees.length} ${uc.memberCountUnit}: ${cap.fixedTotalCount} fixo(s), ${cap.variableCount} variável(is))</div>
      <div>${demandLine} Equipe suficiente para fechar a escala 5x2.${teamDirty ? " Há alterações pendentes (serão salvas ao avançar)." : ""}</div>
    </div>
  `;
}

function renderWizardTeamStatusBanner() {
  const html = buildTeamStatusBannerHtml();
  const wizEl = document.getElementById("wizTeamStatusBanner");
  if (wizEl) wizEl.innerHTML = html;
  const teamEl = document.getElementById("teamCapacityBanner");
  if (teamEl) teamEl.innerHTML = html;
}

async function avancarDeTurnosEquipe() {
  clearWizardError();
  const { errors } = validateTeamSetup(false);
  if (errors.length) {
    showWizardError(errors.join(" "));
    renderWizardTeamStatusBanner();
    return;
  }
  if (teamDirty) {
    const ok = await salvarCadastroPosto();
    if (!ok) return;
  }
  goWizardStep(3);
}

function clearWizardError() {
  document.getElementById("wizardErrorBox").classList.add("hidden");
}

function showWizardError(msg) {
  const box = document.getElementById("wizardErrorBox");
  box.textContent = msg;
  box.classList.remove("hidden");
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function syncRuleCardStyles() {
  const map = [
    ["prevent24hOvertime", "card-prevent24hOvertime"],
    ["preferLunchBackup", "card-preferLunchBackup"],
    ["compensateHolidays", "card-compensateHolidays"],
    ["allow30Break", "card-allow30Break"],
    ["allow8hRevezamento", "card-allow8hRevezamento"],
    ["payHolidays100In12x36Cct", "card-payHolidays100In12x36Cct"],
    ["applyReducedHourOnProrogation", "card-applyReducedHourOnProrogation"],
  ];
  for (const [inputId, cardId] of map) {
    const inp = document.getElementById(inputId);
    const card = document.getElementById(cardId);
    if (inp && card) card.classList.toggle("selected", inp.checked);
  }
}

function getCurrentPeriodBounds() {
  const startIso = document.getElementById("startDate").value;
  const numDays = Math.min(90, Math.max(30, +document.getElementById("numDays").value || 35));
  const endIso = startIso ? addDaysISO(startIso, numDays - 1) : "";
  return { startIso, numDays, endIso };
}

function countHolidaysInCurrentPeriod() {
  const { startIso, endIso } = getCurrentPeriodBounds();
  if (!startIso) return 0;
  let c = 0;
  for (const iso of selectedHolidays.keys()) {
    if (iso >= startIso && iso <= endIso) c++;
  }
  return c;
}

function countClosedInCurrentPeriod() {
  const { startIso, endIso } = getCurrentPeriodBounds();
  if (!startIso) return 0;
  let c = 0;
  for (const iso of selectedHolidays.keys()) {
    if (iso >= startIso && iso <= endIso && getHolidayEntry(iso)?.closed) c++;
  }
  return c;
}

async function onPeriodChange(savePeriod = false) {
  const { startIso, numDays, endIso } = getCurrentPeriodBounds();
  if (startIso) {
    const dt = parseISODateLocal(startIso);
    calYear = dt.getFullYear();
    calMonth = dt.getMonth();

    const cap = legalWeeklyHoursForISO(startIso);
    const capBadge = document.getElementById("wizLegalCapBadge");
    capBadge.title = "Limite semanal da escala 5x2 definido pela EC nº 141/2026 e Portaria MTE nº 2.041/2026 (44h → 42h → 40h).";
    capBadge.innerHTML = `
      <span class="w-2 h-2 rounded-full bg-teal-600"></span>
      Limite por semana: <strong>${cap}h</strong>
    `;
    document.getElementById("wizPeriodRangePreview").innerHTML =
      `Cobertura: <strong>${formatBR(startIso)}</strong> até <strong>${formatBR(endIso)}</strong> (${numDays} dias)`;
    preMarcarFeriadosNacionais();
  }

  renderCalendar();
  renderWizardAbsences();
  if (savePeriod) {
    await salvarFeriadosPosto(true);
    await aplicarViradaAutomatica(false);
  }
  renderExternalContinuityPanel();
}

/* ===================== CONTINUIDADE DE ESCALA ANTERIOR (CAMINHO B) ===================== */

const SHORT_WD_PT = ["Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb"];

function formatShortDayMonth(iso) {
  if (!iso || !iso.includes("-")) return iso || "";
  const [, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}`;
}

function getContinuityCalendarContext(startIso) {
  if (!startIso) return null;
  const startDt = parseISODateLocal(startIso);
  const startWeekday = (startDt.getDay() + 6) % 7; // 0=Seg .. 6=Dom
  const prev6 = [];
  for (let offset = 6; offset >= 1; offset--) {
    const iso = addDaysISO(startIso, -offset);
    const dt = parseISODateLocal(iso);
    const idx = 6 - offset; // 0..5
    prev6.push({
      iso,
      idx,
      offset,
      wdLabel: SHORT_WD_PT[dt.getDay()],
      shortDate: formatShortDayMonth(iso),
      isSunday: dt.getDay() === 0,
      isSameIsoWeek: startWeekday > 0 && idx >= 6 - startWeekday,
    });
  }
  const sun1Iso = startWeekday === 6 ? addDaysISO(startIso, -7) : addDaysISO(startIso, -(startWeekday + 1));
  const sun2Iso = addDaysISO(sun1Iso, -7);
  const sun1InPrev6Idx = prev6.findIndex((d) => d.iso === sun1Iso);
  const firstSundayIso = startWeekday === 6 ? startIso : addDaysISO(startIso, 6 - startWeekday);
  return {
    startIso,
    startWeekday,
    prev6,
    sun1Iso,
    sun2Iso,
    sun1Short: formatShortDayMonth(sun1Iso),
    sun2Short: formatShortDayMonth(sun2Iso),
    sun1InPrev6Idx,
    firstSundayIso,
    firstSundayShort: formatShortDayMonth(firstSundayIso),
  };
}

function ensureExternalHistoryEntry(emp) {
  if (!externalHistoryByEmp[emp.id]) {
    externalHistoryByEmp[emp.id] = {
      sun2: false,
      sun1: false,
      prevDays: [false, false, false, false, false, false],
      lastShiftName: "",
      lastShift12Day: 0,
      lastShift12Name: "",
    };
  }
  return externalHistoryByEmp[emp.id];
}

function populateExternalHistoryFromCarryover(data, startIso) {
  const ctx = getContinuityCalendarContext(startIso);
  if (!ctx || !data?.carryover) return;
  for (const emp of employees) {
    const c = data.carryover[emp.id];
    const st = ensureExternalHistoryEntry(emp);
    if (!c) {
      st.sun2 = false;
      st.sun1 = false;
      st.prevDays = [false, false, false, false, false, false];
      st.lastShiftName = "";
      st.lastShift12Day = 0;
      st.lastShift12Name = "";
      continue;
    }
    const streak = Number(c.prev_sundays_streak) || 0;
    st.sun1 = streak >= 1;
    st.sun2 = streak >= 2;
    if (Array.isArray(c.prev_6_days_worked) && c.prev_6_days_worked.length === 6) {
      st.prevDays = c.prev_6_days_worked.map(Boolean);
    } else {
      const consec = Math.min(6, Math.max(0, Number(c.prev_consecutive_days) || 0));
      st.prevDays = [0, 1, 2, 3, 4, 5].map((i) => i >= 6 - consec);
    }
    if (ctx.sun1InPrev6Idx >= 0 && (emp.work_regime || "5x2") === "5x2") {
      st.prevDays[ctx.sun1InPrev6Idx] = st.sun1;
    }
    st.lastShiftName = c.prev_last_shift_name || "";
    const dAgo = Number(c.prev_last_work_days_ago) || (c.prev_worked_last_day ? 1 : 0);
    st.lastShift12Day = dAgo === 1 || dAgo === 2 ? dAgo : 0;
    st.lastShift12Name = c.prev_last_shift_name || "";
  }
}

function zeroEmployeesCarryoverFields() {
  for (const emp of employees) {
    emp.prev_sundays_streak = 0;
    emp.prev_consecutive_days = 0;
    emp.prev_last_shift_end_offset_min = null;
    emp.prev_iso_week_days_worked = 0;
    emp.prev_iso_week_units_worked = 0;
  }
}

function syncEmployeeContinuityFromState() {
  const { startIso } = getCurrentPeriodBounds();
  if (carryoverMode === "none") {
    zeroEmployeesCarryoverFields();
    return;
  }
  if (carryoverMode === "auto" && !carryoverAutoAdjusted && lastCarryoverData?.found) {
    for (const emp of employees) {
      const c = lastCarryoverData.carryover?.[emp.id];
      if (c) {
        emp.prev_sundays_streak = Number(c.prev_sundays_streak) || 0;
        emp.prev_consecutive_days = Number(c.prev_consecutive_days) || 0;
        emp.prev_last_shift_end_offset_min = c.prev_last_shift_end_offset_min ?? null;
        emp.prev_iso_week_days_worked = Number(c.prev_iso_week_days_worked) || 0;
        emp.prev_iso_week_units_worked = Number(c.prev_iso_week_units_worked) || 0;
      } else {
        emp.prev_sundays_streak = 0;
        emp.prev_consecutive_days = 0;
        emp.prev_last_shift_end_offset_min = null;
        emp.prev_iso_week_days_worked = 0;
        emp.prev_iso_week_units_worked = 0;
      }
    }
    return;
  }
  const ctx = getContinuityCalendarContext(startIso);
  if (!ctx) return;

  const shifts5 = shifts.filter((s) => (s.regime || "5x2") === "5x2");
  const shifts12 = shifts.filter((s) => (s.regime || "5x2") === "12x36");

  for (const emp of employees) {
    const st = ensureExternalHistoryEntry(emp);
    const reg = emp.work_regime || "5x2";
    if (reg === "12x36") {
      emp.prev_sundays_streak = emp.gender === "F" && st.sun1 ? 1 : 0;
      emp.prev_iso_week_days_worked = 0;
      emp.prev_iso_week_units_worked = 0;
      const day12 = Number(st.lastShift12Day) || 0;
      emp.prev_consecutive_days = day12 === 1 ? 1 : 0;
      if (day12 === 1 || day12 === 2) {
        const chosen12 =
          (emp.fixed_shift ? shifts12.find((s) => s.name === emp.fixed_shift) : null) ||
          (st.lastShift12Name ? shifts12.find((s) => s.name === st.lastShift12Name) : null) ||
          shifts12[0] ||
          null;
        const endMin = chosen12 ? parseHHMM(chosen12.end_hhmm) : null;
        emp.prev_last_shift_end_offset_min = endMin !== null ? -1440 * day12 + endMin : null;
      } else {
        emp.prev_last_shift_end_offset_min = null;
      }
    } else {
      if (ctx.sun1InPrev6Idx >= 0) {
        st.sun1 = !!st.prevDays[ctx.sun1InPrev6Idx];
      }
      emp.prev_sundays_streak = st.sun1 ? (emp.gender === "M" && st.sun2 ? 2 : 1) : 0;

      let consec = 0;
      for (let i = 5; i >= 0; i--) {
        if (st.prevDays[i]) consec++;
        else break;
      }
      emp.prev_consecutive_days = consec;

      let lastDaysAgo = 0;
      for (let i = 5; i >= 3; i--) {
        if (st.prevDays[i]) {
          lastDaysAgo = 6 - i;
          break;
        }
      }
      if (lastDaysAgo > 0) {
        const chosen5 = emp.fixed_shift
          ? shifts5.find((s) => s.name === emp.fixed_shift) || null
          : st.lastShiftName
            ? shifts5.find((s) => s.name === st.lastShiftName) || null
            : null;
        const endMin = chosen5 ? parseHHMM(chosen5.end_hhmm) : null;
        emp.prev_last_shift_end_offset_min = endMin !== null ? -1440 * lastDaysAgo + endMin : null;
      } else {
        emp.prev_last_shift_end_offset_min = null;
      }

      let isoDays = 0;
      for (let i = 0; i < 6; i++) {
        if (ctx.prev6[i].isSameIsoWeek && st.prevDays[i]) isoDays++;
      }
      emp.prev_iso_week_days_worked = isoDays;
      if (isoDays > 0) {
        const ref5 =
          (emp.fixed_shift ? shifts5.find((s) => s.name === emp.fixed_shift) : null) ||
          (st.lastShiftName ? shifts5.find((s) => s.name === st.lastShiftName) : null) ||
          shifts5[0] ||
          null;
        const prevM = ref5 ? computeShiftPreview(ref5) : null;
        emp.prev_iso_week_units_worked = prevM?.valid ? isoDays * Math.round(prevM.compMin * 7) : 0;
      } else {
        emp.prev_iso_week_units_worked = 0;
      }
    }
  }
}

function countEmployeesWithCarryoverHistory() {
  return employees.filter(
    (e) =>
      (Number(e.prev_sundays_streak) || 0) > 0 ||
      (Number(e.prev_consecutive_days) || 0) > 0 ||
      e.prev_last_shift_end_offset_min !== null && e.prev_last_shift_end_offset_min !== undefined ||
      (Number(e.prev_iso_week_days_worked) || 0) > 0
  ).length;
}

function empHasAbsenceOnISO(emp, iso) {
  for (const ab of emp.absences || []) {
    const s = ab.start || "";
    const e = ab.end || s;
    if (s && iso >= s && iso <= e) return true;
  }
  return false;
}

function validateCarryoverFeasibility() {
  const warnings = [];
  if (carryoverMode === "none") return warnings;
  const { startIso } = getCurrentPeriodBounds();
  const ctx = getContinuityCalendarContext(startIso);
  if (!ctx || !shifts.length || !employees.length) return warnings;

  syncEmployeeContinuityFromState();

  const startClosed = !!getHolidayEntry(startIso)?.closed;
  const firstSunClosed = !!getHolidayEntry(ctx.firstSundayIso)?.closed;
  const startWdKey = WEEKDAY_SPECS[ctx.startWeekday]?.key || "seg";

  for (const s of shifts) {
    const reg = s.regime || "5x2";
    const sStart = parseHHMM(s.start_hhmm);
    const eligible = employees.filter(
      (e) => (e.work_regime || "5x2") === reg && (!e.fixed_shift || e.fixed_shift === s.name)
    );

    if (!startClosed) {
      const minDay1 = getShiftMinForWeekday(s, startWdKey);
      const availDay1 = eligible.filter((e) => {
        if (empHasAbsenceOnISO(e, startIso)) return false;
        const prevConsec = Number(e.prev_consecutive_days) || 0;
        const prevEnd = e.prev_last_shift_end_offset_min;
        const prevSun = Number(e.prev_sundays_streak) || 0;
        const prevIsoDays = Number(e.prev_iso_week_days_worked) || 0;
        if (ctx.startWeekday === 6) {
          if (e.gender === "F" && prevSun >= 1) return false;
          if (reg === "5x2" && e.gender === "M" && prevSun >= 2) return false;
        }
        if (reg === "12x36") {
          if (prevConsec >= 1) return false;
          if (prevEnd !== null && prevEnd !== undefined && sStart !== null && sStart - prevEnd < 2160) return false;
        } else {
          if (prevConsec >= 6) return false;
          if (prevIsoDays >= 5) return false;
          if (prevEnd !== null && prevEnd !== undefined && sStart !== null) {
            const dAgo = prevConsec >= 1 ? 1 : prevEnd >= -2340 ? 2 : 3;
            const reqMin = dAgo === 1 ? 660 : dAgo === 2 ? 2100 : 3540;
            if (sStart - prevEnd < reqMin) return false;
          }
        }
        return true;
      }).length;
      if (availDay1 < minDay1) {
        warnings.push(
          `Virada no 1º dia (${formatBR(startIso)}): com o histórico informado, apenas ${availDay1} frentista(s) podem trabalhar no turno "${s.name}", mas o mínimo configurado é ${minDay1}. Confira se os últimos dias marcados estão corretos.`
        );
      }
    }

    if (!firstSunClosed) {
      const minSun = getShiftMinForWeekday(s, "dom");
      const availSun = eligible.filter((e) => {
        if (empHasAbsenceOnISO(e, ctx.firstSundayIso)) return false;
        const prevSun = Number(e.prev_sundays_streak) || 0;
        if (e.gender === "F" && prevSun >= 1) return false;
        if (reg === "5x2" && e.gender === "M" && prevSun >= 2) return false;
        return true;
      }).length;
      if (availSun < minSun) {
        warnings.push(
          `Virada no 1º domingo (${formatBR(ctx.firstSundayIso)}): com os domingos anteriores marcados, apenas ${availSun} frentista(s) podem trabalhar no turno "${s.name}", abaixo do mínimo de ${minSun}. Confira se os domingos marcados estão corretos.`
        );
      }
    }
  }
  return warnings;
}

function setCarryoverMode(mode) {
  carryoverMode = mode === "external" ? "external" : "none";
  carryoverAutoAdjusted = false;
  showCarryoverEditorInStep2 = carryoverMode === "external";
  syncEmployeeContinuityFromState();
  renderCarryoverStep1Panel();
  renderExternalContinuityPanel();
}

function abrirAjusteViradaEtapa2() {
  showCarryoverEditorInStep2 = true;
  if (carryoverMode === "auto" && lastCarryoverData?.found) {
    const { startIso } = getCurrentPeriodBounds();
    populateExternalHistoryFromCarryover(lastCarryoverData, startIso);
  }
  goWizardStep(2);
  setTimeout(() => {
    document.getElementById("wizContinuitySection")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, 60);
}

function limparContinuidadeExterna() {
  externalHistoryByEmp = {};
  if (carryoverMode === "auto") carryoverAutoAdjusted = true;
  syncEmployeeContinuityFromState();
  renderExternalContinuityPanel();
  showToast("Marcações de continuidade zeradas.", "info");
}

function toggleExternalSun(empId, which) {
  const emp = employees.find((e) => e.id === empId);
  if (!emp) return;
  const { startIso } = getCurrentPeriodBounds();
  const ctx = getContinuityCalendarContext(startIso);
  const st = ensureExternalHistoryEntry(emp);
  if (which === 2) {
    st.sun2 = !st.sun2;
  } else {
    st.sun1 = !st.sun1;
    if ((emp.work_regime || "5x2") === "5x2" && ctx && ctx.sun1InPrev6Idx >= 0) {
      st.prevDays[ctx.sun1InPrev6Idx] = st.sun1;
    }
  }
  if (carryoverMode === "auto") carryoverAutoAdjusted = true;
  syncEmployeeContinuityFromState();
  renderExternalContinuityPanel();
}

function toggleExternalPrevDay(empId, dayIdx) {
  const emp = employees.find((e) => e.id === empId);
  if (!emp) return;
  const { startIso } = getCurrentPeriodBounds();
  const ctx = getContinuityCalendarContext(startIso);
  const st = ensureExternalHistoryEntry(emp);
  st.prevDays[dayIdx] = !st.prevDays[dayIdx];
  if (ctx && dayIdx === ctx.sun1InPrev6Idx) {
    st.sun1 = !!st.prevDays[dayIdx];
  }
  if (carryoverMode === "auto") carryoverAutoAdjusted = true;
  syncEmployeeContinuityFromState();
  renderExternalContinuityPanel();
}

function setExternalLastShift5x2(empId, shiftName) {
  const emp = employees.find((e) => e.id === empId);
  if (!emp) return;
  const st = ensureExternalHistoryEntry(emp);
  st.lastShiftName = shiftName || "";
  if (carryoverMode === "auto") carryoverAutoAdjusted = true;
  syncEmployeeContinuityFromState();
  renderExternalContinuityPanel();
}

function setExternalLast12x36(empId, dayVal, shiftName) {
  const emp = employees.find((e) => e.id === empId);
  if (!emp) return;
  const { startIso } = getCurrentPeriodBounds();
  const ctx = getContinuityCalendarContext(startIso);
  const st = ensureExternalHistoryEntry(emp);
  if (dayVal !== null && dayVal !== undefined) {
    const parsedDay = Number(dayVal) || 0;
    st.lastShift12Day = parsedDay;
    if (emp.gender === "F" && ctx) {
      if ((parsedDay === 1 && ctx.sun1InPrev6Idx === 5) || (parsedDay === 2 && ctx.sun1InPrev6Idx === 4)) {
        st.sun1 = true;
      }
    }
  }
  if (shiftName !== null && shiftName !== undefined) {
    st.lastShift12Name = shiftName;
  }
  if (carryoverMode === "auto") carryoverAutoAdjusted = true;
  syncEmployeeContinuityFromState();
  renderExternalContinuityPanel();
}

function describeEmployeeContinuityEffect(emp, ctx) {
  const reg = emp.work_regime || "5x2";
  const parts = [];
  const sun = Number(emp.prev_sundays_streak) || 0;
  const consec = Number(emp.prev_consecutive_days) || 0;
  const isoDays = Number(emp.prev_iso_week_days_worked) || 0;
  if (reg === "12x36") {
    if (consec >= 1) parts.push("Folga obrigatória no 1º dia");
    else if (emp.prev_last_shift_end_offset_min !== null && emp.prev_last_shift_end_offset_min !== undefined) {
      parts.push("Respeita 36h desde o último plantão");
    }
    if (emp.gender === "F" && sun >= 1) parts.push(`Folga no 1º dom (${ctx.firstSundayShort})`);
  } else {
    if (emp.gender === "F" && sun >= 1) parts.push(`Folga no 1º dom (${ctx.firstSundayShort})`);
    else if (emp.gender === "M" && sun >= 2) parts.push(`Folga no 1º dom (${ctx.firstSundayShort})`);
    else if (emp.gender === "M" && sun === 1) parts.push("Máx. 1 dos 2 primeiros doms");
    if (consec >= 6) parts.push("Folga obrigatória no 1º dia (6d seg.)");
    else if (consec > 0) parts.push(`${consec}d seguidos (máx. +${6 - consec}d no início)`);
    if (isoDays > 0) parts.push(`${isoDays}d já na 1ª semana`);
  }
  return parts.length ? parts.join(" • ") : "Sem restrição na virada";
}

function renderExternalContinuityPanel() {
  const section = document.getElementById("wizContinuitySection");
  const bodyEl = document.getElementById("wizContinuityBody");
  const warnEl = document.getElementById("wizContinuityWarnings");
  const startLbl = document.getElementById("wizContinuityStartLabel");
  const subEl = document.getElementById("wizContinuitySubtitle");
  if (!section || !bodyEl) return;

  const shouldShow = carryoverMode === "external" || showCarryoverEditorInStep2;
  section.classList.toggle("hidden", !shouldShow);
  if (!shouldShow) return;

  const { startIso } = getCurrentPeriodBounds();
  const ctx = getContinuityCalendarContext(startIso);
  if (!ctx) return;

  if (startLbl) startLbl.textContent = `(antes de ${formatBR(startIso)})`;
  if (subEl) {
    subEl.textContent =
      carryoverMode === "auto"
        ? `Pré-preenchido com a escala anterior encerrada em ${formatBR(lastCarryoverData?.source_end_date)}. Ajuste apenas se houve alguma exceção de última hora.`
        : `Informe abaixo o que cada frentista fez nos dias antes de ${formatBR(startIso)}.`;
  }

  syncEmployeeContinuityFromState();

  const has12 = !employees.length || employees.some((e) => (e.work_regime || "5x2") === "12x36");
  const has5 = !employees.length || employees.some((e) => (e.work_regime || "5x2") !== "12x36");
  for (const [id, show] of [
    ["wizContinuityTip5x2", has5],
    ["wizContinuityLegend5x2", has5],
    ["wizContinuityTip12x36", has12],
    ["wizContinuityLegend12x36", has12],
  ]) {
    document.getElementById(id)?.classList.toggle("hidden", !show);
  }

  const feasWarnings = validateCarryoverFeasibility();
  if (warnEl) {
    warnEl.innerHTML = feasWarnings
      .map(
        (w) =>
          `<div class="p-2.5 rounded-xl bg-amber-50 border border-amber-300 text-amber-950 text-xs font-medium">${esc(w)}</div>`
      )
      .join("");
  }

  if (!employees.length) {
    bodyEl.innerHTML = `<div class="p-3 rounded-xl bg-white border border-slate-200 text-xs text-slate-500">Cadastre os frentistas acima primeiro para preencher o histórico de virada de cada um.</div>`;
    return;
  }

  const shifts5 = shifts.filter((s) => (s.regime || "5x2") === "5x2");
  const shifts12 = shifts.filter((s) => (s.regime || "5x2") === "12x36");
  const d1Short = ctx.prev6[5].shortDate;
  const d2Short = ctx.prev6[4].shortDate;

  bodyEl.innerHTML = employees
    .map((emp) => {
      const st = ensureExternalHistoryEntry(emp);
      const reg = emp.work_regime || "5x2";
      const is12 = reg === "12x36";
      const eidAttr = esc(emp.id);
      const effectText = describeEmployeeContinuityEffect(emp, ctx);
      const hasEffect = effectText !== "Sem restrição na virada";

      if (is12) {
        const day12 = Number(st.lastShift12Day) || 0;
        const sunHtml12 =
          emp.gender === "F"
            ? `<label class="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-[11px] font-semibold cursor-pointer select-none ${
                st.sun1 ? "bg-amber-100 border-amber-400 text-amber-950" : "bg-slate-50 border-slate-200 text-slate-600 hover:bg-slate-100"
              }">
                <input type="checkbox" class="accent-amber-600" ${st.sun1 ? "checked" : ""} data-change-action="external-sun" data-emp-id="${eidAttr}" data-which="1" />
                <span>Dom ${ctx.sun1Short}</span>
              </label>`
            : `<span class="text-[11px] text-slate-400 italic">Não se aplica (12x36 masc.)</span>`;

        const showShift12Pick = (day12 === 1 || day12 === 2) && !emp.fixed_shift && shifts12.length > 0;
        const shift12Html =
          day12 === 1 || day12 === 2
            ? emp.fixed_shift
              ? `<span class="text-[11px] text-indigo-700 font-medium">Turno fixo: ${esc(emp.fixed_shift)}</span>`
              : showShift12Pick
                ? `<select class="border border-indigo-200 rounded-lg px-2 py-1 bg-white text-[11px]" data-change-action="external-last12-shift" data-emp-id="${eidAttr}">
                    ${shifts12.map((s) => `<option value="${esc(s.name)}" ${(st.lastShift12Name || shifts12[0].name) === s.name ? "selected" : ""}>${esc(s.name)} (${esc(s.start_hhmm)}–${esc(s.end_hhmm)})</option>`).join("")}
                  </select>`
                : ""
            : "";

        return `
          <div class="bg-white border-2 border-indigo-300 rounded-xl p-3 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
            <div class="min-w-[170px]">
              <div class="flex items-center gap-1.5 flex-wrap">
                <span class="font-bold text-xs text-slate-900">${esc(emp.name)}</span>
                <span class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px] font-semibold">${emp.gender}</span>
                <span class="px-1.5 py-0.5 rounded bg-indigo-100 text-indigo-800 text-[10px] font-bold">12x36</span>
              </div>
              <div class="text-[11px] mt-0.5 ${hasEffect ? "text-indigo-700 font-semibold" : "text-slate-400"}">${esc(effectText)}</div>
            </div>
            <div class="flex flex-wrap items-center gap-3 flex-1">
              <div class="flex items-center gap-1.5">
                <span class="text-[10px] uppercase font-bold text-slate-400">Domingo:</span>
                ${sunHtml12}
              </div>
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="text-[10px] uppercase font-bold text-slate-400">Último plantão:</span>
                <select class="border border-slate-300 rounded-lg px-2 py-1.5 bg-white text-[11px] font-medium" data-change-action="external-last12-day" data-emp-id="${eidAttr}">
                  <option value="0" ${day12 === 0 ? "selected" : ""}>Folgou nos últimos 2 dias</option>
                  <option value="1" ${day12 === 1 ? "selected" : ""}>Trabalhou ontem (${d1Short})</option>
                  <option value="2" ${day12 === 2 ? "selected" : ""}>Trabalhou anteontem (${d2Short})</option>
                </select>
                ${shift12Html}
              </div>
            </div>
          </div>
        `;
      }

      // Regime 5x2
      const sun2Toggle =
        emp.gender === "M"
          ? `<label class="inline-flex items-center gap-1.5 px-2 py-1 rounded-lg border text-[11px] font-semibold cursor-pointer select-none ${
              st.sun2 ? "bg-amber-100 border-amber-400 text-amber-950" : "bg-slate-50 border-slate-200 text-slate-600 hover:bg-slate-100"
            }" title="Penúltimo domingo antes do início da escala">
              <input type="checkbox" class="accent-amber-600" ${st.sun2 ? "checked" : ""} data-change-action="external-sun" data-emp-id="${eidAttr}" data-which="2" />
              <span>Dom ${ctx.sun2Short}</span>
            </label>`
          : "";
      const sun1Toggle = `<label class="inline-flex items-center gap-1.5 px-2 py-1 rounded-lg border text-[11px] font-semibold cursor-pointer select-none ${
        st.sun1 ? "bg-amber-100 border-amber-400 text-amber-950" : "bg-slate-50 border-slate-200 text-slate-600 hover:bg-slate-100"
      }" title="Último domingo antes do início da escala${ctx.sun1InPrev6Idx >= 0 ? " (sincronizado com os últimos 6 dias)" : ""}">
        <input type="checkbox" class="accent-amber-600" ${st.sun1 ? "checked" : ""} data-change-action="external-sun" data-emp-id="${eidAttr}" data-which="1" />
        <span>Dom ${ctx.sun1Short}</span>
      </label>`;

      const chipsHtml = ctx.prev6
        .map((dObj) => {
          const active = !!st.prevDays[dObj.idx];
          const cls = active
            ? dObj.isSunday
              ? "bg-amber-500 text-white border-amber-600 font-bold"
              : "bg-teal-700 text-white border-teal-800 font-bold"
            : dObj.isSunday
              ? "bg-amber-50/60 text-amber-900 border-amber-200 hover:bg-amber-100"
              : "bg-slate-50 text-slate-600 border-slate-200 hover:bg-slate-100";
          const weekRing = dObj.isSameIsoWeek ? " ring-2 ring-teal-400" : "";
          return `<button type="button" data-click-action="external-prev-day" data-emp-id="${eidAttr}" data-day-idx="${Number(dObj.idx)}"
            class="px-2 py-1 rounded-lg border text-[11px] leading-tight transition cursor-pointer${weekRing} ${cls}"
            title="${dObj.wdLabel} ${dObj.shortDate}${dObj.isSameIsoWeek ? " (mesma semana da 1ª semana da escala)" : ""}${dObj.isSunday ? " • sincronizado com domingo anterior" : ""}">
            ${dObj.wdLabel} ${dObj.shortDate}
          </button>`;
        })
        .join("");

      const workedRecent3 = st.prevDays[3] || st.prevDays[4] || st.prevDays[5];
      const varShiftPicker =
        !emp.fixed_shift && workedRecent3 && shifts5.length > 0
          ? `<div class="flex items-center gap-1.5">
              <span class="text-[10px] uppercase font-bold text-slate-400">Último turno:</span>
              <select class="border border-slate-300 rounded-lg px-2 py-1 bg-white text-[11px]" data-change-action="external-last-shift" data-emp-id="${eidAttr}">
                <option value="">Não informar</option>
                ${shifts5.map((s) => `<option value="${esc(s.name)}" ${st.lastShiftName === s.name ? "selected" : ""}>${esc(s.name)} (${esc(s.start_hhmm)}–${esc(s.end_hhmm)})</option>`).join("")}
              </select>
            </div>`
          : "";

      return `
        <div class="bg-white border border-slate-200 rounded-xl p-3 flex flex-col xl:flex-row xl:items-center justify-between gap-3">
          <div class="min-w-[170px]">
            <div class="flex items-center gap-1.5 flex-wrap">
              <span class="font-bold text-xs text-slate-900">${esc(emp.name)}</span>
              <span class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px] font-semibold">${emp.gender}</span>
              <span class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px]">${emp.fixed_shift ? esc(emp.fixed_shift) : "Variável"}</span>
            </div>
            <div class="text-[11px] mt-0.5 ${hasEffect ? "text-teal-800 font-semibold" : "text-slate-400"}">${esc(effectText)}</div>
          </div>
          <div class="flex flex-wrap items-center gap-3 flex-1">
            <div class="flex items-center gap-1.5 flex-wrap">
              <span class="text-[10px] uppercase font-bold text-slate-400">Domingos:</span>
              ${sun2Toggle}
              ${sun1Toggle}
            </div>
            <div class="flex items-center gap-1 flex-wrap">
              <span class="text-[10px] uppercase font-bold text-slate-400 mr-0.5">Últimos 6 dias:</span>
              ${chipsHtml}
            </div>
            ${varShiftPicker}
          </div>
        </div>
      `;
    })
    .join("");
}

function renderCarryoverStep1Panel() {
  const statusBox = document.getElementById("carryoverStatusBox");
  const listEl = document.getElementById("carryoverDetailsList");
  if (!statusBox || !listEl) return;

  const { startIso } = getCurrentPeriodBounds();
  if (!startIso) return;
  const data = lastCarryoverData;

  if (data?.found) {
    const isDraft = (data.source_status || "draft") !== "published";
    const draftNotice = isDraft
      ? `<div class="mt-1.5 p-2 rounded-lg bg-amber-50 border border-amber-200 text-amber-900 text-[11px]">
          Aviso: esta virada foi lida de um <strong>rascunho ainda não publicado</strong>. Se quiser congelar a referência oficial, publique a escala anterior.
        </div>`
      : "";
    const adjustedBadge = carryoverAutoAdjusted
      ? `<span class="ml-1.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 text-[10px] font-bold">com ajustes manuais</span>`
      : "";
    const syncedCount = employees.filter((e) => data.carryover?.[e.id]).length;
    statusBox.innerHTML = `
      <div class="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-900 font-medium flex flex-wrap items-center justify-between gap-2">
        <span>
          Virada automática aplicada da escala encerrada em <strong>${formatBR(data.source_end_date)}</strong> (${syncedCount} frentista(s) sincronizado(s)).${adjustedBadge}
        </span>
        <button type="button" onclick="abrirAjusteViradaEtapa2()" class="text-[11px] font-semibold text-teal-800 hover:text-teal-950 underline cursor-pointer shrink-0">
          Revisar ou ajustar na Etapa 2
        </button>
      </div>
      ${draftNotice}
    `;

    const highlighted = [];
    for (const emp of employees) {
      const c = data.carryover?.[emp.id];
      if (
        c &&
        (c.prev_sundays_streak > 0 ||
          c.prev_consecutive_days >= 4 ||
          (c.prev_iso_week_days_worked || 0) > 0 ||
          ((emp.work_regime || "5x2") === "12x36" && c.prev_worked_last_day))
      ) {
        highlighted.push({ emp, ...c });
      }
    }
    listEl.innerHTML = !highlighted.length
      ? `<div class="col-span-full text-[11px] text-slate-500 pt-1">Nenhum frentista em alerta de domingo consecutivo ou sequência longa na virada.</div>`
      : highlighted
          .map(
            ({ emp, prev_sundays_streak, prev_consecutive_days, prev_worked_last_day, prev_last_shift_name, prev_iso_week_days_worked }) => `
            <div class="bg-white border border-slate-200 rounded-lg px-2.5 py-2 text-[11px]">
              <div class="font-bold text-slate-800">${esc(emp.name)} <span class="font-normal text-slate-400">(${emp.gender}${emp.work_regime === "12x36" ? " • 12x36" : ""})</span></div>
              <div class="text-slate-600 mt-0.5">
                ${emp.work_regime === "12x36" && prev_worked_last_day ? `<span class="text-indigo-700 font-semibold">Trabalhou último dia (${esc(prev_last_shift_name || "12x36")}) → folga dia 1</span>` : ""}
                ${prev_sundays_streak > 0 ? `${emp.work_regime === "12x36" && prev_worked_last_day ? " • " : ""}<span class="text-amber-700 font-semibold">${prev_sundays_streak} dom. seg.</span>` : ""}
                ${emp.work_regime !== "12x36" && prev_consecutive_days > 0 ? `${prev_sundays_streak > 0 ? " • " : ""}<span>${prev_consecutive_days} dias seguidos</span>` : ""}
                ${emp.work_regime !== "12x36" && (prev_iso_week_days_worked || 0) > 0 ? ` • <span>${prev_iso_week_days_worked}d já na semana</span>` : ""}
              </div>
            </div>
          `
          )
          .join("");
    return;
  }

  // Sem escala anterior no ESCALA: escolha binária simples
  const isExt = carryoverMode === "external";
  statusBox.innerHTML = `
    <div class="space-y-2">
      <div class="text-xs font-semibold text-slate-700">
        Sua equipe já estava trabalhando em outra escala antes de <strong>${formatBR(startIso)}</strong>?
      </div>
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
        <button type="button" id="btnCarryoverModeNone" onclick="setCarryoverMode('none')"
          class="text-left p-2.5 rounded-xl border transition cursor-pointer ${
            !isExt ? "bg-white border-teal-600 ring-2 ring-teal-500/20" : "bg-white/70 border-slate-200 hover:border-slate-300"
          }">
          <div class="flex items-center gap-2">
            <span class="w-3.5 h-3.5 rounded-full border-2 flex items-center justify-center ${!isExt ? "border-teal-600" : "border-slate-300"}">
              ${!isExt ? `<span class="w-1.5 h-1.5 rounded-full bg-teal-600"></span>` : ""}
            </span>
            <span class="font-bold text-xs text-slate-900">Começar do zero</span>
          </div>
          <p class="text-[11px] text-slate-500 mt-1 pl-5">Sem histórico anterior (ideal para posto novo ou simulação).</p>
        </button>
        <button type="button" id="btnCarryoverModeExternal" onclick="setCarryoverMode('external')"
          class="text-left p-2.5 rounded-xl border transition cursor-pointer ${
            isExt ? "bg-teal-50 border-teal-600 ring-2 ring-teal-500/20" : "bg-white/70 border-slate-200 hover:border-slate-300"
          }">
          <div class="flex items-center gap-2">
            <span class="w-3.5 h-3.5 rounded-full border-2 flex items-center justify-center ${isExt ? "border-teal-600" : "border-slate-300"}">
              ${isExt ? `<span class="w-1.5 h-1.5 rounded-full bg-teal-600"></span>` : ""}
            </span>
            <span class="font-bold text-xs text-slate-900">Já existe uma escala rodando antes de ${formatBR(startIso)}</span>
          </div>
          <p class="text-[11px] text-slate-600 mt-1 pl-5">Na Etapa 2, marque os últimos domingos e dias trabalhados de cada frentista.</p>
        </button>
      </div>
    </div>
  `;
  listEl.innerHTML = isExt
    ? `<div class="col-span-full p-2 rounded-lg bg-teal-50/80 border border-teal-200 text-[11px] text-teal-900">
        Na <strong>Etapa 2 (Turnos &amp; Equipe)</strong>, o bloco <strong>Continuidade da escala anterior</strong> estará aberto logo abaixo da equipe para você marcar quem trabalhou antes de ${formatBR(startIso)}.
      </div>`
    : "";
}

async function aplicarViradaAutomatica(showFeedback = false) {
  if (!currentStationId || !canEditCurrent()) return;

  const { startIso } = getCurrentPeriodBounds();
  if (!startIso) return;

  const res = await fetch(`/api/stations/${currentStationId}/carryover?start_date=${startIso}`, noCache);
  if (!res.ok) return;
  const data = await res.json();
  lastCarryoverData = data;

  if (!data.found) {
    if (carryoverMode === "auto") {
      carryoverMode = "none";
      showCarryoverEditorInStep2 = false;
    }
    carryoverAutoAdjusted = false;
    syncEmployeeContinuityFromState();
    renderCarryoverStep1Panel();
    renderExternalContinuityPanel();
    if (showFeedback) showToast("Não há escala salva imediatamente anterior à data informada.", "info");
    return;
  }

  carryoverMode = "auto";
  carryoverAutoAdjusted = false;
  showCarryoverEditorInStep2 = false;

  let updated = 0;
  for (const emp of employees) {
    const c = data.carryover[emp.id];
    if (c) {
      emp.prev_sundays_streak = c.prev_sundays_streak;
      emp.prev_consecutive_days = c.prev_consecutive_days;
      emp.prev_last_shift_end_offset_min = c.prev_last_shift_end_offset_min ?? null;
      emp.prev_iso_week_days_worked = c.prev_iso_week_days_worked ?? 0;
      emp.prev_iso_week_units_worked = c.prev_iso_week_units_worked ?? 0;
      updated++;
    }
  }
  populateExternalHistoryFromCarryover(data, startIso);
  renderEmployees();
  renderCarryoverStep1Panel();
  renderExternalContinuityPanel();

  if (showFeedback) showToast(`Virada automática aplicada (${updated} frentistas).`, "success");
}

/* ===================== CALENDÁRIO DE FERIADOS ===================== */

async function salvarFeriadosPosto(savePeriod = false) {
  if (!currentStationId || !canEditCurrent()) return;
  const body = { holidays: holidaysPayloadArray() };
  if (savePeriod) {
    const { startIso, numDays } = getCurrentPeriodBounds();
    body.default_start_date = startIso;
    body.default_num_days = numDays;
  }
  const res = await fetch(`/api/stations/${currentStationId}/holidays`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    showToast(extractApiError(b, "Erro ao salvar feriados do posto."), "error");
  }
}

async function sugerirFeriadosPeriodo(saveAfter = false) {
  const { startIso, endIso } = getCurrentPeriodBounds();
  if (!startIso) return;
  const start = parseISODateLocal(startIso);
  const end = parseISODateLocal(endIso);
  const known = getAllKnownHolidaysMap([start.getFullYear(), end.getFullYear()]);
  let added = 0;
  const dismissed = getDismissedHolidaySet();
  for (const [iso, label] of known) {
    if (iso >= startIso && iso <= endIso && !selectedHolidays.has(iso) && isOfficialNationalHolidayLabel(label)) {
      setHolidayEntry(iso, label, false);
      dismissed.delete(iso);
      added++;
    }
  }
  saveDismissedHolidaySet(dismissed);
  renderCalendar();
  if (currentWizardStep === 5) renderWizardReview();
  if (saveAfter) {
    await salvarFeriadosPosto(true);
    showToast(added > 0 ? `${added} feriado(s) nacional(is) adicionado(s) ao período.` : "Nenhum novo feriado nacional encontrado neste período.", "info");
  }
}

async function limparFeriados() {
  const dismissed = getDismissedHolidaySet();
  for (const h of getNationalHolidaysInPeriod()) dismissed.add(h.iso);
  saveDismissedHolidaySet(dismissed);
  selectedHolidays.clear();
  renderCalendar();
  await salvarFeriadosPosto(false);
  showToast("Feriados do posto limpos.", "info");
}

function mudarMesCalendario(delta) {
  calMonth += delta;
  if (calMonth < 0) {
    calMonth = 11;
    calYear--;
  }
  if (calMonth > 11) {
    calMonth = 0;
    calYear++;
  }
  renderCalendar();
}

function abrirModalNomeFeriado(iso) {
  const existing = getHolidayEntry(iso);
  const known = getKnownHolidaysForYear(+iso.slice(0, 4));
  const initialName = existing ? existing.name : known.get(iso) || "";
  const initialClosed = existing ? !!existing.closed : false;
  const isExisting = !!existing;
  openGenericModal({
    title: `Data especial / Feriado — ${formatBR(iso)}`,
    bodyHtml: `
      <div class="space-y-3.5">
        <div class="space-y-1.5">
          <label for="modHolidayName" class="block text-xs font-semibold text-slate-700">Nome do feriado ou motivo (opcional)</label>
          <input id="modHolidayName" type="text" value="${esc(initialName)}" placeholder="Ex: Natal, Aniversário da Cidade, Manutenção programada"
            class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
        </div>
        <label class="flex items-start gap-2.5 p-3 rounded-xl border border-rose-200 bg-rose-50/70 cursor-pointer select-none">
          <input id="modHolidayClosed" type="checkbox" ${initialClosed ? "checked" : ""} class="mt-0.5 rounded text-rose-600 focus:ring-rose-500" />
          <div>
            <div class="text-xs font-bold text-rose-950">Posto fechado nesta data</div>
            <p class="text-[11px] text-rose-800/90 mt-0.5">Nenhum frentista será escalado neste dia e a cobertura mínima não será exigida pelo motor nem pela auditoria CLT.</p>
          </div>
        </label>
      </div>
    `,
    footerHtml: `
      ${isExisting ? `<button type="button" id="btnRemoveHoliday" class="mr-auto px-3 py-2 rounded-lg text-xs font-semibold bg-rose-50 hover:bg-rose-100 border border-rose-200 text-rose-800 cursor-pointer">Remover data</button>` : ""}
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaveHolidayName" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Salvar</button>
    `,
  });
  const inp = document.getElementById("modHolidayName");
  const closedChk = document.getElementById("modHolidayClosed");
  inp.focus();
  const commit = async () => {
    setHolidayEntry(iso, inp.value.trim(), !!closedChk.checked);
    setHolidayDismissed(iso, false);
    closeGenericModal();
    renderCalendar();
    await salvarFeriadosPosto(false);
  };
  document.getElementById("btnSaveHolidayName").onclick = commit;
  const rmBtn = document.getElementById("btnRemoveHoliday");
  if (rmBtn) {
    rmBtn.onclick = async () => {
      selectedHolidays.delete(iso);
      setHolidayDismissed(iso, true);
      closeGenericModal();
      renderCalendar();
      await salvarFeriadosPosto(false);
    };
  }
  inp.onkeydown = (e) => {
    if (e.key === "Enter") commit();
  };
}

async function removerFeriado(iso) {
  if (!selectedHolidays.has(iso)) return;
  selectedHolidays.delete(iso);
  setHolidayDismissed(iso, true);
  renderCalendar();
  await salvarFeriadosPosto(false);
}

async function toggleHoliday(iso) {
  abrirModalNomeFeriado(iso);
}

function renderCalendar() {
  const meses = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"];
  document.getElementById("calMonthTitle").textContent = `${meses[calMonth]} ${calYear}`;
  const stObj = stations.find((s) => s.id === currentStationId);
  document.getElementById("calStationName").textContent = stObj ? stObj.name : "";
  const closedCnt = countClosedDatesInMap();
  document.getElementById("calHolidayCount").textContent =
    closedCnt > 0
      ? `(${selectedHolidays.size} marcado(s) • ${closedCnt} fechado(s))`
      : `(${selectedHolidays.size} marcado(s))`;

  const { startIso, endIso } = getCurrentPeriodBounds();
  const known = getAllKnownHolidaysMap([calYear - 1, calYear, calYear + 1]);
  const firstDay = new Date(calYear, calMonth, 1);
  const startOffset = (firstDay.getDay() + 6) % 7;
  const daysInMonth = new Date(calYear, calMonth + 1, 0).getDate();

  let html = "";
  for (let i = 0; i < startOffset; i++) html += `<div></div>`;
  for (let d = 1; d <= daysInMonth; d++) {
    const dt = new Date(calYear, calMonth, d);
    const iso = toISODateLocal(dt);
    const entry = getHolidayEntry(iso);
    const isSel = !!entry;
    const isClosed = !!(entry && entry.closed);
    const isKnown = known.has(iso);
    const inPeriod = startIso && iso >= startIso && iso <= endIso;
    const isSun = dt.getDay() === 0;

    let cls = "py-1.5 rounded-lg border text-center cursor-pointer transition relative leading-tight ";
    if (isClosed) cls += "bg-rose-600 text-white border-rose-700 font-bold shadow-xs";
    else if (isSel) cls += "bg-violet-600 text-white border-violet-700 font-bold shadow-xs";
    else if (inPeriod) cls += isSun ? "bg-amber-50 border-teal-200 text-amber-800 hover:bg-violet-100 font-semibold" : "bg-teal-50/70 border-teal-200 text-slate-800 hover:bg-violet-100";
    else cls += "bg-white border-slate-100 text-slate-400 hover:bg-slate-100";

    const customName = entry ? entry.name : "";
    const title = isClosed
      ? `${customName || "Posto fechado"} — POSTO FECHADO (clique para editar)`
      : isSel
        ? `${customName || "Feriado marcado"} — operação normal (clique para editar ou fechar posto)`
        : isKnown
          ? `${known.get(iso)} (clique para marcar feriado ou posto fechado)`
          : "Clique para marcar feriado ou posto fechado";
    const indicator = isClosed
      ? `<span class="block text-[8px] font-extrabold uppercase tracking-tighter text-rose-100 mt-0.5">FECH</span>`
      : isKnown && !isSel
        ? `<span class="block w-1 h-1 rounded-full bg-violet-500 mx-auto mt-0.5"></span>`
        : "";
    html += `<button type="button" onclick="toggleHoliday('${iso}')" title="${esc(title)}" class="${cls}">${d}${indicator}</button>`;
  }
  document.getElementById("calDaysGrid").innerHTML = html;

  const sorted = Array.from(selectedHolidays.keys()).sort((a, b) => a.localeCompare(b));
  const tagsEl = document.getElementById("selectedHolidaysTags");
  tagsEl.innerHTML = !sorted.length
    ? `<span class="text-slate-400">Nenhum feriado ou data de fechamento marcado para este posto.</span>`
    : sorted
        .map((iso) => {
          const entry = getHolidayEntry(iso);
          const nome = entry?.name || "";
          const isClosed = !!entry?.closed;
          const pillCls = isClosed
            ? "bg-rose-100 text-rose-950 border-rose-300"
            : "bg-violet-100 text-violet-900 border-violet-200";
          const closedTag = isClosed
            ? `<span class="px-1.5 py-0.5 rounded bg-rose-600 text-white text-[9px] font-extrabold uppercase">FECHADO</span>`
            : "";
          const label = nome ? ` — ${esc(nome)}` : isClosed ? "" : ` — <em class="text-violet-700/70">(sem nome)</em>`;
          return `<span class="inline-flex items-center gap-1.5 ${pillCls} px-2.5 py-1 rounded-full border">
            <strong>${formatBR(iso)}</strong>${label}${closedTag ? ` ${closedTag}` : ""}
            <button type="button" onclick="abrirModalNomeFeriado('${iso}')" class="text-teal-800 hover:underline font-semibold cursor-pointer ml-1">Editar</button>
            <button type="button" onclick="removerFeriado('${iso}')" class="hover:text-red-700 font-bold cursor-pointer">&times;</button>
          </span>`;
        })
        .join("");

  const suggestBtn = document.getElementById("btnSuggestHolidays");
  if (suggestBtn && startIso) {
    const unadded = getNationalHolidaysInPeriod().filter((h) => h.official && !h.marked).length;
    suggestBtn.textContent = unadded > 0 ? `Remarcar feriados nacionais (+${unadded})` : "Feriados nacionais marcados";
    suggestBtn.disabled = unadded === 0;
  }
}

/* ===================== AUSÊNCIAS NO WIZARD ===================== */

function getAbsencesOverlappingPeriod() {
  const { startIso, endIso } = getCurrentPeriodBounds();
  const out = [];
  employees.forEach((emp, empIdx) => {
    for (const ab of emp.absences || []) {
      const aEnd = ab.end || ab.start;
      if (!startIso || (ab.start <= endIso && aEnd >= startIso)) {
        out.push({ empIdx, emp, ab });
      }
    }
  });
  return out;
}

function renderWizardAbsences() {
  const el = document.getElementById("wizAbsencesList");
  if (!el) return;
  const items = getAbsencesOverlappingPeriod();
  const labels = { ferias: "Férias", atestado: "Atestado", folga: "Folga Solic." };
  const badges = {
    ferias: "bg-amber-100 text-amber-900 border-amber-200",
    atestado: "bg-red-100 text-red-900 border-red-200",
    folga: "bg-sky-100 text-sky-900 border-sky-200",
  };
  el.innerHTML = !items.length
    ? `<div class="p-4 rounded-xl bg-slate-50 border border-dashed border-slate-200 text-center text-slate-500">Nenhuma ausência cadastrada neste período.<br/>Use "+ Programar" se algum frentista tiver férias, atestado ou folga.</div>`
    : items
        .map(
          ({ empIdx, emp, ab }) => `
          <div class="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-slate-50 border border-slate-200">
            <div class="min-w-0">
              <div class="font-bold text-slate-900 truncate">${esc(emp.name)}</div>
              <div class="text-[11px] text-slate-600 mt-0.5">
                <span class="px-1.5 py-0.5 rounded border font-semibold ${badges[ab.type] || badges.folga}">${labels[ab.type] || ab.type}</span>
                <span class="ml-1">${formatBR(ab.start)} a ${formatBR(ab.end || ab.start)}</span>
              </div>
            </div>
            <button type="button" onclick="abrirModalAusencias(${empIdx})" class="text-xs font-semibold text-teal-700 hover:underline shrink-0 cursor-pointer">Gerenciar</button>
          </div>
        `
        )
        .join("");
}

function abrirSeletorAusenciaRapida() {
  if (!employees.length) {
    showToast("Cadastre ao menos 1 frentista na Etapa 2 (Turnos & Equipe) primeiro.", "warning");
    if (currentView === "wizard") goWizardStep(2);
    return;
  }
  openGenericModal({
    title: "Lançar Ausência",
    bodyHtml: `
      <div class="space-y-3">
        <label class="block text-xs font-semibold text-slate-700">Selecione o frentista</label>
        <select id="quickAbsEmp" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600">
          ${employees.map((e, idx) => `<option value="${idx}">${esc(e.name)} (${e.gender} • ${esc(e.fixed_shift || "Variável")})</option>`).join("")}
        </select>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnQuickAbsGo" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Continuar &rarr;</button>
    `,
  });
  document.getElementById("btnQuickAbsGo").onclick = () => {
    const idx = +document.getElementById("quickAbsEmp").value;
    closeGenericModal();
    abrirModalAusencias(idx);
  };
}

/* ===================== REVISÃO & GERAÇÃO ===================== */

const RECOMMENDED_RULES = {
  prevent24hOvertime: true,
  preferLunchBackup: true,
  compensateHolidays: false,
  allow30Break: false,
  allow8hRevezamento: false,
};

function isRulesAtRecommendedDefaults() {
  return Object.entries(RECOMMENDED_RULES).every(([id, val]) => {
    const el = document.getElementById(id);
    return !el || !!el.checked === val;
  });
}

function aplicarRegrasRecomendadas() {
  for (const [id, val] of Object.entries(RECOMMENDED_RULES)) {
    const el = document.getElementById(id);
    if (el) el.checked = val;
  }
  syncRuleCardStyles();
  showToast("Regras voltaram ao padrão recomendado.", "success");
}

function renderReviewHolidaysHtml() {
  const national = getNationalHolidaysInPeriod();
  const markedInPeriod = Array.from(selectedHolidays.keys())
    .filter((iso) => {
      const { startIso, endIso } = getCurrentPeriodBounds();
      return startIso && iso >= startIso && iso <= endIso;
    })
    .sort((a, b) => a.localeCompare(b));
  const missingOfficial = national.filter((h) => h.official && !h.marked);
  const optionalUnmarked = national.filter((h) => !h.official && !h.marked);

  const markedList = markedInPeriod.length
    ? markedInPeriod
        .map((iso) => {
          const e = getHolidayEntry(iso);
          return `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full border ${e?.closed ? "bg-rose-50 border-rose-200 text-rose-900" : "bg-violet-50 border-violet-200 text-violet-900"}"><strong>${formatBR(iso)}</strong>${e?.name ? ` ${esc(e.name)}` : ""}${e?.closed ? " (posto fechado)" : ""}</span>`;
        })
        .join(" ")
    : `<span class="text-slate-500">Nenhum feriado marcado neste período.</span>`;

  const missingHtml = missingOfficial.length
    ? `<div id="reviewHolidayMissingAlert" class="p-3 rounded-xl bg-amber-50 border border-amber-300 text-amber-950 text-xs space-y-2">
        <div class="font-bold">Atenção: ${missingOfficial.map((h) => `${esc(h.name)} (${formatBR(h.iso)})`).join(", ")} ${missingOfficial.length > 1 ? "estão" : "está"} no período e não ${missingOfficial.length > 1 ? "foram marcados" : "foi marcado"} como feriado.</div>
        <p>Sem marcar, quem trabalhar nesse dia não recebe a folga extra nem o pagamento em dobro na escala.</p>
        <button type="button" onclick="sugerirFeriadosPeriodo(true)" class="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-700 text-white text-xs font-semibold cursor-pointer">Marcar feriados nacionais</button>
      </div>`
    : "";
  const optionalHtml = optionalUnmarked.length
    ? `<p class="text-[11px] text-slate-600">${optionalUnmarked.map((h) => `${esc(h.name.replace(/\s*\(sugestão\)/i, ""))} (${formatBR(h.iso)})`).join(", ")} só é feriado em algumas cidades. Se for feriado na sua, marque na <button type="button" onclick="goWizardStep(3)" class="text-teal-700 font-semibold underline cursor-pointer">etapa 3</button>.</p>`
    : "";

  return `
    <div id="reviewHolidaysPanel" class="rounded-xl border border-slate-200 p-4 bg-white space-y-2">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] font-bold uppercase text-slate-500">Feriados neste período</span>
        <button type="button" onclick="goWizardStep(3)" class="text-[11px] font-semibold text-teal-700 hover:underline cursor-pointer">Editar</button>
      </div>
      <div class="flex flex-wrap gap-1.5 text-xs">${markedList}</div>
      ${missingHtml}
      ${optionalHtml}
      ${!national.length ? `<p class="text-[11px] text-slate-500">Nenhum feriado nacional neste período. Tem feriado da sua cidade? Marque na etapa 3.</p>` : ""}
    </div>
  `;
}

function renderWizardReview() {
  const { startIso, numDays, endIso } = getCurrentPeriodBounds();
  const cap = legalWeeklyHoursForISO(startIso);
  const holInPeriod = countHolidaysInCurrentPeriod();
  const absItems = getAbsencesOverlappingPeriod();
  const men = employees.filter((e) => e.gender === "M").length;
  const women = employees.filter((e) => e.gender === "F").length;
  const fixedCnt = employees.filter((e) => !!e.fixed_shift).length;
  const varCnt = employees.length - fixedCnt;
  const cnt12 = employees.filter((e) => (e.work_regime || "5x2") === "12x36").length;
  const cnt5 = employees.length - cnt12;
  const has12 = has12x36InConfig();
  const basisMap = {
    acordo_individual: "Acordo Individual Escrito",
    cct: "CCT (Sindicato)",
    act: "ACT",
  };
  const basisSel = document.getElementById("regime12x36LegalBasis")?.value || "acordo_individual";
  const payHol12 = document.getElementById("payHolidays100In12x36Cct")?.checked;

  syncEmployeeContinuityFromState();
  const histEmpCount = countEmployeesWithCarryoverHistory();
  let continuityReviewHtml = `<div class="text-xs text-slate-500">Começando do zero (sem escala anterior)</div>`;
  if (carryoverMode === "auto" && lastCarryoverData?.found) {
    const draftTag = (lastCarryoverData.source_status || "draft") !== "published" ? " (rascunho)" : "";
    const adjTag = carryoverAutoAdjusted ? " • com ajustes manuais" : "";
    continuityReviewHtml = `<div class="text-xs text-emerald-700 font-semibold">Continua da escala encerrada em ${formatBR(lastCarryoverData.source_end_date)}${draftTag}${adjTag}</div>`;
  } else if (carryoverMode === "external") {
    continuityReviewHtml = `<div class="text-xs text-teal-800 font-semibold">Continua de escala externa informada (${histEmpCount} frentista${histEmpCount === 1 ? "" : "s"} com histórico)</div>`;
  }

  document.getElementById("wizReviewSummary").innerHTML = `
    <div class="rounded-xl border border-slate-200 p-4 bg-slate-50/70 space-y-1.5">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] font-bold uppercase text-slate-500">Período</span>
        <button type="button" onclick="goWizardStep(1)" class="text-[11px] font-semibold text-teal-700 hover:underline cursor-pointer">Editar</button>
      </div>
      <div class="font-display text-base font-bold text-slate-900">${formatBR(startIso)} a ${formatBR(endIso)}</div>
      <div class="text-xs text-slate-600">${numDays} dias • Limite por semana: <strong>${cap}h</strong>${has12 ? ` • inclui <strong>12x36</strong>` : ""}</div>
      ${continuityReviewHtml}
    </div>
    <div class="rounded-xl border border-slate-200 p-4 bg-slate-50/70 space-y-1.5">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] font-bold uppercase text-slate-500">Turnos e Equipe</span>
        <button type="button" onclick="goWizardStep(2)" class="text-[11px] font-semibold text-teal-700 hover:underline cursor-pointer">Editar</button>
      </div>
      <div class="font-display text-base font-bold text-slate-900">${shifts.length} turno(s) • ${employees.length} frentistas</div>
      <div class="text-xs text-slate-600">${men} homem(ns) • ${women} mulher(es) • <strong>${cnt5} em 5x2</strong>${cnt12 > 0 ? ` • <strong class="text-indigo-700">${cnt12} em 12x36</strong>` : ""}</div>
      <div class="text-xs text-slate-600">Turnos: <strong>${fixedCnt} fixo(s)</strong> • <strong>${varCnt} variável(is)</strong></div>
      ${
        shifts.some(shiftHasCustomCapacity)
          ? `<div class="text-xs text-teal-800 font-medium">Metas de reforço por dia (seg–dom) ativas</div>`
          : ""
      }
    </div>
    <div class="rounded-xl border border-slate-200 p-4 bg-slate-50/70 space-y-1.5">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] font-bold uppercase text-slate-500">Feriados e Regras</span>
        <button type="button" onclick="goWizardStep(3)" class="text-[11px] font-semibold text-teal-700 hover:underline cursor-pointer">Editar</button>
      </div>
      <div class="font-display text-base font-bold text-slate-900">${holInPeriod} feriado(s)${countClosedInCurrentPeriod() > 0 ? ` <span class="text-rose-700">(${countClosedInCurrentPeriod()} fechado)</span>` : ""} • ${absItems.length} ausência(s)</div>
      ${
        has12
          ? `<div class="text-xs text-indigo-900">12x36: <strong>${esc(basisMap[basisSel] || basisSel)}</strong> • Feriados: <strong>${payHol12 ? "pagos em dobro" : "já compensados"}</strong></div>`
          : `<div class="text-xs text-slate-600">Pessoa extra no almoço: <strong>${document.getElementById("preferLunchBackup").checked ? "sim, quando der" : "não"}</strong></div>`
      }
      <div class="text-xs text-slate-600">Feriado trabalhado (5x2): <strong>${document.getElementById("compensateHolidays").checked ? "folga extra na semana" : "pago em dobro"}</strong></div>
      <div class="text-xs ${isRulesAtRecommendedDefaults() ? "text-emerald-700" : "text-amber-800"} font-semibold">${isRulesAtRecommendedDefaults() ? "Regras no padrão recomendado" : "Regras alteradas do padrão recomendado"}</div>
    </div>
  `;

  const { errors, warnings } = validateTeamSetup(true);
  const alertsHtml = [
    renderReviewHolidaysHtml(),
    ...errors.map(
      (msg) => `
      <div class="p-3 rounded-xl bg-red-50 border border-red-200 text-red-800 text-xs font-medium flex flex-wrap items-center justify-between gap-2">
        <span>${esc(msg)}</span>
        <button type="button" onclick="goWizardStep(2)" class="px-2.5 py-1 rounded-lg bg-red-600 hover:bg-red-700 text-white text-[11px] font-semibold cursor-pointer shrink-0">Corrigir na Etapa 2</button>
      </div>
    `
    ),
    ...warnings.map(
      (msg) => `<div class="p-3 rounded-xl bg-amber-50 border border-amber-200 text-amber-900 text-xs font-medium">${esc(msg)}</div>`
    ),
  ];

  document.getElementById("wizReadinessAlerts").innerHTML = alertsHtml.join("");
  document.getElementById("btnGenerate").disabled = errors.length > 0;
}

async function gerarEscala() {
  clearWizardError();
  const { errors } = validateTeamSetup(true);
  if (errors.length) {
    renderWizardReview();
    showWizardError(errors.join(" "));
    return;
  }

  const btn = document.getElementById("btnGenerate");
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span><span>Montando a escala... (leva alguns segundos)</span>`;

  try {
    syncEmployeeContinuityFromState();
    const { startIso, numDays } = getCurrentPeriodBounds();
    const isInternalCarry = carryoverMode === "auto" && lastCarryoverData?.found && !carryoverAutoAdjusted;
    const resolvedCarrySource = isInternalCarry
      ? "internal_schedule"
      : carryoverMode === "external" || carryoverAutoAdjusted
        ? "external_manual"
        : "none";
    const res = await fetch(`/api/stations/${currentStationId}/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        start_date: startIso,
        num_days: numDays,
        holidays: holidaysPayloadArray(),
        shifts,
        employees,
        ignore_fixed_shift: false,
        prevent_24h_window_overtime: document.getElementById("prevent24hOvertime").checked,
        allow_30min_break_cct: document.getElementById("allow30Break").checked,
        allow_8h_revezamento_cct: document.getElementById("allow8hRevezamento").checked,
        compensate_holidays_in_scale: document.getElementById("compensateHolidays").checked,
        prefer_lunch_backup: document.getElementById("preferLunchBackup").checked,
        regime_12x36_legal_basis: document.getElementById("regime12x36LegalBasis")?.value || "acordo_individual",
        max_12x36_shift_minutes: Math.min(720, Math.max(600, Number(document.getElementById("max12x36ShiftMinutes")?.value || 720))),
        pay_holidays_100_in_12x36_cct: !!document.getElementById("payHolidays100In12x36Cct")?.checked,
        apply_reduced_hour_on_prorogation: document.getElementById("applyReducedHourOnProrogation")?.checked !== false,
        save_to_history: true,
        carryover_source: resolvedCarrySource,
        carryover_source_schedule_id: isInternalCarry ? lastCarryoverData.source_schedule_id : null,
        carryover_source_status: isInternalCarry ? lastCarryoverData.source_status || "draft" : null,
        carryover_source_end_date: isInternalCarry ? lastCarryoverData.source_end_date || null : null,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (tratarErro402Vencimento(res, data)) return;
      showWizardError(extractApiError(data, "Não foi possível gerar a escala com os parâmetros atuais."));
      return;
    }

    lastResult = data;
    manualEditMode = false;
    manualDraftDays = null;
    manualPreviewResult = null;
    consistencyPanelOpen = false;
    teamDirty = false;
    updateTeamDirtyUI();
    carryoverAutoAdjusted = false;
    showCarryoverEditorInStep2 = false;
    externalHistoryByEmp = {};

    const cfg = await (await fetch(`/api/stations/${currentStationId}/config`, noCache)).json();
    if (Array.isArray(cfg.shifts)) {
      shifts = cfg.shifts.map(normalizeShiftObj);
      persistedShifts = shifts.map((s) => ({ ...s }));
    } else {
      persistedShifts = shifts.map((s) => ({ ...s }));
    }
    if (Array.isArray(cfg.employees)) {
      employees = cfg.employees.map((e) => ({ ...e, absences: e.absences || [] }));
    }
    stationHistory = cfg.history || [];
    latestScheduleRoster = cfg.latest_schedule_roster || null;
    document.getElementById("navHistoryCount").textContent = stationHistory.length;
    activeScheduleId = stationHistory[0]?.id || null;
    renderSchedulePicker();
    renderResult(data);
    renderOverview();
    renderHistoryTable();
    if (isAdminUser()) await carregarAdminDados();

    showToast("Escala gerada como rascunho. Confira e clique em “Publicar para a equipe”.", "success", 6000);
    navigateTo("schedule");
  } catch {
    showWizardError("Erro de comunicação com o servidor ao gerar a escala.");
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<span>Gerar &amp; Salvar Escala Agora</span>`;
  }
}

/* ===================== VIEW: ESCALA & MURAL ===================== */

function renderScheduleEmptyCta() {
  const el = document.getElementById("scheduleEmptyCta");
  if (!el) return;
  el.innerHTML = canEditCurrent()
    ? `<button onclick="abrirWizardNovaEscala('fresh')" class="bg-amber-600 hover:bg-amber-700 text-white text-sm font-semibold px-5 py-2.5 rounded-xl cursor-pointer">+ Criar Primeira Escala</button>`
    : "";
}

function renderSchedulePicker() {
  const sel = document.getElementById("schedulePicker");
  if (!stationHistory.length) {
    sel.innerHTML = `<option value="">Nenhuma escala salva</option>`;
    sel.disabled = true;
    return;
  }
  sel.disabled = false;
  sel.innerHTML = stationHistory
    .map((h) => {
      const endISO = addDaysISO(h.start_date, h.num_days - 1);
      const stTag = h.status === "published" ? " [Publicada]" : "";
      return `<option value="${h.id}" ${h.id === activeScheduleId ? "selected" : ""}>${formatBR(h.start_date)} a ${formatBR(endISO)} (${h.num_days}d)${stTag} • ${esc(h.created_by)}</option>`;
    })
    .join("");
}

let selectedAuditCompetence = "";

function isCurrentSchedulePublished() {
  return (lastResult?.schedule_status || "draft") === "published";
}

async function abrirEscalaSalva(id, switchToView = false) {
  if (!id) return;
  const res = await fetch(`/api/schedules/${id}`, noCache);
  if (!res.ok) {
    showToast("Não foi possível carregar a escala selecionada.", "error");
    return;
  }
  activeScheduleId = id;
  selectedAuditCompetence = "";
  manualEditMode = false;
  manualDraftDays = null;
  manualPreviewResult = null;
  closeCellEditPopover();
  lastResult = await res.json();
  consistencyPanelOpen = (lastResult?.consistency?.error_count || 0) > 0;
  renderSchedulePicker();
  renderResult(lastResult);
  if (switchToView) navigateTo("schedule");
}

async function abrirEscalaComRevisao(id) {
  await abrirEscalaSalva(id, true);
  consistencyPanelOpen = true;
  renderConsistencyDetails(getActiveDisplayResult());
}

function getActiveDisplayResult() {
  return manualEditMode && manualPreviewResult ? manualPreviewResult : lastResult;
}

function getShiftOptionsForManualEdit(data, empRegime = null, empObj = null) {
  const names = [];
  const snapMeta = new Map();
  for (const s of data?.shifts_snapshot || []) {
    if (s.name) snapMeta.set(s.name, { regime: s.regime || "5x2", role_tag: s.role_tag || "" });
  }
  for (const s of shifts) {
    if (s.name) snapMeta.set(s.name, { regime: s.regime || "5x2", role_tag: s.role_tag || "" });
  }
  for (const s of shifts) {
    if (!s.name || names.includes(s.name)) continue;
    if (empRegime && (s.regime || "5x2") !== empRegime) continue;
    if (empObj && s.role_tag && !isEmpEligibleForShiftClient(empObj, s)) continue;
    names.push(s.name);
  }
  for (const k of Object.keys(data?.days?.[0]?.shift_counts || {})) {
    if (!k || names.includes(k)) continue;
    const meta = snapMeta.get(k) || { regime: "5x2", role_tag: "" };
    if (empRegime && meta.regime !== empRegime) continue;
    if (empObj && meta.role_tag && !isEmpEligibleForShiftClient(empObj, meta)) continue;
    names.push(k);
  }
  return [...names, "FOLGA", "FÉRIAS", "ATESTADO", "FOLGA SOLIC."];
}

function countManualDiffs() {
  if (!manualEditMode || !manualDraftDays || !lastResult?.days) return 0;
  let diffs = 0;
  for (let i = 0; i < manualDraftDays.length; i++) {
    const orig = lastResult.days[i]?.assignments || {};
    const draft = manualDraftDays[i]?.assignments || {};
    const keys = new Set([...Object.keys(orig), ...Object.keys(draft)]);
    for (const k of keys) {
      if ((orig[k] || "FOLGA") !== (draft[k] || "FOLGA")) diffs++;
    }
  }
  return diffs;
}

function syncManualEditUI() {
  const bar = document.getElementById("manualEditBar");
  const btn = document.getElementById("btnToggleManualEdit");
  const medBtn = document.getElementById("btnQuickMedicalLeave");
  const pubBtn = document.getElementById("btnPublishSchedule");
  const reopenBtn = document.getElementById("btnReopenSchedule");
  const statusBadge = document.getElementById("scheduleStatusBadge");
  const frozenBanner = document.getElementById("frozenScheduleBanner");
  const badge = document.getElementById("manualEditChangesBadge");
  const hint = document.getElementById("matrixEditHint");

  const isPublished = isCurrentSchedulePublished();
  const hasSched = !!lastResult && !!activeScheduleId;
  const editable = canEditCurrent() && hasSched;
  const errC = (getActiveDisplayResult()?.consistency?.error_count) || 0;

  if (bar) bar.classList.toggle("hidden", !manualEditMode);
  if (hint) hint.classList.toggle("hidden", !editable);

  if (statusBadge) {
    if (!hasSched) {
      statusBadge.classList.add("hidden");
    } else {
      statusBadge.classList.remove("hidden");
      if (isPublished) {
        statusBadge.className = "inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold bg-emerald-100 text-emerald-900 border border-emerald-300";
        statusBadge.innerHTML = `<span class="w-2 h-2 rounded-full bg-emerald-600"></span> Publicada (versão ${lastResult.version || 1}) &bull; equipe já vê`;
      } else {
        statusBadge.className = "inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold bg-amber-100 text-amber-900 border border-amber-300";
        statusBadge.innerHTML = `<span class="w-2 h-2 rounded-full bg-amber-500"></span> Rascunho${(lastResult.version || 1) > 1 ? ` (versão ${lastResult.version})` : ""} &bull; equipe ainda não vê`;
      }
    }
  }

  if (frozenBanner) {
    if (hasSched && isPublished) {
      const hashShort = (lastResult.legal_hash || "").slice(0, 16);
      const valid = lastResult.integrity_valid !== false;
      frozenBanner.classList.remove("hidden");
      frozenBanner.innerHTML = `
        <div class="rounded-2xl border ${valid ? "border-emerald-300 bg-emerald-50/80 text-emerald-950" : "border-red-300 bg-red-50 text-red-950"} p-3.5 sm:p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div class="space-y-0.5 text-xs">
            <div class="font-bold text-sm">
              ${valid ? "Escala publicada — a equipe já pode ver no celular" : "Atenção: a escala publicada não confere com o cadastro atual"}
            </div>
            <div class="text-[11px] opacity-85">
              Versão <strong>v${lastResult.version || 1}</strong> publicada por <strong>${esc(lastResult.published_by || "sistema")}</strong>${lastResult.published_at ? ` em ${esc(formatDateTimeBR(lastResult.published_at))}` : ""}${lastResult.effective_from && (lastResult.version || 1) > 1 ? ` • retificada a partir de ${esc(formatBR(lastResult.effective_from))}${lastResult.retification_reason ? ` (${esc(lastResult.retification_reason)})` : ""}` : ""}.
              ${canEditCurrent() ? "Para mudar daqui para frente use <strong>Retificar</strong>: dias que já passaram ficam travados e a equipe é avisada de cada mudança." : ""}
            </div>
            ${hashShort ? legalDetailsHtml("Assinatura digital", `<p>${valid ? "Assinatura SHA-256 íntegra" : "Assinatura SHA-256 diverge do cadastro/escala atual"}: <code class="font-mono">${esc(hashShort)}&hellip;</code></p>`) : ""}
          </div>
          <div class="flex flex-wrap gap-2 shrink-0">
            <button type="button" onclick="abrirHistoricoVersoes()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-white hover:bg-slate-50 border border-slate-300 text-slate-800 cursor-pointer">Versões &amp; ciência</button>
            ${canEditCurrent() ? `<button type="button" onclick="abrirModalReparo()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Resolver / Retificar</button>` : ""}
          </div>
        </div>
      `;
    } else {
      frozenBanner.classList.add("hidden");
      frozenBanner.innerHTML = "";
    }
  }

  if (pubBtn) {
    if (!canEditCurrent() || !hasSched || isPublished) {
      pubBtn.classList.add("hidden");
    } else {
      pubBtn.classList.remove("hidden");
      pubBtn.disabled = manualEditMode || errC > 0;
      pubBtn.title = errC > 0 ? "Corrija os problemas apontados no mural antes de publicar" : "Libera a escala para a equipe ver no celular";
    }
  }
  if (reopenBtn) {
    reopenBtn.classList.toggle("hidden", !(canEditCurrent() && hasSched && isPublished));
  }

  if (medBtn) {
    if (!canEditCurrent()) {
      medBtn.classList.add("hidden");
    } else {
      medBtn.classList.remove("hidden");
      medBtn.disabled = !editable;
    }
  }
  if (btn) {
    if (!canEditCurrent()) {
      btn.classList.add("hidden");
    } else {
      btn.classList.remove("hidden");
      btn.disabled = !editable;
      btn.textContent = manualEditMode ? "Cancelar Edição" : isPublished ? "Retificar Escala" : "Editar Escala";
      btn.className = manualEditMode
        ? "bg-amber-100 hover:bg-amber-200 border border-amber-400 text-amber-950 text-xs sm:text-sm font-semibold px-3.5 py-2 rounded-xl transition cursor-pointer"
        : "bg-white hover:bg-slate-50 border border-slate-300 disabled:opacity-40 text-slate-800 text-xs sm:text-sm font-semibold px-3.5 py-2 rounded-xl transition cursor-pointer";
    }
  }
  if (badge) {
    const n = countManualDiffs();
    badge.textContent = `${n} alteração${n === 1 ? "" : "ões"}`;
  }
}

async function publicarEscalaAtual() {
  if (!activeScheduleId || !lastResult) return;
  if (manualEditMode) {
    showToast("Salve ou descarte a edição manual antes de publicar.", "warning");
    return;
  }
  const readiness = lastResult.integration_readiness;
  const missingNote =
    readiness && readiness.missing_external_id_count > 0
      ? `<p>${readiness.missing_external_id_count} frentista(s) ainda estão sem CPF/Matrícula. Não impede publicar; preencha depois se for integrar com Folha/eSocial.</p>`
      : "";
  openConfirmModal({
    title: "Publicar a escala para a equipe?",
    message:
      "Depois de publicada, a equipe passa a ver a escala no celular e ela fica fechada para edição direta. Mudanças futuras são feitas por “Retificar”, e a equipe é avisada de cada mudança.",
    confirmLabel: "Publicar para a equipe",
    detailsHtml: legalDetailsHtml(
      "Detalhes técnicos e legais",
      `<p>A versão publicada recebe uma assinatura digital (hash SHA-256) gravada no Laudo Técnico-Trabalhista, que comprova que a escala não foi alterada depois.</p>
       <p>Em postos com plano ativo e envio automático configurado, os webhooks/integrações são notificados.</p>${missingNote}`
    ),
    onConfirm: async () => {
      const hadPublishedBefore = (stationHistory || []).some((h) => h.status === "published");
      const res = await fetch(`/api/schedules/${activeScheduleId}/publish`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (tratarErro402Vencimento(res, data)) return;
        showToast(extractApiError(data, "Não foi possível publicar a escala."), "error", 6000);
        return;
      }
      lastResult = data;
      const cfgRes = await fetch(`/api/stations/${currentStationId}/config`, noCache);
      if (cfgRes.ok) {
        const cfg = await cfgRes.json();
        stationHistory = cfg.history || stationHistory;
      }
      renderSchedulePicker();
      renderHistoryTable();
      renderResult(lastResult);
      const disp = data.integration_dispatch;
      if (disp?.eligible && disp?.webhook_configured) {
        const okWh = disp.webhook_result?.sent;
        showToast(
          okWh
            ? "Escala publicada para a equipe e enviada à integração configurada."
            : `Escala publicada para a equipe, mas a integração (webhook) retornou: ${disp.webhook_result?.error || "falha"}.`,
          okWh ? "success" : "warning",
          6500
        );
      } else {
        showToast("Escala publicada! Agora envie o link para cada frentista ver no celular.", "success", 6000);
      }
      renderOverview();
      await carregarResumoAcessosEquipe();
      const willOpenCrewModal = (crewAccessSummary?.employees || []).some((e) => !e.has_link);
      if (willOpenCrewModal) {
        if (!hadPublishedBefore && _canAutoPromptBetaFeedback()) {
          pendingFirstPublishFeedbackPrompt = true;
        }
        abrirModalAppEquipe();
      } else if (!hadPublishedBefore && _canAutoPromptBetaFeedback()) {
        maybePromptFeedbackAfterFirstPublish();
      }
    },
  });
}

async function reabrirEscalaAtual() {
  if (!activeScheduleId || !lastResult) return;
  openConfirmModal({
    title: "Reabrir a escala para edição?",
    message: "A escala volta a ser rascunho para você editar ou lançar atestados. Ao terminar, publique de novo para a equipe ver a versão nova.",
    confirmLabel: "Reabrir para edição",
    detailsHtml: legalDetailsHtml("Detalhes técnicos", "<p>A assinatura digital (SHA-256) da versão publicada é limpa e uma nova é gerada na próxima publicação.</p>"),
    onConfirm: async () => {
      const res = await fetch(`/api/schedules/${activeScheduleId}/reopen`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (tratarErro402Vencimento(res, data)) return;
        showToast(extractApiError(data, "Não foi possível reabrir a escala."), "error");
        return;
      }
      lastResult = data;
      const cfgRes = await fetch(`/api/stations/${currentStationId}/config`, noCache);
      if (cfgRes.ok) {
        const cfg = await cfgRes.json();
        stationHistory = cfg.history || stationHistory;
      }
      renderSchedulePicker();
      renderHistoryTable();
      renderResult(lastResult);
      showToast("Escala reaberta para edição. Lembre de publicar de novo no final.", "info");
      renderOverview();
    },
  });
}

function closeCellEditPopover() {
  const pop = document.getElementById("cellEditPopover");
  if (pop) {
    pop.classList.add("hidden");
    pop.innerHTML = "";
  }
}

function ensureManualEditStarted() {
  if (manualEditMode && manualDraftDays && manualPreviewResult) return;
  manualEditMode = true;
  manualDraftDays = (lastResult.days || []).map((d) => ({
    date: d.date,
    assignments: { ...(d.assignments || {}) },
  }));
  manualPreviewResult = JSON.parse(JSON.stringify(lastResult));
}

function openCellEditPopover(ev, dayIdx, empId) {
  ev.stopPropagation();
  if (!canEditCurrent() || !lastResult || !activeScheduleId) return;
  const data = getActiveDisplayResult();
  const day = data?.days?.[dayIdx];
  if (day && isDayLockedForRetification(day.date)) {
    showToast("Este dia já aconteceu e não pode ser redistribuído. Para atestado retroativo, lance em Férias & Atestados.", "warning", 6000);
    return;
  }
  const emp = data?.employee_summary?.find((e) => e.id === empId);
  if (!day || !emp) return;

  const currentVal =
    manualEditMode && manualDraftDays?.[dayIdx]
      ? manualDraftDays[dayIdx].assignments[empId] || "FOLGA"
      : day.assignments[empId] || "FOLGA";
  const shiftCols = Object.keys(data.days[0]?.shift_counts || {});
  const empRegime = emp.work_regime || "5x2";
  const empDetail = employees.find((e) => e.id === empId) || emp;
  const allOptions = getShiftOptionsForManualEdit(data, empRegime, empDetail);
  const options = allOptions.includes(currentVal) ? allOptions : [currentVal, ...allOptions];

  const pop = document.getElementById("cellEditPopover");
  if (!pop) return;

  pop.innerHTML = `
    <div class="px-2 py-1.5 border-b border-slate-100 mb-1">
      <div class="text-xs font-bold text-slate-900 truncate">${esc(emp.name)}</div>
      <div class="text-[11px] text-slate-500">${esc(day.date_br)} (${esc(day.weekday)})</div>
    </div>
    <div class="space-y-1 max-h-64 overflow-y-auto thin-scroll">
      ${options
        .map((opt) => {
          const isCur = opt === currentVal;
          const badgeCls = getShiftBadgeClass(opt, shiftCols);
          return `
            <button type="button" data-opt="${esc(opt)}"
              class="cell-pop-opt w-full flex items-center justify-between gap-2 px-2 py-1.5 rounded-lg text-left text-xs transition cursor-pointer ${isCur ? "bg-slate-100 font-bold" : "hover:bg-slate-50 font-medium"}">
              <span class="inline-block px-2 py-0.5 rounded-md font-semibold text-[11px] ${badgeCls}">${esc(opt)}</span>
              ${isCur ? `<span class="text-[10px] font-bold text-teal-700">Atual</span>` : ""}
            </button>
          `;
        })
        .join("")}
    </div>
  `;

  pop.querySelectorAll(".cell-pop-opt").forEach((btn) => {
    btn.onclick = () => applyDirectCellEdit(dayIdx, empId, btn.dataset.opt);
  });

  pop.classList.remove("hidden");
  const rect = ev.currentTarget.getBoundingClientRect();
  const popW = pop.offsetWidth || 208;
  const popH = pop.offsetHeight || 240;
  let left = rect.left;
  if (left + popW > window.innerWidth - 12) left = Math.max(12, window.innerWidth - popW - 12);
  let top = rect.bottom + 6;
  if (top + popH > window.innerHeight - 12) top = Math.max(12, rect.top - popH - 6);
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

function applyDirectCellEdit(dayIdx, empId, newVal) {
  closeCellEditPopover();
  if (!canEditCurrent() || !lastResult || !activeScheduleId) return;
  const currentVal =
    manualEditMode && manualDraftDays?.[dayIdx]
      ? manualDraftDays[dayIdx].assignments[empId] || "FOLGA"
      : lastResult.days?.[dayIdx]?.assignments?.[empId] || "FOLGA";
  if (newVal === currentVal) return;

  ensureManualEditStarted();
  onManualCellChange(dayIdx, empId, newVal);
  renderScheduleMatrix();
}

function alternarEdicaoManual() {
  closeCellEditPopover();
  if (!canEditCurrent() || !lastResult || !activeScheduleId) return;
  if (manualEditMode) {
    cancelarEdicaoManual();
    return;
  }
  ensureManualEditStarted();
  if (currentScheduleSubtab !== "matrix") switchScheduleSubtab("matrix");
  syncManualEditUI();
  renderResult(manualPreviewResult, true);
  showToast(
    isCurrentSchedulePublished()
      ? "Modo retificação: altere de hoje em diante (dias passados travados). Use 'Resolver automaticamente' para o sistema ajustar o resto."
      : "Clique em qualquer turno ou folga na tabela para alterar. Salve ao concluir.",
    "info",
    6000
  );
}

function cancelarEdicaoManual() {
  closeCellEditPopover();
  if (manualValidateTimer) {
    clearTimeout(manualValidateTimer);
    manualValidateTimer = null;
  }
  manualEditMode = false;
  manualDraftDays = null;
  manualPreviewResult = null;
  syncManualEditUI();
  if (lastResult) renderResult(lastResult, false);
}

function onManualCellChange(dayIdx, empId, newVal) {
  if (!manualEditMode || !manualDraftDays || !manualDraftDays[dayIdx]) return;
  const prevVal = manualDraftDays[dayIdx].assignments[empId];
  manualDraftDays[dayIdx].assignments[empId] = newVal;
  if (manualPreviewResult?.days?.[dayIdx]) {
    manualPreviewResult.days[dayIdx].assignments[empId] = newVal;
    const sc = manualPreviewResult.days[dayIdx].shift_counts;
    if (sc) {
      if (prevVal && Object.prototype.hasOwnProperty.call(sc, prevVal)) sc[prevVal] = Math.max(0, (sc[prevVal] || 0) - 1);
      if (newVal && Object.prototype.hasOwnProperty.call(sc, newVal)) sc[newVal] = (sc[newVal] || 0) + 1;
    }
  }
  syncManualEditUI();
  if (manualValidateTimer) clearTimeout(manualValidateTimer);
  manualValidateTimer = setTimeout(() => {
    revisarConsistenciaManual(false);
  }, 150);
}

async function limparTurnosFrentistaRemovido(empId) {
  if (!canEditCurrent() || !lastResult) return;
  if (!manualEditMode) {
    alternarEdicaoManual();
  }
  let cleared = 0;
  for (let i = 0; i < manualDraftDays.length; i++) {
    const val = manualDraftDays[i].assignments[empId];
    if (val && val !== "FOLGA") {
      manualDraftDays[i].assignments[empId] = "FOLGA";
      cleared++;
    }
  }
  syncManualEditUI();
  await revisarConsistenciaManual(false);
  showToast(`${cleared} dia(s) limpo(s) para FOLGA. Redistribua os turnos descobertos e salve.`, "info");
}

async function revisarConsistenciaManual(showFeedback = true) {
  if (!manualEditMode || !activeScheduleId || !manualDraftDays) return null;
  const res = await fetch(`/api/schedules/${activeScheduleId}/validate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days: manualDraftDays }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(data, "Erro ao validar edição manual."), "error");
    return null;
  }
  manualPreviewResult = data;
  if ((data.consistency?.error_count || 0) > 0 || (data.consistency?.warning_count || 0) > 0) {
    consistencyPanelOpen = true;
  }
  renderResult(manualPreviewResult, true);
  if (showFeedback) {
    const errC = data.consistency?.error_count || 0;
    const warnC = data.consistency?.warning_count || 0;
    if (errC === 0 && warnC === 0) {
      showToast("Escala revisada: 100% consistente com cobertura e regras CLT 5x2!", "success");
    } else {
      showToast(`Revisão concluída: ${errC} erro(s) e ${warnC} alerta(s) encontrado(s).`, errC > 0 ? "error" : "warning");
    }
  }
  return data;
}

async function salvarEdicaoManual() {
  if (!manualEditMode || !activeScheduleId || !manualDraftDays) return;
  const audited = await revisarConsistenciaManual(false);
  if (!audited) return;
  if (isCurrentSchedulePublished()) {
    abrirModalRetificacaoManual();
    return;
  }

  const errC = audited.consistency?.error_count || 0;
  const warnC = audited.consistency?.warning_count || 0;

  const persist = async () => {
    const btn = document.getElementById("btnSaveManualEdit");
    btn.disabled = true;
    try {
      const res = await fetch(`/api/schedules/${activeScheduleId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ days: manualDraftDays }),
      });
      const saved = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (tratarErro402Vencimento(res, saved)) return;
        showToast(extractApiError(saved, "Erro ao salvar alterações manuais."), "error");
        return;
      }
      lastResult = saved;
      manualEditMode = false;
      manualDraftDays = null;
      manualPreviewResult = null;
      consistencyPanelOpen = (saved.consistency?.error_count || 0) > 0;
      renderResult(lastResult, false);

      const cfgRes = await fetch(`/api/stations/${currentStationId}/config`, noCache);
      if (cfgRes.ok) {
        const cfg = await cfgRes.json();
        latestScheduleRoster = cfg.latest_schedule_roster || null;
        renderOverview();
      }
      showToast("Alterações manuais salvas na escala!", "success");
    } finally {
      btn.disabled = false;
    }
  };

  if (errC > 0) {
    openConfirmModal({
      title: "Salvar escala com inconsistências?",
      message: `A revisão detectou ${errC} erro(s) crítico(s) de cobertura ou CLT 5x2${warnC > 0 ? ` e ${warnC} alerta(s)` : ""}. Deseja salvar esta intervenção manual mesmo assim? Os alertas permanecerão visíveis no mural para acompanhamento.`,
      confirmLabel: "Salvar mesmo assim",
      danger: true,
      onConfirm: persist,
    });
  } else {
    await persist();
  }
}

function toggleConsistencyPanel() {
  consistencyPanelOpen = !consistencyPanelOpen;
  renderConsistencyDetails(getActiveDisplayResult());
}

function renderConsistencyBanner(data) {
  const el = document.getElementById("scheduleConsistencyBanner");
  if (!el || !data) return;
  const cons = data.consistency || { status: "ok", error_count: 0, warning_count: 0, issues: [], missing_employees: [] };
  const errC = cons.error_count || 0;
  const warnC = cons.warning_count || 0;

  const manualMeta = data.manual_edited
    ? `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-white/80 border border-slate-300 text-slate-700">Editada manualmente por ${esc(data.manual_edited_by || "gerência")}${data.manual_edited_at ? ` em ${formatDateTimeBR(data.manual_edited_at)}` : ""}</span>`
    : "";

  let boxCls = "bg-emerald-50 border-emerald-200 text-emerald-950";
  let dotCls = "bg-emerald-500";
  let headline = "Escala consistente — cobertura e regras CLT 5x2 verificadas sem pendências.";
  if (errC > 0) {
    boxCls = "bg-red-50 border-red-200 text-red-950";
    dotCls = "bg-red-600";
    headline = `${errC} inconsistência(s) crítica(s) detectada(s)${warnC > 0 ? ` e ${warnC} alerta(s)` : ""} nesta escala.`;
  } else if (warnC > 0) {
    boxCls = "bg-amber-50 border-amber-200 text-amber-950";
    dotCls = "bg-amber-500";
    headline = `${warnC} alerta(s) de atenção encontrado(s) na revisão de consistência.`;
  }

  const detailsBtn =
    errC > 0 || warnC > 0
      ? `<button type="button" onclick="toggleConsistencyPanel()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-white hover:bg-slate-50 border border-slate-300 text-slate-800 cursor-pointer">${consistencyPanelOpen ? "Ocultar Detalhes" : `Ver Inconsistências (${errC + warnC})`}</button>`
      : "";

  const showBannerRepairBtn = !manualEditMode && !isCurrentSchedulePublished();
  const quickEditBtn =
    canEditCurrent() && errC > 0 && activeScheduleId
      ? `${!manualEditMode ? `<button type="button" onclick="alternarEdicaoManual()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-white hover:bg-red-50 border border-red-300 text-red-800 cursor-pointer">Corrigir Manualmente</button>` : ""}
         ${showBannerRepairBtn ? `<button type="button" onclick="abrirModalReparo()" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-red-600 hover:bg-red-700 text-white cursor-pointer">Resolver Automaticamente</button>` : ""}`
      : "";

  el.innerHTML = `
    <div class="rounded-2xl border p-3.5 sm:p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 ${boxCls}">
      <div class="flex items-start gap-2.5">
        <span class="w-2.5 h-2.5 rounded-full mt-1 shrink-0 ${dotCls}"></span>
        <div class="space-y-1">
          <div class="text-xs sm:text-sm font-bold">${esc(headline)}</div>
          <div class="flex flex-wrap items-center gap-2">${manualMeta}</div>
        </div>
      </div>
      <div class="flex flex-wrap items-center gap-2 shrink-0">
        ${detailsBtn}
        ${quickEditBtn}
      </div>
    </div>
  `;
}

function renderConsistencyDetails(data) {
  const panel = document.getElementById("consistencyDetailsPanel");
  if (!panel) return;
  const cons = data?.consistency;
  const issues = cons?.issues || [];
  if (!consistencyPanelOpen || !issues.length) {
    panel.classList.add("hidden");
    panel.innerHTML = "";
    return;
  }

  const missingHtml = (cons.missing_employees || []).length
    ? `
      <div class="rounded-xl bg-red-50 border border-red-200 p-3 space-y-2">
        <div class="text-xs font-bold text-red-900">Frentista(s) excluído(s) ainda alocado(s) nesta escala:</div>
        <div class="flex flex-wrap gap-2">
          ${cons.missing_employees
            .map(
              (m) => `
              <div class="inline-flex items-center gap-2 bg-white border border-red-200 rounded-lg px-2.5 py-1.5 text-xs">
                <span class="font-bold text-red-900">${esc(m.name)}</span>
                <span class="text-red-700">(${m.days_worked} dia(s))</span>
                ${canEditCurrent() ? `<button type="button" data-click-action="clear-removed-employee" data-emp-id="${esc(m.id)}" class="text-[11px] font-semibold bg-red-600 hover:bg-red-700 text-white px-2 py-0.5 rounded cursor-pointer">Limpar para FOLGA</button>` : ""}
              </div>
            `
            )
            .join("")}
        </div>
      </div>
    `
    : "";

  const maxShown = 60;
  const listHtml = issues
    .slice(0, maxShown)
    .map((iss) => {
      const isErr = iss.severity === "error";
      return `
        <div class="flex items-start gap-2.5 p-2.5 rounded-xl border text-xs ${isErr ? "bg-red-50/70 border-red-200 text-red-950" : "bg-amber-50/70 border-amber-200 text-amber-950"}">
          <span class="px-1.5 py-0.5 rounded font-bold text-[10px] uppercase shrink-0 ${isErr ? "bg-red-600 text-white" : "bg-amber-500 text-white"}">${isErr ? "ERRO" : "ALERTA"}</span>
          <div class="min-w-0 flex-1">
            <span class="font-medium">${esc(iss.message)}</span>
          </div>
        </div>
      `;
    })
    .join("");

  const moreNote = issues.length > maxShown ? `<p class="text-[11px] text-slate-500">Exibindo os primeiros ${maxShown} de ${issues.length} apontamentos.</p>` : "";

  panel.classList.remove("hidden");
  panel.innerHTML = `
    <div class="flex items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
      <div>
        <h3 class="font-display text-sm font-bold text-slate-900">Revisão de Consistência Operacional &amp; CLT 5x2</h3>
        <p class="text-[11px] text-slate-500">Verificação automática de equipe ativa, cobertura mínima, 5x2, 6 dias seguidos, domingos 2x1/1x1, 11h interjornada, Súmula 110 e teto EC 141.</p>
      </div>
      <button type="button" onclick="toggleConsistencyPanel()" class="text-xs font-semibold text-slate-500 hover:text-slate-800 cursor-pointer">Fechar &times;</button>
    </div>
    ${missingHtml}
    <div class="space-y-1.5 max-h-72 overflow-y-auto thin-scroll">
      ${listHtml}
    </div>
    ${moreNote}
  `;
}

function switchScheduleSubtab(tab) {
  currentScheduleSubtab = tab;
  const isMatrix = tab === "matrix";
  document.getElementById("panel-matrix").classList.toggle("hidden", !isMatrix);
  document.getElementById("panel-audit").classList.toggle("hidden", isMatrix);
  document.getElementById("matrixFilterWrap").classList.toggle("hidden", !isMatrix);

  const bM = document.getElementById("subtab-matrix");
  const bA = document.getElementById("subtab-audit");
  bM.className = isMatrix
    ? "px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-white text-slate-900 shadow-xs cursor-pointer"
    : "px-3.5 py-1.5 rounded-lg text-xs font-semibold text-slate-600 hover:text-slate-900 cursor-pointer";
  bA.className = !isMatrix
    ? "px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-white text-slate-900 shadow-xs cursor-pointer"
    : "px-3.5 py-1.5 rounded-lg text-xs font-semibold text-slate-600 hover:text-slate-900 cursor-pointer";
}

function renderResult(data, preserveManual = false) {
  if (!preserveManual) {
    manualEditMode = false;
    manualDraftDays = null;
    manualPreviewResult = null;
  }
  document.getElementById("scheduleEmptyState").classList.add("hidden");
  document.getElementById("resultSection").classList.remove("hidden");
  document.getElementById("btnExport").disabled = false;
  document.getElementById("btnPrint").disabled = false;
  syncManualEditUI();
  renderConsistencyBanner(data);
  renderConsistencyDetails(data);

  const stObj = stations.find((s) => s.id === currentStationId);
  const firstDay = data.days[0]?.date_br || "";
  const lastDay = data.days[data.days.length - 1]?.date_br || "";
  document.getElementById("muralTitle").textContent = `ESCALA DE TRABALHO — ${stObj ? stObj.name : "Posto"}${stObj?.code ? ` (${stObj.code})` : ""}`;
  document.getElementById("muralSubtitle").textContent = `Período: ${firstDay} a ${lastDay} (${data.num_days} dias) • Teto semanal EC 141: ${data.legal_weekly_cap}h`;

  const errC = data.consistency?.error_count || 0;
  const cs = data.coverage_summary;
  const hasDesiredTargets = !!(cs && cs.has_desired_targets);
  const kpiRowEl = document.getElementById("kpiRow");
  kpiRowEl.className = hasDesiredTargets
    ? "grid grid-cols-2 lg:grid-cols-5 gap-3.5 no-print"
    : "grid grid-cols-2 lg:grid-cols-4 gap-3.5 no-print";

  const desiredKpiHtml = hasDesiredTargets
    ? `
      <div class="bg-white rounded-2xl border ${cs.desired_met_periods === cs.desired_target_periods ? "border-emerald-200" : "border-teal-200"} p-4 shadow-xs">
        <div class="text-xs font-semibold text-slate-500 uppercase">Reforço Desejado</div>
        <div class="font-display text-xl font-extrabold mt-1 ${cs.desired_met_periods === cs.desired_target_periods ? "text-emerald-700" : cs.desired_slots_filled > 0 ? "text-teal-700" : "text-amber-600"}">
          ${cs.desired_met_periods}/${cs.desired_target_periods} <span class="text-xs font-semibold">períodos</span>
        </div>
        <div class="text-[11px] text-slate-500 mt-0.5">${cs.desired_fill_rate_pct}% vagas extras (${cs.desired_slots_filled}/${cs.desired_slots_requested})${cs.desired_at_min_periods > 0 ? ` • ${cs.desired_at_min_periods} no mín.` : ""}</div>
      </div>
    `
    : "";

  kpiRowEl.innerHTML = `
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Período</div>
      <div class="font-display text-xl font-extrabold text-slate-900 mt-1">${data.num_days} dias</div>
      <div class="text-[11px] text-slate-500 mt-0.5">${firstDay} a ${lastDay}</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase" title="Limite semanal da EC nº 141/2026">Limite de horas</div>
      <div class="font-display text-xl font-extrabold mt-1 ${errC > 0 ? "text-red-600" : "text-teal-700"}">${errC > 0 ? `${errC} erro(s)` : `${data.legal_weekly_cap}h/sem`}</div>
      <div class="text-[11px] text-slate-500 mt-0.5">${errC > 0 ? "Precisa de revisão" : "Todos dentro do limite por semana"}</div>
    </div>
    ${desiredKpiHtml}
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase" title="Informativo: não impede publicar">Almoço com menos de 3</div>
      <div class="font-display text-xl font-extrabold mt-1 text-slate-800">${data.lunch_alert_days} dias</div>
      <div class="text-[11px] text-slate-500 mt-0.5">Só informativo: não impede publicar</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Trocas de Turno</div>
      <div class="font-display text-xl font-extrabold text-slate-900 mt-1">${data.shift_switches_total}</div>
      <div class="text-[11px] text-slate-500 mt-0.5">Alternâncias no período</div>
    </div>
  `;

  const desiredLegendEl = document.getElementById("matrixDesiredLegend");
  if (desiredLegendEl) {
    desiredLegendEl.classList.toggle("hidden", !hasDesiredTargets);
    desiredLegendEl.classList.toggle("inline-flex", hasDesiredTargets);
  }

  // Popular filtro de frentistas
  const filterSel = document.getElementById("employeeFilter");
  const prevFilter = filterSel.value;
  filterSel.innerHTML =
    `<option value="">Todos os frentistas (${data.employee_summary.length})</option>` +
    data.employee_summary
      .map((e) => `<option value="${esc(e.id)}">${esc(e.name)} (${e.gender})${e.active === false ? " — EXCLUÍDO" : ""}</option>`)
      .join("");
  if (prevFilter && data.employee_summary.some((e) => e.id === prevFilter)) filterSel.value = prevFilter;

  renderScheduleMatrix();
  renderAuditTable(data);
}

function getShiftBadgeClass(val, shiftNames) {
  if (val === "FECHADO") return "bg-rose-100 text-rose-900 border border-rose-300 font-extrabold";
  if (val === "FOLGA") return "bg-emerald-100 text-emerald-900 border border-emerald-200";
  if (val === "FÉRIAS" || val === "ATESTADO" || val === "FOLGA SOLIC.") return "bg-amber-100 text-amber-900 border border-amber-300";
  const idx = shiftNames.indexOf(val);
  const palette = [
    "bg-teal-100 text-teal-950 border border-teal-200",
    "bg-sky-100 text-sky-950 border border-sky-200",
    "bg-indigo-100 text-indigo-950 border border-indigo-200",
    "bg-slate-200 text-slate-900 border border-slate-300",
  ];
  return palette[idx >= 0 ? idx % palette.length : 0];
}

function renderScheduleMatrix() {
  const data = getActiveDisplayResult();
  if (!data) return;
  const selectedEmpId = document.getElementById("employeeFilter").value;
  const empCols = selectedEmpId ? data.employee_summary.filter((e) => e.id === selectedEmpId) : data.employee_summary;
  const shiftCols = Object.keys(data.days[0]?.shift_counts || {});

  // Index issues by cell (date|empId) and by shift count cell (date|shift)
  const cellIssueMap = new Map();
  const shiftIssueMap = new Map();
  for (const iss of data.consistency?.issues || []) {
    if (iss.date && iss.employee_id) {
      const k = `${iss.date}|${iss.employee_id}`;
      cellIssueMap.set(k, [...(cellIssueMap.get(k) || []), iss]);
    }
    if (iss.date && iss.shift && iss.code === "MIN_STAFF") {
      shiftIssueMap.set(`${iss.date}|${iss.shift}`, iss);
    }
  }

  let html = `<thead><tr class="bg-slate-100 text-left border-b border-slate-200 text-slate-700">
    <th class="p-2.5 whitespace-nowrap sticky-col bg-slate-100 font-bold">Data</th>
    <th class="p-2.5 whitespace-nowrap font-bold">Dia</th>
    ${empCols
      .map(
        (e) =>
          `<th class="p-2.5 whitespace-nowrap font-bold ${e.active === false ? "text-red-700 bg-red-50" : ""}">${esc(e.name)}${(e.work_regime || "5x2") === "12x36" ? ` <span class="text-[9px] font-bold px-1.5 py-0.5 rounded bg-indigo-100 text-indigo-800">12x36</span>` : ""}${e.active === false ? ` <span class="text-[10px] font-bold px-1.5 py-0.5 rounded bg-red-200 text-red-900">Excluído</span>` : ""}</th>`
      )
      .join("")}
    ${shiftCols.map((s) => `<th class="p-2.5 whitespace-nowrap text-center no-print font-bold">Qtd ${esc(s)}</th>`).join("")}
  </tr></thead><tbody>`;

  for (let dIdx = 0; dIdx < data.days.length; dIdx++) {
    const day = data.days[dIdx];
    const isClosedDay = !!day.is_closed;
    const bg = isClosedDay
      ? "bg-rose-50/80"
      : day.is_holiday
        ? "bg-violet-50/80"
        : day.is_sunday
          ? "bg-amber-50/70"
          : "bg-white hover:bg-slate-50/80";
    const stickyBg = isClosedDay
      ? "bg-rose-50"
      : day.is_holiday
        ? "bg-violet-50"
        : day.is_sunday
          ? "bg-amber-50"
          : "bg-white";
    const closedBadge = isClosedDay
      ? `<span title="Posto fechado nesta data — sem operação" class="ml-1.5 px-1.5 py-0.5 bg-rose-600 text-white rounded text-[10px] font-extrabold uppercase tracking-wide">FECHADO</span>`
      : "";
    const holBadge =
      day.is_holiday || (isClosedDay && day.holiday_name)
        ? `<span title="${esc(day.holiday_name || "Feriado")}" class="ml-1.5 px-1.5 py-0.5 ${isClosedDay ? "bg-rose-200/80 text-rose-950" : "bg-violet-200 text-violet-950"} rounded text-[10px] font-bold">${esc(day.holiday_name || "FER")}</span>`
        : "";
    html += `<tr class="border-b border-slate-100 ${bg}">
      <td class="p-2 font-semibold whitespace-nowrap sticky-col ${stickyBg} text-slate-900">${day.date_br}${closedBadge}${holBadge}</td>
      <td class="p-2 font-medium ${isClosedDay ? "text-rose-800 font-bold" : day.is_sunday ? "text-amber-800 font-bold" : "text-slate-600"}">${day.weekday}</td>`;

    for (const emp of empCols) {
      const val = manualEditMode && manualDraftDays?.[dIdx] ? manualDraftDays[dIdx].assignments[emp.id] || (isClosedDay ? "FECHADO" : "FOLGA") : day.assignments[emp.id];
      const badge = getShiftBadgeClass(val, shiftCols);
      const cellIssues = cellIssueMap.get(`${day.date}|${emp.id}`) || [];
      const hasErr = cellIssues.some((i) => i.severity === "error");
      const hasWarn = !hasErr && cellIssues.length > 0;
      const isRemovedWork = emp.active === false && val !== "FOLGA" && val !== "FECHADO" && val !== "FÉRIAS" && val !== "ATESTADO" && val !== "FOLGA SOLIC.";
      const origVal = lastResult?.days?.[dIdx]?.assignments?.[emp.id];
      const isEdited = manualEditMode && origVal !== undefined && origVal !== val;
      const issueTitle = cellIssues.map((i) => i.message).join(" | ") || (isRemovedWork ? `${emp.name} foi excluído do cadastro do posto.` : "");

      const dayLocked = isDayLockedForRetification(day.date);
      const canDirectEdit = canEditCurrent() && !!activeScheduleId && !dayLocked && !isClosedDay;
      const ring = hasErr || isRemovedWork
        ? "ring-2 ring-red-500"
        : isEdited
          ? "ring-2 ring-amber-400"
          : hasWarn
            ? "ring-2 ring-amber-300"
            : "";
      const cellTitle = issueTitle || (isClosedDay ? "Posto fechado nesta data — sem operação" : canDirectEdit ? "Clique para alterar o turno ou folga" : dayLocked && canEditCurrent() ? "Dia já realizado — travado" : "");

      if (canDirectEdit) {
        html += `<td class="p-1.5"><button type="button" data-click-action="cell-edit" data-day-idx="${Number(dIdx)}" data-emp-id="${esc(emp.id)}" title="${esc(cellTitle)}" class="inline-block px-2 py-0.5 rounded-md font-semibold text-[11px] whitespace-nowrap cursor-pointer hover:ring-2 hover:ring-teal-500/70 transition ${badge} ${ring}">${esc(val)}</button></td>`;
      } else {
        html += `<td class="p-1.5"><span title="${esc(cellTitle)}" class="inline-block px-2 py-0.5 rounded-md font-semibold text-[11px] whitespace-nowrap ${badge} ${ring}">${esc(val)}</span></td>`;
      }
    }

    for (const s of shiftCols) {
      const cnt = day.shift_counts[s];
      const cov = day.shift_coverage?.[s];
      const dispCnt = cov ? cov.allocated : cnt;
      const minIss = shiftIssueMap.get(`${day.date}|${s}`);
      const hasGoal = !!(cov && cov.desired > cov.min);
      if (isClosedDay && !minIss) {
        html += `<td title="Posto fechado nesta data — cobertura mínima dispensada" class="p-1.5 text-center no-print"><span class="inline-block px-1.5 py-0.5 rounded text-[10px] font-bold bg-rose-100 text-rose-800 border border-rose-200 whitespace-nowrap">FECHADO</span></td>`;
      } else if (minIss && canEditCurrent() && activeScheduleId && !isDayLockedForRetification(day.date)) {
        const labelCnt = cov ? `${dispCnt}/${cov.min}` : `${dispCnt}`;
        html += `<td class="p-1 text-center no-print"><button type="button" data-click-action="coverage-assistant" data-day-idx="${Number(dIdx)}" data-shift="${esc(s)}" title="${esc(minIss.message)} — clique: quem pode cobrir?" class="px-2 py-0.5 rounded-md cursor-pointer hover:ring-2 hover:ring-red-500 bg-red-100 text-red-800 font-extrabold whitespace-nowrap">${labelCnt} <span class="text-[10px] underline">cobrir</span></button></td>`;
      } else if (minIss) {
        html += `<td title="${esc(minIss.message)}" class="p-2 text-center no-print bg-red-100 text-red-800 font-extrabold">${dispCnt}</td>`;
      } else if (cov && cov.status === "inactive" && dispCnt === 0) {
        html += `<td title="Turno sem operação neste dia da semana (mínimo 0)" class="p-1.5 text-center no-print"><span class="inline-block px-1.5 py-0.5 rounded text-[10px] font-semibold bg-slate-100 text-slate-400 border border-slate-200 whitespace-nowrap">&mdash;</span></td>`;
      } else if (cov && cov.status === "inactive" && dispCnt > 0) {
        html += `<td title="Turno configurado sem operação neste dia (mínimo 0), mas há ${dispCnt} alocado(s)" class="p-1.5 text-center no-print"><span class="inline-block px-1.5 py-0.5 rounded text-[10px] font-semibold bg-amber-100 text-amber-800 border border-amber-200 whitespace-nowrap">${dispCnt}/0</span></td>`;
      } else if (hasGoal) {
        if (cov.status === "desired_met") {
          const tip = `Reforço desejado atingido: ${dispCnt} alocado(s) (mín. ${cov.min} • des. ${cov.desired})`;
          html += `<td class="p-1.5 text-center no-print"><span title="${esc(tip)}" class="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md text-[11px] font-bold bg-emerald-100 text-emerald-900 border border-emerald-300 whitespace-nowrap">${dispCnt}/${cov.desired} &#10003;</span></td>`;
        } else if (cov.status === "partial") {
          const tip = `Reforço parcial: ${dispCnt} alocado(s) (mín. ${cov.min} • des. ${cov.desired})`;
          html += `<td class="p-1.5 text-center no-print"><span title="${esc(tip)}" class="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md text-[11px] font-semibold bg-sky-100 text-sky-900 border border-sky-200 whitespace-nowrap">${dispCnt}/${cov.desired}</span></td>`;
        } else {
          const tip = `No mínimo obrigatório (${cov.min}) • meta desejada (${cov.desired}) não atingida por disponibilidade da equipe`;
          html += `<td class="p-1.5 text-center no-print"><span title="${esc(tip)}" class="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md text-[11px] font-semibold bg-amber-100 text-amber-900 border border-amber-200 whitespace-nowrap">${dispCnt}/${cov.desired} mín</span></td>`;
        }
      } else {
        const cls = dispCnt < 3 ? "text-amber-700 font-bold" : "text-slate-600";
        const tip = cov ? `Alocado: ${dispCnt} (mín. ${cov.min})` : "";
        html += `<td title="${esc(tip)}" class="p-2 text-center no-print ${cls}">${dispCnt}</td>`;
      }
    }
    html += `</tr>`;
  }
  document.getElementById("scheduleTable").innerHTML = html + `</tbody>`;
}

function formatCompetenceLabel(comp) {
  if (!comp || !comp.includes("-")) return comp || "";
  const [y, m] = comp.split("-");
  const months = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"];
  const mName = months[Math.max(0, Math.min(11, parseInt(m, 10) - 1))] || m;
  return `${mName}/${y} (${comp})`;
}

function onAuditCompetenceChange() {
  selectedAuditCompetence = document.getElementById("auditCompetenceSelect")?.value || "";
  const data = getActiveDisplayResult();
  if (data) renderAuditTable(data);
}

async function baixarExportacaoCsv(kind) {
  if (!activeScheduleId) {
    showToast("Salve a escala antes de exportar.", "warning");
    return;
  }
  const qs = selectedAuditCompetence ? `?competence=${encodeURIComponent(selectedAuditCompetence)}` : "";
  const endpoint = kind === "rep" ? "export-rep.csv" : "export-payroll.csv";
  const url = `/api/schedules/${activeScheduleId}/${endpoint}${qs}`;
  const res = await fetch(url, noCache);
  if (!res.ok) {
    const errData = await res.json().catch(() => ({}));
    if (tratarErro402Vencimento(res, errData)) return;
    showToast(extractApiError(errData, "Erro ao exportar arquivo CSV."), "error");
    return;
  }
  const csvText = await res.text();
  const blob = new Blob([csvText], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  const suffix = selectedAuditCompetence ? `_${selectedAuditCompetence}` : "";
  a.download =
    kind === "rep"
      ? `escala_${activeScheduleId}${suffix}_ponto_rep_p671.csv`
      : `escala_${activeScheduleId}${suffix}_contabilidade_folha.csv`;
  a.click();
  showToast(
    kind === "rep"
      ? "Exportando CSV de Ponto (REP-P Portaria 671)..."
      : "Exportando CSV Pacote Contabilidade / Folha...",
    "success"
  );
}

function renderIntegrationReadinessBanner(data) {
  const el = document.getElementById("integrationReadinessBanner");
  if (!el) return;
  const r = data?.integration_readiness;
  if (!r || !r.total_active_employees) {
    el.innerHTML = "";
    return;
  }
  if (r.ready) {
    el.innerHTML = `
      <div class="rounded-xl border border-emerald-200 bg-emerald-50/70 px-3.5 py-2.5 text-xs text-emerald-950 flex flex-wrap items-center justify-between gap-2">
        <span><strong>Pronto para integração (Folha / eSocial / REP-P):</strong> ${r.with_cpf}/${r.total_active_employees} com CPF válido • ${r.with_registration_code}/${r.total_active_employees} com matrícula.</span>
        <span class="text-[11px] text-emerald-800">LGPD: CPFs aparecem mascarados na tela/mural e completos apenas nos arquivos exportados.</span>
      </div>
    `;
  } else {
    const names = (r.missing_external_id || []).slice(0, 4).map((m) => esc(m.name)).join(", ");
    const extra = r.missing_external_id_count > 4 ? ` e +${r.missing_external_id_count - 4}` : "";
    el.innerHTML = `
      <div class="rounded-xl border border-amber-200 bg-amber-50/70 px-3.5 py-2.5 text-xs text-amber-950 flex flex-wrap items-center justify-between gap-2">
        <div>
          <strong>Integração Folha/eSocial (opcional):</strong> ${r.missing_external_id_count} frentista(s) sem CPF ou matrícula (${names}${extra}).
          <span class="text-amber-800">A escala funciona normalmente, mas preencher o CPF garante vínculo único na contabilidade.</span>
        </div>
        ${canEditCurrent() ? `<button type="button" onclick="navigateTo('team')" class="bg-white hover:bg-amber-100 border border-amber-300 text-amber-950 font-semibold px-2.5 py-1 rounded-lg text-[11px] cursor-pointer shrink-0">Preencher CPFs &rarr;</button>` : ""}
      </div>
    `;
  }
}

function renderAuditTable(data) {
  const compSel = document.getElementById("auditCompetenceSelect");
  const compInfo = document.getElementById("auditCompetenceInfo");
  const comps = data.payroll_by_competence || [];

  if (compSel) {
    const prev = selectedAuditCompetence;
    compSel.innerHTML =
      `<option value="">Período completo (${data.num_days} dias)</option>` +
      comps
        .map(
          (c) =>
            `<option value="${esc(c.competence)}" ${prev === c.competence ? "selected" : ""}>${esc(formatCompetenceLabel(c.competence))} — ${esc(c.start_date_br)} a ${esc(c.end_date_br)} (${c.days_in_period}d)</option>`
        )
        .join("");
    if (prev && !comps.some((c) => c.competence === prev)) {
      selectedAuditCompetence = "";
      compSel.value = "";
    }
  }

  let rows = data.employee_summary || [];
  let activeCompObj = null;
  if (selectedAuditCompetence) {
    activeCompObj = comps.find((c) => c.competence === selectedAuditCompetence) || null;
    if (activeCompObj) rows = activeCompObj.employees || [];
  }
  if (compInfo) {
    compInfo.textContent = activeCompObj
      ? `Filtrado para competência ${activeCompObj.competence} (${activeCompObj.start_date_br} a ${activeCompObj.end_date_br})`
      : `Exibindo toda a escala (${data.days?.[0]?.date_br || ""} a ${data.days?.[data.days.length - 1]?.date_br || ""})`;
  }

  renderIntegrationReadinessBanner(data);

  let sumHtml = `<thead><tr class="bg-slate-100 text-left border-b border-slate-200 text-slate-700">
    <th class="p-2.5 font-bold">Frentista / ID (LGPD)</th><th class="p-2.5 font-bold">Gên.</th><th class="p-2.5 font-bold">Regime / Modo</th>
    <th class="p-2.5 font-bold">Trab.</th><th class="p-2.5 font-bold">Folgas</th><th class="p-2.5 font-bold" title="Férias / Atestado / Folga Solicitada">Ausências</th><th class="p-2.5 font-bold">Dom.</th>
    <th class="p-2.5 font-bold">Máx Seg.</th><th class="p-2.5 font-bold">Máx h/sem</th><th class="p-2.5 font-bold">Noturnas</th>
    <th class="p-2.5 font-bold">Trocas</th><th class="p-2.5 font-bold">Feriados</th>
  </tr></thead><tbody>`;
  for (const s of rows) {
    const idParts = [];
    if (s.cpf_masked) idParts.push(`CPF ${s.cpf_masked}`);
    if (s.registration_code) idParts.push(`Mat. ${s.registration_code}`);
    const idSub = idParts.length
      ? `<div class="text-[10px] text-slate-500 font-normal">${esc(idParts.join(" • "))}</div>`
      : `<div class="text-[10px] text-slate-400 font-normal">ID interno ${esc(s.id)}</div>`;
    const absParts = [];
    if ((s.vacation_days || 0) > 0) absParts.push(`${s.vacation_days} Fér.`);
    if ((s.medical_leave_days || 0) > 0) absParts.push(`${s.medical_leave_days} At.`);
    if ((s.requested_off_days || 0) > 0) absParts.push(`${s.requested_off_days} Solic.`);
    const absText = absParts.length ? absParts.join(" • ") : String(s.absence_days ?? 0);
    const is12 = (s.work_regime || "5x2") === "12x36";
    const regBadge = is12
      ? `<span class="inline-block px-1.5 py-0.5 rounded text-[10px] font-bold bg-indigo-100 text-indigo-800 mr-1">12x36</span>`
      : `<span class="inline-block px-1.5 py-0.5 rounded text-[10px] font-semibold bg-slate-200 text-slate-700 mr-1">5x2</span>`;
    const nightExtras = [];
    if ((s.night_prorogation_hours || 0) > 0) nightExtras.push(`+${s.night_prorogation_hours}h pós-05h`);
    if ((s.night_ficta_extra_hours || 0) > 0) nightExtras.push(`+${s.night_ficta_extra_hours}h ficta`);
    if ((s.indemnified_break_hours || 0) > 0) nightExtras.push(`${s.indemnified_break_hours}h ind.50%`);
    const nightSub = nightExtras.length
      ? `<div class="text-[10px] text-indigo-700 font-normal">${esc(nightExtras.join(" • "))}</div>`
      : "";
    const holComp = s.holidays_worked_compensated || 0;
    const hol100 = s.holidays_worked_100 ?? s.holidays_worked ?? 0;
    const holText =
      holComp > 0 && hol100 === 0
        ? `<span title="Compensado Art. 59-A § único CLT">${holComp} <span class="text-[10px] font-normal text-slate-500">(comp.)</span></span>`
        : `${s.holidays_worked}`;

    sumHtml += `<tr class="border-b border-slate-100 hover:bg-slate-50">
      <td class="p-2.5 font-semibold text-slate-900">${esc(s.name)}${idSub}</td>
      <td class="p-2.5">${s.gender}</td>
      <td class="p-2.5 text-slate-600">${regBadge}${esc(s.fixed_shift)}</td>
      <td class="p-2.5 font-medium">${s.days_worked}</td>
      <td class="p-2.5 text-emerald-700 font-medium">${s.days_off}</td>
      <td class="p-2.5 text-slate-700">${esc(absText)}</td>
      <td class="p-2.5 font-medium">${s.sundays_worked}</td>
      <td class="p-2.5">${s.max_consecutive_days ?? "-"}</td>
      <td class="p-2.5 font-semibold text-teal-800">${s.max_weekly_hours ?? "-"}h</td>
      <td class="p-2.5">${s.night_hours}h${nightSub}</td>
      <td class="p-2.5">${s.shift_switches}</td>
      <td class="p-2.5 font-bold ${s.holidays_worked > 0 ? "text-violet-700" : "text-slate-500"}">${holText}</td>
    </tr>`;
  }
  document.getElementById("summaryTable").innerHTML = sumHtml + `</tbody>`;
  renderCoverageSummarySection(data);
  renderLegalReport(data);
}

function renderCoverageSummarySection(data) {
  const wrap = document.getElementById("coverageSummarySection");
  if (!wrap) return;
  const cs = data?.coverage_summary;
  if (!cs || !cs.has_desired_targets) {
    wrap.innerHTML = "";
    return;
  }

  const byShiftRows = (cs.by_shift || [])
    .map((sh) => {
      const pct = sh.desired_slots_requested > 0
        ? Math.round((sh.desired_slots_filled / sh.desired_slots_requested) * 100)
        : 100;
      const badge = !sh.has_desired_targets
        ? `<span class="text-[11px] text-slate-400">Somente mínimo</span>`
        : sh.desired_met_days === sh.desired_target_days
          ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-900">100% reforçado</span>`
          : `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 text-amber-900">${pct}% vagas extras</span>`;
      return `
        <tr class="border-b border-slate-100">
          <td class="p-2 font-semibold text-slate-900">${esc(sh.shift)} <span class="text-[10px] font-semibold text-slate-500">(${esc(sh.regime)})</span></td>
          <td class="p-2 text-center">${sh.desired_target_days}</td>
          <td class="p-2 text-center font-bold text-emerald-700">${sh.desired_met_days}</td>
          <td class="p-2 text-center font-semibold text-sky-700">${sh.desired_partial_days}</td>
          <td class="p-2 text-center font-semibold text-amber-700">${sh.desired_at_min_days}</td>
          <td class="p-2 text-center font-medium text-slate-700">${sh.desired_slots_filled}/${sh.desired_slots_requested}</td>
          <td class="p-2 text-center text-slate-600">${sh.avg_allocated}</td>
          <td class="p-2 text-right">${badge}</td>
        </tr>
      `;
    })
    .join("");

  const unmet = cs.unmet_desired_periods || [];
  const unmetHtml = unmet.length
    ? `
      <details class="mt-2.5 rounded-xl border border-amber-200/80 bg-amber-50/40 px-3 py-2 text-xs">
        <summary class="cursor-pointer font-semibold text-amber-950 select-none">
          Ver ${unmet.length} período(s) que ficaram no mínimo ou com reforço parcial
        </summary>
        <div class="mt-2 max-h-48 overflow-y-auto thin-scroll grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-1.5">
          ${unmet
            .slice(0, 60)
            .map(
              (u) => `
              <div class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-white border border-amber-200/70 text-[11px]">
                <span class="font-semibold text-slate-800">${esc(u.date_br)} (${esc(u.weekday)}) • ${esc(u.shift)}</span>
                <span class="shrink-0 font-bold ${u.status === "partial" ? "text-sky-700" : "text-amber-800"}">${u.allocated}/${u.desired} <span class="font-normal text-slate-500">(mín. ${u.min})</span></span>
              </div>
            `
            )
            .join("")}
        </div>
        ${unmet.length > 60 ? `<p class="text-[11px] text-slate-500 mt-1.5">Exibindo os primeiros 60 de ${unmet.length} períodos.</p>` : ""}
      </details>
    `
    : `<div class="mt-2 text-xs font-semibold text-emerald-800">Todos os ${cs.desired_target_periods} período(s) com meta de reforço atingiram o número desejado!</div>`;

  wrap.innerHTML = `
    <div class="rounded-2xl border border-teal-200/80 bg-teal-50/30 p-4 space-y-2.5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 class="font-display text-sm font-bold text-slate-900">Cobertura Mínima &times; Reforço Desejado</h3>
          <p class="text-[11px] text-slate-600">
            Mínimo obrigatório garantido em ${cs.min_met_periods}/${cs.total_periods} períodos •
            Reforço desejado atingido em <strong>${cs.desired_met_periods}/${cs.desired_target_periods}</strong> períodos
            (${cs.desired_slots_filled}/${cs.desired_slots_requested} vagas extras — <strong>${cs.desired_fill_rate_pct}%</strong>).
          </p>
        </div>
      </div>
      <div class="overflow-x-auto bg-white rounded-xl border border-slate-200">
        <table class="w-full text-xs border-collapse">
          <thead>
            <tr class="bg-slate-50 text-slate-600 border-b border-slate-200">
              <th class="p-2 text-left font-bold">Turno</th>
              <th class="p-2 text-center font-bold">Dias c/ Reforço</th>
              <th class="p-2 text-center font-bold text-emerald-800">Atingido</th>
              <th class="p-2 text-center font-bold text-sky-800">Parcial</th>
              <th class="p-2 text-center font-bold text-amber-800">No Mínimo</th>
              <th class="p-2 text-center font-bold">Vagas Extras</th>
              <th class="p-2 text-center font-bold">Média Aloc.</th>
              <th class="p-2 text-right font-bold">Status</th>
            </tr>
          </thead>
          <tbody>${byShiftRows}</tbody>
        </table>
      </div>
      ${unmetHtml}
    </div>
  `;
}

function renderLegalReport(data) {
  const wrap = document.getElementById("legalReportSection");
  if (!wrap) return;
  const lr = data?.legal_report;
  if (!lr || !Array.isArray(lr.rules)) {
    wrap.innerHTML = "";
    return;
  }

  const stObj = stations.find((s) => s.id === currentStationId);
  const stName = stObj ? `${stObj.name}${stObj.code ? ` (${stObj.code})` : ""}` : "Posto";

  const overallMeta =
    lr.overall_status === "inconsistente"
      ? {
          cls: "bg-red-100 text-red-900 border-red-300",
          label: `Inconsistências detectadas (${lr.rules_failed} violação/ões)`,
        }
      : lr.overall_status === "ressalvas"
        ? {
            cls: "bg-amber-100 text-amber-950 border-amber-300",
            label: `Conforme com ${lr.rules_warning} ressalva(s) operacional(is)`,
          }
        : {
            cls: "bg-emerald-100 text-emerald-900 border-emerald-300",
            label: `100% Conforme (${lr.rules_passed}/${lr.rules_total} regras CLT cobertas)`,
          };

  const ruleCardsHtml = lr.rules
    .map((r) => {
      const badge =
        r.status === "error"
          ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-red-600 text-white shrink-0">Violação</span>`
          : r.status === "warning"
            ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-amber-500 text-white shrink-0">Atenção</span>`
            : r.status === "na"
              ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-slate-400 text-white shrink-0">N/A</span>`
              : `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-emerald-600 text-white shrink-0">Conforme</span>`;
      const cardCls =
        r.status === "error"
          ? "border-red-300 bg-red-50/50"
          : r.status === "warning"
            ? "border-amber-200 bg-amber-50/40"
            : r.status === "na"
              ? "border-slate-200 bg-slate-50/40 opacity-80"
              : "border-slate-200 bg-slate-50/60";
      const detailsHtml = (r.details || []).length
        ? `<ul class="mt-2 pt-2 border-t border-slate-200/80 space-y-1 text-[11px] ${r.status === "error" ? "text-red-900" : "text-amber-950"}">
            ${r.details.map((d) => `<li>&bull; ${esc(d)}</li>`).join("")}
          </ul>`
        : "";
      return `
        <div class="rounded-xl border p-3.5 ${cardCls}">
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <div class="text-xs font-bold text-slate-900 leading-snug">${esc(r.title)}</div>
              <div class="text-[11px] font-medium text-teal-800 mt-0.5">${esc(r.legal_basis)}</div>
            </div>
            ${badge}
          </div>
          <p class="text-[11px] text-slate-700 mt-2 leading-relaxed">${esc(r.summary)}</p>
          ${detailsHtml}
        </div>
      `;
    })
    .join("");

  const nowStr = new Date().toLocaleString("pt-BR");
  wrap.innerHTML = `
    <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div>
        <div class="flex flex-wrap items-center gap-2">
          <h3 class="font-display text-base font-bold text-slate-900">Laudo Técnico-Trabalhista da Escala</h3>
          <span class="px-2.5 py-0.5 rounded-full border text-[11px] font-bold ${overallMeta.cls}">${overallMeta.label}</span>
        </div>
        <p class="text-xs text-slate-500 mt-0.5">
          <strong>${esc(stName)}</strong> • Período ${esc(lr.period_start_br)} a ${esc(lr.period_end_br)} (${lr.num_days} dias) • Teto EC 141: <strong>${lr.weekly_cap_hours}h/sem</strong> • ${lr.active_employees_count} frentista(s) ativo(s)
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-2 no-print shrink-0">
        <button type="button" onclick="imprimirLaudoLegal()" class="bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold px-3.5 py-2 rounded-xl transition cursor-pointer">
          Imprimir Laudo &amp; Auditoria
        </button>
      </div>
    </div>

    <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
      ${ruleCardsHtml}
    </div>

    <div class="rounded-xl bg-slate-100/80 border border-slate-200 p-3.5 text-[11px] text-slate-600 space-y-1.5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="font-semibold text-slate-800">Nota Técnica, Assinatura Criptográfica e Rastreabilidade</div>
        ${
          data.schedule_status === "published"
            ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${data.integrity_valid !== false ? "bg-emerald-100 text-emerald-900 border border-emerald-300" : "bg-red-100 text-red-900 border border-red-300"}">${data.integrity_valid !== false ? "PUBLICADA • ASSINATURA SHA-256 ÍNTEGRA" : "ATENÇÃO • ASSINATURA DIVERGENTE"}</span>`
            : `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-200 text-slate-700">RASCUNHO (NÃO CONGELADA)</span>`
        }
      </div>
      <p>${esc(lr.disclaimer || "")}</p>
      <div class="font-mono text-[10px] text-slate-700 bg-white/80 border border-slate-200 rounded-lg px-2.5 py-1.5 break-all">
        <strong>SHA-256:</strong> ${esc(data.legal_hash || data.computed_legal_hash || "-")}
        ${lr.ruleset_version ? ` &bull; <strong>Norma:</strong> ${esc(lr.ruleset_version)}` : ""}
        ${data.published_at ? ` &bull; <strong>Publicada por:</strong> ${esc(data.published_by || "-")} em ${esc(formatDateTimeBR(data.published_at))}` : ""}
      </div>
      <div class="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[10px] text-slate-500">
        <span>Escala #${activeScheduleId || "prévia"} • Emitido em ${esc(nowStr)} por ${esc(currentUser?.username || "sistema")}</span>
        <span>Feriados no período: ${lr.holidays_count} (${lr.holiday_shifts_worked} plantão/ões${lr.holiday_shifts_compensated_12x36 ? ` • ${lr.holiday_shifts_compensated_12x36} comp. 12x36` : ""})${lr.closed_days_count ? ` • Posto fechado: ${lr.closed_days_count} dia(s)` : ""} • Horas noturnas: ${lr.total_night_hours}h${lr.total_night_prorogation_hours ? ` (+${lr.total_night_prorogation_hours}h pós-05h)` : ""}${lr.total_indemnified_break_hours ? ` • Inden. intrajornada: ${lr.total_indemnified_break_hours}h` : ""} • Ausências: ${lr.total_absence_days} dia(s)</span>
      </div>
    </div>
  `;
}

function imprimirLaudoLegal() {
  if (!lastResult) return;
  if (currentScheduleSubtab !== "audit") switchScheduleSubtab("audit");
  document.body.classList.add("print-audit-mode");
  window.print();
  document.body.classList.remove("print-audit-mode");
}

async function exportarLaudoJSON() {
  if (!activeScheduleId) {
    showToast("Salve a escala antes de exportar o JSON de integração.", "warning");
    return;
  }
  const qs = selectedAuditCompetence ? `?competence=${encodeURIComponent(selectedAuditCompetence)}` : "";
  const res = await fetch(`/api/schedules/${activeScheduleId}/export.json${qs}`, noCache);
  if (!res.ok) {
    const errData = await res.json().catch(() => ({}));
    if (tratarErro402Vencimento(res, errData)) return;
    showToast(extractApiError(errData, "Erro ao gerar JSON de integração."), "error");
    return;
  }
  const payload = await res.json();
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  const suffix = selectedAuditCompetence ? `_${selectedAuditCompetence}` : "";
  a.download = `escala_${activeScheduleId}${suffix}_rh_folha.json`;
  a.click();
  showToast("JSON estruturado (Auditoria + Laudo CLT + Escala) exportado!", "success");
}

async function exportarJSONIntegracao() {
  return exportarLaudoJSON();
}

function imprimirMural() {
  if (!lastResult) return;
  if (manualEditMode) {
    showToast("Salve ou descarte a edição manual antes de imprimir o mural.", "warning");
    return;
  }
  if (currentScheduleSubtab !== "matrix") switchScheduleSubtab("matrix");
  const prevFilter = document.getElementById("employeeFilter").value;
  if (prevFilter) {
    document.getElementById("employeeFilter").value = "";
    renderScheduleMatrix();
  }
  window.print();
  if (prevFilter) {
    document.getElementById("employeeFilter").value = prevFilter;
    renderScheduleMatrix();
  }
}

function exportarCSV() {
  const data = getActiveDisplayResult();
  if (!data) return;
  const sep = ";";
  const empCols = data.employee_summary;
  const shiftCols = Object.keys(data.days[0]?.shift_counts || {});
  const header = ["Data", "Dia", "Feriado", ...empCols.map((e) => `${e.name} (${e.gender})`), ...shiftCols.map((s) => `Qtd ${s}`)];
  const rows = [header.join(sep)];
  for (const d of data.days) {
    const ferTxt = d.is_closed
      ? d.holiday_name
        ? `${d.holiday_name} (FECHADO)`
        : "FECHADO"
      : d.is_holiday
        ? d.holiday_name || "SIM"
        : "";
    rows.push([d.date_br, d.weekday, ferTxt, ...empCols.map((e) => d.assignments[e.id]), ...shiftCols.map((s) => d.shift_counts[s])].join(sep));
  }
  const blob = new Blob(["\uFEFF" + rows.join("\n")], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "escala_posto.csv";
  a.click();
  showToast("Arquivo CSV exportado!", "success");
}

/* ===================== VIEW: EQUIPE & TURNOS ===================== */

function markTeamDirty() {
  teamDirty = true;
  updateTeamDirtyUI();
}

function updateTeamDirtyUI() {
  const uc = getUnitCopy();
  const badge = document.getElementById("teamDirtyBadge");
  if (badge) badge.classList.toggle("hidden", !teamDirty);
  const men = employees.filter((e) => e.gender === "M").length;
  const women = employees.filter((e) => e.gender === "F").length;
  const fixedCnt = employees.filter((e) => !!e.fixed_shift).length;
  const varCnt = employees.length - fixedCnt;
  const stats = document.getElementById("teamStatsLine");
  if (stats) stats.textContent = `${shifts.length} turno(s) • ${employees.length} ${uc.memberCountUnit} (${men}H / ${women}M • ${fixedCnt} fixo, ${varCnt} variável)`;
  const wizShiftCnt = document.getElementById("wizShiftCount");
  if (wizShiftCnt) wizShiftCnt.textContent = shifts.length;
  const wizEmpCnt = document.getElementById("wizEmpCount");
  if (wizEmpCnt) wizEmpCnt.textContent = employees.length;
  renderWizardTeamStatusBanner();
}

function renameShift(idx, rawName) {
  const newName = String(rawName || "").trim();
  const oldName = shifts[idx]?.name || "";
  if (!newName) {
    showToast("O nome do turno não pode ficar em branco.", "warning");
    renderShifts();
    return;
  }
  if (shifts.some((s, i) => i !== idx && s.name.trim().toLowerCase() === newName.toLowerCase())) {
    showToast(`Já existe um turno chamado "${newName}". Use nomes únicos.`, "warning");
    renderShifts();
    return;
  }
  shifts[idx].name = newName;
  if (oldName !== newName) {
    for (const emp of employees) {
      if (emp.fixed_shift === oldName) emp.fixed_shift = newName;
    }
  }
  markTeamDirty();
  renderShifts();
  renderEmployees();
}

function syncShiftDesiredWithMin(s) {
  if (!s) return;
  const baseMin = _safeShiftStaff(s.min_staff, 1);
  if (s.desired_staff != null && +s.desired_staff < baseMin) {
    s.desired_staff = baseMin;
  }
  s.min_staff_by_weekday = s.min_staff_by_weekday || {};
  s.desired_staff_by_weekday = s.desired_staff_by_weekday || {};
  for (const { key } of WEEKDAY_SPECS) {
    const effMin = getShiftMinForWeekday(s, key);
    if (s.desired_staff_by_weekday[key] != null && +s.desired_staff_by_weekday[key] < effMin) {
      s.desired_staff_by_weekday[key] = effMin;
    }
  }
}

function updateShiftNumber(idx, field, rawVal, minVal, maxVal = 999) {
  const num = Number(rawVal);
  const parsed = Number.isFinite(num)
    ? Math.min(maxVal, Math.max(minVal, Math.floor(num)))
    : minVal;
  shifts[idx][field] = parsed;
  if (field === "min_staff") {
    syncShiftDesiredWithMin(shifts[idx]);
  }
  markTeamDirty();
  renderShifts();
}

function stepShiftMinStaff(idx, delta) {
  if (!shifts[idx]) return;
  const cur = _safeShiftStaff(shifts[idx].min_staff, 1);
  const minBound = cur === 0 ? 0 : 1;
  const next = Math.max(minBound, Math.min(50, cur + delta));
  if (next === cur) return;
  shifts[idx].min_staff = next;
  syncShiftDesiredWithMin(shifts[idx]);
  markTeamDirty();
  renderShifts();
}

function toggleShiftCapacityPanel(idx) {
  if (expandedShiftCapacitySet.has(idx)) {
    expandedShiftCapacitySet.delete(idx);
  } else {
    expandedShiftCapacitySet.add(idx);
  }
  renderShifts();
}

function updateShiftWeekdayMin(idx, wdKey, rawVal) {
  const s = shifts[idx];
  if (!s) return;
  const baseMin = _safeShiftStaff(s.min_staff, 1);
  const num = Number(rawVal);
  const parsed = Number.isFinite(num) ? Math.min(50, Math.max(0, Math.floor(num))) : baseMin;
  s.min_staff_by_weekday = s.min_staff_by_weekday || {};
  if (parsed === baseMin) {
    delete s.min_staff_by_weekday[wdKey];
  } else {
    s.min_staff_by_weekday[wdKey] = parsed;
  }
  syncShiftDesiredWithMin(s);
  markTeamDirty();
  renderShifts();
}

function updateShiftWeekdayDesired(idx, wdKey, rawVal) {
  const s = shifts[idx];
  if (!s) return;
  const effMin = getShiftMinForWeekday(s, wdKey);
  const num = Number(rawVal);
  let parsed = Number.isFinite(num) ? Math.min(50, Math.max(0, Math.floor(num))) : effMin;
  if (parsed < effMin) {
    parsed = effMin;
    showToast(`O desejado não pode ser menor que o mínimo (${effMin}) nesse dia.`, "warning");
  }
  s.desired_staff_by_weekday = s.desired_staff_by_weekday || {};
  const fallsBackToEffMin =
    s.desired_staff == null ||
    (s.min_staff_by_weekday?.[wdKey] != null && effMin === 0);
  if (parsed === effMin && fallsBackToEffMin) {
    delete s.desired_staff_by_weekday[wdKey];
  } else {
    s.desired_staff_by_weekday[wdKey] = parsed;
  }
  markTeamDirty();
  renderShifts();
}

function applyShiftReinforcementPreset(idx, preset) {
  const s = shifts[idx];
  if (!s) return;
  s.min_staff_by_weekday = s.min_staff_by_weekday || {};
  s.desired_staff_by_weekday = s.desired_staff_by_weekday || {};
  if (preset === "clear") {
    if (_safeShiftStaff(s.min_staff, 1) < 1) {
      s.min_staff = 1;
    }
    s.desired_staff = null;
    s.min_staff_by_weekday = {};
    s.desired_staff_by_weekday = {};
  } else if (preset === "fri_sat") {
    for (const k of ["sex", "sab"]) {
      s.desired_staff_by_weekday[k] = Math.min(50, getShiftMinForWeekday(s, k) + 1);
    }
    expandedShiftCapacitySet.add(idx);
  } else if (preset === "weekend") {
    for (const k of ["sex", "sab", "dom"]) {
      s.desired_staff_by_weekday[k] = Math.min(50, getShiftMinForWeekday(s, k) + 1);
    }
    expandedShiftCapacitySet.add(idx);
  }
  markTeamDirty();
  renderShifts();
}

async function restaurarTurnosPadrao(autoSave = false) {
  shifts = [
    normalizeShiftObj({ name: "Manhã", start_hhmm: "05:00", end_hhmm: "13:00", break_minutes: 60, min_staff: 2 }),
    normalizeShiftObj({ name: "Tarde", start_hhmm: "13:00", end_hhmm: "22:00", break_minutes: 60, min_staff: 2 }),
  ];
  expandedShiftCapacitySet.clear();
  const validNames = new Set(shifts.map((s) => s.name));
  for (const emp of employees) {
    if (emp.fixed_shift && !validNames.has(emp.fixed_shift)) {
      emp.fixed_shift = pickLeastCoveredShiftName();
    }
  }
  markTeamDirty();
  syncWizard12x36Section();
  renderShifts();
  renderEmployees();
  if (autoSave) {
    const ok = await salvarCadastroPosto(true);
    if (ok) {
      showToast("Turnos restaurados para o padrão (Manhã 2/dia + Tarde 2/dia) e salvos!", "success");
    }
  } else {
    showToast("Modelo padrão carregado (Manhã 2/dia + Tarde 2/dia). Edite se desejar e clique em Salvar para persistir.", "info");
  }
}

function confirmarRestaurarTurnosPadrao() {
  if (!shifts.length) {
    restaurarTurnosPadrao(false);
    return;
  }
  openConfirmModal({
    title: "Restaurar turnos padrão?",
    message:
      "Os turnos deste posto serão redefinidos para Manhã (05:00 às 13:00, 2 frentistas/dia) e Tarde (13:00 às 22:00, 2 frentistas/dia) — mínimo de 6 frentistas na escala 5x2. Deseja continuar?",
    confirmLabel: "Restaurar Padrão",
    onConfirm: async () => {
      await restaurarTurnosPadrao(false);
    },
  });
}

function removeShift(idx) {
  const removed = shifts[idx];
  if (!removed) return;
  shifts.splice(idx, 1);
  expandedShiftCapacitySet.clear();
  let affected = 0;
  for (const emp of employees) {
    if (emp.fixed_shift === removed.name) {
      emp.fixed_shift = null;
      affected++;
    }
  }
  markTeamDirty();
  renderShifts();
  renderEmployees();
  if (affected > 0) {
    showToast(`Turno "${removed.name}" removido. ${affected} frentista(s) passaram para Turno Variável.`, "info");
  }
}

function setShiftRegime(idx, newRegime) {
  const s = shifts[idx];
  if (!s) return;
  const reg = newRegime === "12x36" ? "12x36" : "5x2";
  s.regime = reg;
  if (reg === "12x36") {
    s.intrajornada_mode = s.intrajornada_mode || "granted";
    const st = parseHHMM(s.start_hhmm);
    const en = parseHHMM(s.end_hhmm);
    if (st === null || en === null || en - st > 720 || en - st < 600) {
      s.start_hhmm = "07:00";
      s.end_hhmm = "19:00";
      s.break_minutes = 60;
    }
  } else {
    s.intrajornada_mode = "granted";
  }
  for (const emp of employees) {
    if (emp.fixed_shift === s.name && (emp.work_regime || "5x2") !== reg) {
      emp.work_regime = reg;
      emp.prev_last_shift_end_offset_min = null;
    }
  }
  markTeamDirty();
  syncWizard12x36Section();
  renderShifts();
  renderEmployees();
}

function setEmployeeRegime(idx, newRegime) {
  const emp = employees[idx];
  if (!emp) return;
  const reg = newRegime === "12x36" ? "12x36" : "5x2";
  emp.work_regime = reg;
  emp.prev_last_shift_end_offset_min = null;
  if (reg === "12x36") {
    emp.prev_consecutive_days = emp.prev_consecutive_days > 0 ? 1 : 0;
  }
  const compat = shifts.filter((s) => (s.regime || "5x2") === reg);
  if (emp.fixed_shift && !compat.some((s) => s.name === emp.fixed_shift)) {
    emp.fixed_shift = compat[0]?.name || null;
  }
  markTeamDirty();
  syncWizard12x36Section();
  renderEmployees();
}

function setEmployeeShiftMode(idx, mode) {
  const emp = employees[idx];
  if (!emp) return;
  const reg = emp.work_regime || "5x2";
  const compat = shifts.filter((s) => (s.regime || "5x2") === reg);
  if (mode === "variable") {
    emp.fixed_shift = null;
  } else {
    if (!compat.length) {
      emp.fixed_shift = null;
      showToast(`Cadastre ao menos 1 turno em regime ${reg} antes de fixar um frentista.`, "info");
    } else {
      emp.fixed_shift = emp.fixed_shift && compat.some((s) => s.name === emp.fixed_shift) ? emp.fixed_shift : compat[0]?.name || null;
    }
  }
  markTeamDirty();
  renderEmployees();
}

function buildShiftCardsHtml() {
  const uc = getUnitCopy();
  if (!shifts.length) {
    return `
      <div class="p-4 rounded-xl border border-dashed border-slate-300 bg-white text-center space-y-2.5">
        <div class="text-xs font-semibold text-slate-700">Nenhum turno cadastrado ainda</div>
        <p class="text-[11px] text-slate-500">Carregue o modelo sugerido (Manhã e Tarde, editável antes de salvar) ou adicione turnos manualmente.</p>
        <div class="flex flex-wrap items-center justify-center gap-1.5 pt-0.5">
          <button type="button" onclick="confirmarRestaurarTurnosPadrao()" class="text-xs bg-teal-700 hover:bg-teal-800 text-white font-semibold px-3 py-1.5 rounded-lg cursor-pointer">
            Sugerir turnos padrão (Manhã + Tarde)
          </button>
          <button type="button" onclick="addShift()" class="text-xs bg-slate-900 hover:bg-slate-800 text-white font-semibold px-3 py-1.5 rounded-lg cursor-pointer">
            + Turno manual
          </button>
          <button type="button" onclick="addShift12x36Preset()" class="text-xs bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 text-indigo-800 font-semibold px-3 py-1.5 rounded-lg cursor-pointer">
            + 12x36
          </button>
        </div>
      </div>
    `;
  }
  return shifts
    .map((s, idx) => {
      const reg = s.regime || "5x2";
      const is12 = reg === "12x36";
      const intraMode = is12 ? s.intrajornada_mode || "granted" : "granted";
      const prev = computeShiftPreview(s);
      const minStaff = _safeShiftStaff(s.min_staff, 1);
      const wdMins = WEEKDAY_SPECS.map((w) => getShiftMinForWeekday(s, w.key));
      const wdDesired = WEEKDAY_SPECS.map((w) => getShiftDesiredForWeekday(s, w.key));
      const maxMinStaff = Math.max(...wdMins);
      const weeklyMinDemand = wdMins.reduce((a, b) => a + b, 0);
      const maxPairMin12 = Math.max(...wdMins.map((v, i) => v + wdMins[(i + 1) % 7]));
      const recForShift = is12 ? maxPairMin12 : Math.ceil(weeklyMinDemand / 5);
      const isHigh = maxMinStaff > 6;
      const hasCustomCap = shiftHasCustomCapacity(s);
      const isCapOpen = expandedShiftCapacitySet.has(idx);
      const capSummary = formatShiftCapacitySummary(s);
      const inactiveDayLabels = WEEKDAY_SPECS.filter((_, i) => wdMins[i] === 0 && wdDesired[i] === 0).map((w) => w.label);

      const weekdayPanelHtml = isCapOpen
        ? `
          <div class="mt-1.5 p-2.5 rounded-lg border border-teal-200/80 bg-white space-y-2">
            <div class="flex flex-wrap items-center justify-between gap-1.5">
              <div>
                <div class="text-[11px] font-bold text-slate-800">Mínimo obrigatório &times; Reforço desejado (Seg–Dom)</div>
                <div class="text-[10px] text-slate-500">Mínimo é regra rígida. Desejado é meta flexível atendida conforme equipe disponível, sem violar CLT.</div>
              </div>
              <div class="flex flex-wrap items-center gap-1">
                <button type="button" data-click-action="shift-reinf-preset" data-shift-idx="${idx}" data-preset="fri_sat"
                  class="px-2 py-0.5 rounded-md text-[10px] font-semibold bg-teal-50 hover:bg-teal-100 text-teal-800 border border-teal-200 cursor-pointer">+1 Sex/Sáb</button>
                <button type="button" data-click-action="shift-reinf-preset" data-shift-idx="${idx}" data-preset="weekend"
                  class="px-2 py-0.5 rounded-md text-[10px] font-semibold bg-teal-50 hover:bg-teal-100 text-teal-800 border border-teal-200 cursor-pointer">+1 Sex–Dom</button>
                ${
                  hasCustomCap
                    ? `<button type="button" data-click-action="shift-reinf-preset" data-shift-idx="${idx}" data-preset="clear"
                        class="px-2 py-0.5 rounded-md text-[10px] font-semibold bg-slate-100 hover:bg-slate-200 text-slate-700 cursor-pointer">Limpar</button>`
                    : ""
                }
              </div>
            </div>
            <div class="grid grid-cols-8 gap-1 items-center text-center">
              <div class="text-[10px] font-bold text-slate-400 uppercase text-left">Dia</div>
              ${WEEKDAY_SPECS.map((w, wIdx) => {
                const isInactiveDay = wdMins[wIdx] === 0 && wdDesired[wIdx] === 0;
                const cls = isInactiveDay
                  ? "text-slate-400"
                  : w.key === "sex" || w.key === "sab" || w.key === "dom"
                    ? "text-teal-800"
                    : "text-slate-600";
                const tip = isInactiveDay ? ` title="Sem operação em ${w.label} (mín. 0)"` : "";
                return `<div class="text-[10px] font-bold ${cls}"${tip}>${w.label}</div>`;
              }).join("")}

              <div class="text-[10px] font-bold text-slate-600 uppercase text-left" title="Mínimo obrigatório neste dia da semana (0 = sem operação)">Mín.</div>
              ${WEEKDAY_SPECS.map((w, wIdx) => {
                const mv = wdMins[wIdx];
                const isZero = mv === 0;
                const isOv = s.min_staff_by_weekday?.[w.key] != null && mv !== minStaff;
                const inputCls = isZero
                  ? "border-slate-300 border-dashed bg-slate-100 text-slate-400"
                  : isOv
                    ? "border-amber-400 bg-amber-50/70 text-amber-950"
                    : "border-slate-200 bg-slate-50/60 text-slate-800";
                const tip = isZero ? ` title="Sem operação obrigatória em ${w.label} (0)"` : "";
                return `<input type="number" min="0" max="50" onwheel="this.blur()" onfocus="this.select()"
                  aria-label="Mínimo ${esc(s.name)} ${w.label}"${tip}
                  class="w-full border rounded-md py-1 text-center text-[11px] font-semibold ${inputCls}"
                  value="${mv}" data-change-action="shift-weekday-min" data-shift-idx="${idx}" data-weekday="${w.key}" />`;
              }).join("")}

              <div class="text-[10px] font-bold text-emerald-700 uppercase text-left" title="Meta desejada (reforço flexível) neste dia da semana">Des.</div>
              ${WEEKDAY_SPECS.map((w, wIdx) => {
                const mv = wdMins[wIdx];
                const dv = wdDesired[wIdx];
                const isInactiveDay = mv === 0 && dv === 0;
                const isReinf = dv > mv;
                const inputCls = isInactiveDay
                  ? "border-slate-200 border-dashed bg-slate-100/70 text-slate-400"
                  : isReinf
                    ? "border-emerald-400 bg-emerald-50 text-emerald-900"
                    : "border-slate-200 bg-white text-slate-600";
                const tip = isInactiveDay ? ` title="Turno sem operação em ${w.label} (0)"` : "";
                return `<input type="number" min="${mv}" max="50" onwheel="this.blur()" onfocus="this.select()"
                  aria-label="Desejado ${esc(s.name)} ${w.label}"${tip}
                  class="w-full border rounded-md py-1 text-center text-[11px] font-bold ${inputCls}"
                  value="${dv}" data-change-action="shift-weekday-desired" data-shift-idx="${idx}" data-weekday="${w.key}" />`;
              }).join("")}
            </div>
            ${
              inactiveDayLabels.length
                ? `<div class="text-[10px] text-slate-500">Sem operação neste turno: <strong>${esc(inactiveDayLabels.join(", "))}</strong> (0 = folga recorrente do turno, sem alocações).</div>`
                : ""
            }
          </div>
        `
        : "";

      return `
        <div class="p-3 rounded-xl border ${isHigh ? "border-red-300 bg-red-50/40" : is12 ? "border-indigo-200 bg-indigo-50/35" : "border-slate-200 bg-slate-50"} space-y-2.5 text-xs">
          <div class="flex flex-wrap sm:flex-nowrap items-end gap-2">
            <div class="flex-1 min-w-[100px]">
              <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Nome do Turno</label>
              <input class="w-full border border-slate-300 rounded-lg px-2 py-1.5 bg-white font-semibold" value="${esc(s.name)}" onchange="renameShift(${idx}, this.value)" />
            </div>
            <div class="w-[76px] shrink-0">
              <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Regime</label>
              <select class="w-full border rounded-lg px-1.5 py-1.5 text-[11px] font-bold ${is12 ? "border-indigo-300 bg-indigo-100 text-indigo-900" : "border-slate-300 bg-white text-slate-800"}"
                onchange="setShiftRegime(${idx}, this.value)" title="Regime de jornada do turno: 5x2 ou 12x36 (Art. 59-A CLT)">
                <option value="5x2" ${!is12 ? "selected" : ""}>5x2</option>
                <option value="12x36" ${is12 ? "selected" : ""}>12x36</option>
              </select>
            </div>
            <div class="w-[66px] shrink-0">
              <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Início</label>
              <input class="w-full border border-slate-300 rounded-lg px-1.5 py-1.5 bg-white text-center" value="${esc(s.start_hhmm)}" onchange="shifts[${idx}].start_hhmm=this.value.trim(); markTeamDirty(); renderShifts();" />
            </div>
            <div class="w-[66px] shrink-0">
              <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Fim</label>
              <input class="w-full border border-slate-300 rounded-lg px-1.5 py-1.5 bg-white text-center" value="${esc(s.end_hhmm)}" onchange="shifts[${idx}].end_hhmm=this.value.trim(); markTeamDirty(); renderShifts();" />
            </div>
          </div>

          <div class="flex flex-wrap items-end justify-between gap-2 pt-1.5 border-t border-slate-200/70">
            <div class="flex flex-wrap items-end gap-2.5">
              <div>
                <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Intervalo (min)</label>
                <input type="number" min="0" max="240" onwheel="this.blur()" onfocus="this.select()"
                  class="w-16 border border-slate-300 rounded-lg px-1.5 py-1 bg-white text-center"
                  value="${s.break_minutes}" onchange="updateShiftNumber(${idx}, 'break_minutes', this.value, 0, 240)" />
              </div>
              ${
                is12
                  ? `<div>
                      <label class="block text-[10px] font-semibold text-indigo-800 uppercase mb-0.5" title="Art. 59-A / Art. 71 §4º CLT: intervalo concedido (descansado) ou indenizado (+50% na folha)">Intrajornada</label>
                      <select class="border border-indigo-200 rounded-lg px-1.5 py-1 bg-white text-[11px] font-semibold text-slate-800"
                        onchange="shifts[${idx}].intrajornada_mode=this.value; markTeamDirty(); renderShifts();">
                        <option value="granted" ${intraMode === "granted" ? "selected" : ""}>Concedido</option>
                        <option value="indemnified" ${intraMode === "indemnified" ? "selected" : ""}>Indenizado (+50%)</option>
                      </select>
                    </div>`
                  : ""
              }
              <div>
                <label class="block text-[10px] font-semibold ${isHigh ? "text-red-700" : "text-slate-600"} uppercase mb-0.5"
                  title="Quantidade mínima obrigatória de ${uc.memberPlural} trabalhando ao mesmo tempo neste turno por dia">
                  Mínimo/dia${isHigh ? " (Alto!)" : ""}
                </label>
                <div class="inline-flex items-center rounded-lg border ${isHigh ? "border-red-400 bg-white" : "border-slate-300 bg-white"} overflow-hidden">
                  <button type="button" onclick="stepShiftMinStaff(${idx}, -1)" title="Diminuir"
                    class="px-2 py-1 text-slate-700 hover:bg-slate-100 font-bold cursor-pointer select-none">&minus;</button>
                  <input type="number" min="${minStaff === 0 ? 0 : 1}" max="50" onwheel="this.blur()" onfocus="this.select()"
                    title="${uc.memberCapitalPlural} trabalhando neste turno por dia (mínimo obrigatório)"
                    class="w-11 border-x border-slate-200 py-1 text-center font-bold ${isHigh ? "text-red-700" : "text-slate-900"} outline-none"
                    value="${minStaff}" onchange="updateShiftNumber(${idx}, 'min_staff', this.value, ${minStaff === 0 ? 0 : 1}, 50)" />
                  <button type="button" onclick="stepShiftMinStaff(${idx}, 1)" title="Aumentar"
                    class="px-2 py-1 text-slate-700 hover:bg-slate-100 font-bold cursor-pointer select-none">+</button>
                </div>
              </div>
              <button type="button" data-click-action="shift-capacity-toggle" data-shift-idx="${idx}"
                class="px-2.5 py-1.5 rounded-lg text-[11px] font-semibold border transition cursor-pointer ${
                  isCapOpen
                    ? "bg-teal-700 text-white border-teal-700"
                    : hasCustomCap
                      ? "bg-emerald-50 hover:bg-emerald-100 text-emerald-900 border-emerald-300"
                      : "bg-white hover:bg-teal-50 text-teal-800 border-teal-200"
                }"
                title="Configurar mínimo e reforço desejado individualizados de segunda a domingo">
                ${isCapOpen ? "Ocultar seg–dom" : hasCustomCap ? "Editar reforço seg–dom" : "+ Reforço seg–dom"}
              </button>
            </div>

            <button type="button" onclick="removeShift(${idx})" class="text-[11px] text-red-600 hover:underline font-semibold cursor-pointer pb-1">Remover</button>
          </div>

          ${weekdayPanelHtml}

          ${
            isRolesUiActive()
              ? `<div class="pt-1.5 border-t border-slate-200/70 flex flex-wrap items-center gap-2">
                  <label class="text-[10px] font-semibold text-slate-600 uppercase shrink-0">Cargo/função (opc.)</label>
                  <input type="text" list="roleSuggestionsList" maxlength="60"
                    placeholder="${esc(uc.shiftRolePlaceholder)}"
                    value="${esc(s.role_tag || "")}"
                    data-change-action="shift-role-tag" data-shift-idx="${idx}"
                    class="flex-1 min-w-[140px] border border-slate-300 rounded-lg px-2 py-1 bg-white text-xs text-slate-800 outline-none focus:border-teal-600" />
                </div>`
              : ""
          }

          <div class="flex flex-wrap items-center justify-between gap-1 text-[11px]">
            <span class="${!prev.valid ? "text-red-600 font-semibold" : prev.warnBreak ? "text-amber-700 font-medium" : "text-slate-600"}">
              ${esc(prev.label)}${prev.warnBreak ? " (int. < 60m requer CCT)" : ""}${hasCustomCap && !isCapOpen ? ` • <strong class="text-emerald-800">${esc(capSummary)}</strong>` : ""}
            </span>
            <span class="${isHigh ? "text-red-700 font-semibold" : is12 ? "text-indigo-700 font-medium" : "text-slate-500"}">
              Mín. ${recForShift} fixo(s) p/ ${is12 ? "alternância 12x36" : "cobrir folgas 5x2"}
            </span>
          </div>
        </div>
      `;
    })
    .join("");
}

function renderShifts() {
  syncUnitTypeUI();
  updateTeamDirtyUI();
  syncRolesToggleUI();
  syncRoleSuggestionsDatalist();
  const html = buildShiftCardsHtml();
  const teamEl = document.getElementById("shiftsContainer");
  if (teamEl) teamEl.innerHTML = html;
  const wizEl = document.getElementById("wizShiftsContainer");
  if (wizEl) wizEl.innerHTML = html;
  renderExternalContinuityPanel();
}

function formatCpfDisplay(raw) {
  const d = String(raw || "").replace(/\D+/g, "").slice(0, 11);
  if (d.length <= 3) return d;
  if (d.length <= 6) return `${d.slice(0, 3)}.${d.slice(3)}`;
  if (d.length <= 9) return `${d.slice(0, 3)}.${d.slice(3, 6)}.${d.slice(6)}`;
  return `${d.slice(0, 3)}.${d.slice(3, 6)}.${d.slice(6, 9)}-${d.slice(9)}`;
}

function isValidCpfClient(raw) {
  const d = String(raw || "").replace(/\D+/g, "");
  if (!d) return true; // opcional
  if (d.length !== 11 || /^(\d)\1{10}$/.test(d)) return false;
  let sum = 0;
  for (let i = 0; i < 9; i++) sum += parseInt(d[i], 10) * (10 - i);
  let r1 = (sum * 10) % 11;
  if (r1 === 10) r1 = 0;
  if (r1 !== parseInt(d[9], 10)) return false;
  sum = 0;
  for (let i = 0; i < 10; i++) sum += parseInt(d[i], 10) * (11 - i);
  let r2 = (sum * 10) % 11;
  if (r2 === 10) r2 = 0;
  return r2 === parseInt(d[10], 10);
}

function updateEmpCpf(idx, inputEl) {
  const digits = String(inputEl.value || "").replace(/\D+/g, "").slice(0, 11);
  inputEl.value = formatCpfDisplay(digits);
  employees[idx].cpf = digits;
  const ok = isValidCpfClient(digits);
  inputEl.classList.toggle("border-red-400", !ok);
  inputEl.classList.toggle("bg-red-50", !ok);
  inputEl.title = ok
    ? "CPF opcional para integração eSocial/Folha/REP-P"
    : "CPF inválido (verifique os 11 dígitos)";
  markTeamDirty();
}

function buildEmployeeRowsHtml(rows, includeAbsencesCol = true) {
  const uc = getUnitCopy();
  const showRoles = isRolesUiActive();
  const compactRoles = showRoles && includeAbsencesCol;
  const emptyColspan = (includeAbsencesCol ? 8 : 5) + (showRoles ? 1 : 0);
  if (!rows.length) {
    return `<tr><td colspan="${emptyColspan}" class="py-6 text-center text-slate-400">${esc(uc.emptyMembersText)}</td></tr>`;
  }
  return rows
    .map(({ e, idx }) => {
      const reg = e.work_regime || "5x2";
      const is12 = reg === "12x36";
      const compatShifts = shifts.filter(
        (s) => (s.regime || "5x2") === reg && (!showRoles || isEmpEligibleForShiftClient(e, s) || e.fixed_shift === s.name)
      );
      const absCount = (e.absences || []).length;
      const roleCell = showRoles
        ? `<td class="py-1.5 pr-2">
            <div class="flex flex-col gap-1 ${compactRoles ? "w-[112px]" : "min-w-[108px]"}">
              <input type="text" list="roleSuggestionsList" maxlength="60"
                placeholder="${esc(uc.primaryRolePlaceholder)}"
                value="${esc(e.primary_role || "")}"
                data-change-action="emp-primary-role" data-emp-idx="${idx}"
                class="w-full border border-slate-300 rounded-lg ${compactRoles ? "px-1.5 py-0.5 text-[11px]" : "px-2 py-1 text-[11px]"} bg-white font-medium outline-none focus:border-teal-600" />
              <input type="text" maxlength="200"
                placeholder="${esc(compactRoles ? "Outros (vírgula)" : uc.allowedRolesPlaceholder)}"
                title="Cargos adicionais autorizados para folguista polivalente (separe por vírgula)"
                value="${esc((e.allowed_roles || []).join(", "))}"
                data-change-action="emp-allowed-roles" data-emp-idx="${idx}"
                class="w-full border border-slate-200 rounded-lg ${compactRoles ? "px-1.5 py-0.5" : "px-2 py-0.5"} bg-slate-50 text-[10px] text-slate-700 outline-none focus:border-teal-600 focus:bg-white" />
            </div>
          </td>`
        : "";
      const absCell = includeAbsencesCol
        ? `<td class="py-1.5 pr-2">
            <button type="button" data-click-action="employee-absences" data-emp-id="${esc(e.id)}" title="Férias, folgas solicitadas e atestados" class="${compactRoles ? "px-1.5 py-1 text-[10px] whitespace-nowrap" : "px-2.5 py-1 text-[11px]"} rounded-lg border cursor-pointer ${absCount > 0 ? "bg-amber-100 border-amber-300 text-amber-900 font-semibold" : "bg-slate-50 border-slate-200 text-slate-600 hover:bg-slate-100"}">
              ${compactRoles ? `Férias/At. (${absCount})` : `Férias / Atest. (${absCount})`}
            </button>
          </td>`
        : "";
      const cpfOk = isValidCpfClient(e.cpf || "");
      const idCols = includeAbsencesCol
        ? `<td class="py-1.5 pr-2">
            <input class="${compactRoles ? "w-[96px] px-1 py-1 text-[10px]" : "w-28 px-2 py-1 text-[11px]"} border ${cpfOk ? "border-slate-300 bg-white" : "border-red-400 bg-red-50"} rounded-lg font-mono"
              placeholder="000.000.000-00" maxlength="14" value="${esc(formatCpfDisplay(e.cpf || ""))}"
              oninput="updateEmpCpf(${idx}, this)" title="${cpfOk ? "CPF opcional para integração eSocial/Folha/REP-P" : "CPF inválido"}" />
          </td>
          <td class="py-1.5 pr-2">
            <input class="${compactRoles ? "w-[52px] px-1 py-1 text-[10px]" : "w-20 px-2 py-1 text-[11px]"} border border-slate-300 rounded-lg bg-white font-mono"
              placeholder="Opc." maxlength="40" value="${esc(e.registration_code || "")}"
              onchange="employees[${idx}].registration_code=this.value.trim(); markTeamDirty();" />
          </td>`
        : "";
      const shiftModeCell = compactRoles
        ? `<div class="flex flex-col gap-1 w-[102px]">
            <select class="w-full border border-slate-300 rounded-lg px-1 py-0.5 text-[10px] font-semibold ${e.fixed_shift ? "bg-teal-50 text-teal-900 border-teal-300" : "bg-amber-50 text-amber-900 border-amber-300"}"
              onchange="setEmployeeShiftMode(${idx}, this.value)" title="Fixo: trabalha sempre no turno escolhido. Variável: pode alternar turnos do mesmo regime respeitando CLT.">
              <option value="fixed" ${e.fixed_shift ? "selected" : ""}>Fixo</option>
              <option value="variable" ${!e.fixed_shift ? "selected" : ""}>Variável</option>
            </select>
            ${
              e.fixed_shift
                ? `<select class="w-full border border-slate-300 rounded-lg px-1 py-0.5 bg-white text-[10px]" onchange="employees[${idx}].fixed_shift = this.value; markTeamDirty(); renderExternalContinuityPanel();">
                    ${compatShifts.map((s) => `<option value="${esc(s.name)}" ${e.fixed_shift === s.name ? "selected" : ""}>${esc(s.name)}</option>`).join("")}
                  </select>`
                : `<span class="text-[10px] text-slate-500 italic px-1 truncate">Qualquer ${esc(reg)}</span>`
            }
          </div>`
        : `<div class="flex items-center gap-1">
            <select class="border border-slate-300 rounded-lg px-1.5 py-1 text-[11px] font-semibold ${e.fixed_shift ? "bg-teal-50 text-teal-900 border-teal-300" : "bg-amber-50 text-amber-900 border-amber-300"}"
              onchange="setEmployeeShiftMode(${idx}, this.value)" title="Fixo: trabalha sempre no turno escolhido. Variável: pode alternar turnos do mesmo regime respeitando CLT.">
              <option value="fixed" ${e.fixed_shift ? "selected" : ""}>Fixo</option>
              <option value="variable" ${!e.fixed_shift ? "selected" : ""}>Variável</option>
            </select>
            ${
              e.fixed_shift
                ? `<select class="border border-slate-300 rounded-lg px-1.5 py-1 bg-white text-[11px]" onchange="employees[${idx}].fixed_shift = this.value; markTeamDirty(); renderExternalContinuityPanel();">
                    ${compatShifts.map((s) => `<option value="${esc(s.name)}" ${e.fixed_shift === s.name ? "selected" : ""}>${esc(s.name)}</option>`).join("")}
                  </select>`
                : `<span class="text-[11px] text-slate-500 italic px-1">Qualquer ${esc(reg)}</span>`
            }
          </div>`;
      return `<tr class="border-b border-slate-100 hover:bg-slate-50/70">
        <td class="py-1.5 pr-2"><input class="w-full ${compactRoles ? "min-w-[82px] px-1.5 py-1 text-[11px]" : "min-w-[110px] px-2 py-1"} border border-slate-300 rounded-lg bg-white font-medium" value="${esc(e.name)}" onchange="employees[${idx}].name=this.value.trim(); markTeamDirty(); renderExternalContinuityPanel();" /></td>
        ${idCols}
        <td class="py-1.5 pr-2">
          <select class="border border-slate-300 rounded-lg ${compactRoles ? "px-1 py-1 text-[11px]" : "px-1.5 py-1"} bg-white" onchange="employees[${idx}].gender=this.value; markTeamDirty(); renderExternalContinuityPanel();">
            <option value="M" ${e.gender === "M" ? "selected" : ""}>M</option>
            <option value="F" ${e.gender === "F" ? "selected" : ""}>F</option>
          </select>
        </td>
        <td class="py-1.5 pr-2">
          <select class="border rounded-lg ${compactRoles ? "px-1 py-1 text-[10px]" : "px-1.5 py-1 text-[11px]"} font-bold ${is12 ? "border-indigo-300 bg-indigo-100 text-indigo-900" : "border-slate-300 bg-white text-slate-700"}"
            onchange="setEmployeeRegime(${idx}, this.value)" title="Art. 59-A CLT: mantenha acordo individual escrito ou CCT arquivado no RH para ${uc.memberPlural} 12x36.">
            <option value="5x2" ${!is12 ? "selected" : ""}>5x2</option>
            <option value="12x36" ${is12 ? "selected" : ""}>12x36</option>
          </select>
        </td>
        <td class="py-1.5 pr-2">
          ${shiftModeCell}
        </td>
        ${roleCell}
        ${absCell}
        <td class="py-1.5 text-right"><button type="button" onclick="confirmarRemoverFrentista(${idx})" title="${esc(uc.removeMemberTitle)}" class="text-red-500 hover:text-red-700 font-bold text-base leading-none cursor-pointer">&times;</button></td>
      </tr>`;
    })
    .join("");
}

function renderEmployees() {
  document.getElementById("empCount").textContent = employees.length;
  syncUnitTypeUI();
  updateTeamDirtyUI();
  syncRolesToggleUI();
  syncRoleSuggestionsDatalist();
  const term = (document.getElementById("empSearch")?.value || "").trim().toLowerCase();
  const termDigits = term.replace(/\D+/g, "");
  const allRows = employees.map((e, idx) => ({ e, idx }));
  const filteredRows = allRows.filter(
    ({ e }) =>
      !term ||
      e.name.toLowerCase().includes(term) ||
      (e.registration_code || "").toLowerCase().includes(term) ||
      (termDigits && (e.cpf || "").includes(termDigits))
  );

  const tbody = document.getElementById("employeesBody");
  if (tbody) tbody.innerHTML = buildEmployeeRowsHtml(filteredRows, true);

  const wizTbody = document.getElementById("wizEmployeesBody");
  if (wizTbody) wizTbody.innerHTML = buildEmployeeRowsHtml(allRows, false);

  renderExternalContinuityPanel();
}

function confirmarRemoverFrentista(idx) {
  const emp = employees[idx];
  if (!emp) return;
  const uc = getUnitCopy();

  const rosterEntry = latestScheduleRoster?.employees?.find((r) => r.id === emp.id && r.days_worked > 0);
  if (rosterEntry) {
    openConfirmModal({
      title: `Excluir ${uc.memberSingular} "${emp.name}"?`,
      message: `Atenção: "${emp.name}" está alocado(a) na escala em curso (${formatBR(latestScheduleRoster.start_date)} a ${formatBR(latestScheduleRoster.end_date)}) com ${rosterEntry.days_worked} dia(s) de trabalho. Excluir este ${uc.memberSingular} vai gerar inconsistências de cobertura nessa escala. Após salvar a equipe, abra "Escala & Mural" para ajustar manualmente os turnos afetados ou gerar uma nova escala.`,
      confirmLabel: "Excluir mesmo assim",
      danger: true,
      onConfirm: () => {
        employees.splice(idx, 1);
        markTeamDirty();
        renderEmployees();
        showToast(`"${emp.name}" removido da lista. Salve a equipe e revise a escala em curso no Mural.`, "warning");
      },
    });
    return;
  }

  employees.splice(idx, 1);
  markTeamDirty();
  renderEmployees();
}

function addShift() {
  let n = shifts.length + 1;
  while (shifts.some((s) => s.name.trim().toLowerCase() === `turno ${n}`)) n++;
  const defaultHours =
    shifts.length === 0
      ? ["06:00", "14:00"]
      : shifts.length === 1
        ? ["14:00", "22:00"]
        : ["22:00", "30:00"];
  shifts.push(normalizeShiftObj({ name: `Turno ${n}`, start_hhmm: defaultHours[0], end_hhmm: defaultHours[1], break_minutes: 60, min_staff: 2, regime: "5x2", intrajornada_mode: "granted" }));
  markTeamDirty();
  syncWizard12x36Section();
  renderShifts();
  renderEmployees();
}

function addShift12x36Preset() {
  const hasDay12 = shifts.some((s) => (s.regime || "5x2") === "12x36" && parseHHMM(s.start_hhmm) < 900);
  const baseName = hasDay12 ? "Noite 12x36" : "Dia 12x36";
  let name = baseName;
  let k = 2;
  while (shifts.some((s) => s.name.trim().toLowerCase() === name.toLowerCase())) {
    name = `${baseName} ${k++}`;
  }
  shifts.push(normalizeShiftObj({
    name,
    start_hhmm: hasDay12 ? "19:00" : "07:00",
    end_hhmm: hasDay12 ? "31:00" : "19:00",
    break_minutes: 60,
    min_staff: 1,
    regime: "12x36",
    intrajornada_mode: "granted",
  }));
  markTeamDirty();
  syncWizard12x36Section();
  renderShifts();
  renderEmployees();
  showToast(`Turno 12x36 "${name}" adicionado. Cadastre ou ajuste frentistas para o regime 12x36.`, "info");
}

function pickLeastCoveredShift() {
  if (!shifts.length) return null;
  let bestShift = shifts[0];
  let bestScore = Infinity;
  for (const s of shifts) {
    const reg = s.regime || "5x2";
    const fixedCnt = employees.filter((e) => e.fixed_shift === s.name && (e.work_regime || "5x2") === reg).length;
    const wdMins = WEEKDAY_SPECS.map((w) => getShiftMinForWeekday(s, w.key));
    const target = reg === "12x36"
      ? Math.max(...wdMins.map((v, i) => v + wdMins[(i + 1) % 7]))
      : Math.ceil(wdMins.reduce((a, b) => a + b, 0) / 5);
    const ratio = fixedCnt / Math.max(1, target);
    if (ratio < bestScore) {
      bestScore = ratio;
      bestShift = s;
    }
  }
  return bestShift;
}

function pickLeastCoveredShiftName() {
  return pickLeastCoveredShift()?.name || null;
}

function addEmployee(preferredShift = undefined) {
  const uc = getUnitCopy();
  const n = employees.length + 1;
  const chosenObj =
    preferredShift !== undefined
      ? shifts.find((s) => s.name === preferredShift) || null
      : pickLeastCoveredShift();
  const shiftChoice = preferredShift !== undefined ? preferredShift : chosenObj?.name || null;
  const regChoice = chosenObj?.regime || "5x2";
  employees.push({
    id: `E${Date.now()}_${n}_${Math.floor(Math.random() * 1000)}`,
    name: `${uc.memberCapitalSingular} ${n}`,
    gender: "M",
    fixed_shift: shiftChoice,
    work_regime: regChoice,
    prev_sundays_streak: 0,
    prev_consecutive_days: 0,
    prev_last_shift_end_offset_min: null,
    absences: [],
    registration_code: "",
    cpf: "",
    primary_role: normalizeRoleLabelClient(chosenObj?.role_tag || ""),
    allowed_roles: [],
  });
  markTeamDirty();
  syncWizard12x36Section();
  renderEmployees();
}

function criarEquipeInicialRecomendada(confirmed = false) {
  const uc = getUnitCopy();
  if (!shifts.length) {
    shifts.push(
      normalizeShiftObj({ name: "Manhã", start_hhmm: "05:00", end_hhmm: "13:00", break_minutes: 60, min_staff: 2, regime: "5x2", intrajornada_mode: "granted" }),
      normalizeShiftObj({ name: "Tarde", start_hhmm: "13:00", end_hhmm: "22:00", break_minutes: 60, min_staff: 2, regime: "5x2", intrajornada_mode: "granted" })
    );
  }
  const cap = computeTeamCapacityAnalysis();
  const target = Math.max(1, cap.recommendedFixedTotal);
  const toAdd = Math.max(0, target - employees.length);
  if (toAdd > 12 && !confirmed) {
    openConfirmModal({
      title: `Confirmar criação de ${toAdd} ${uc.memberPlural}?`,
      message: `Os turnos atuais exigem ${cap.totalDailyStaff} ${uc.memberPlural} trabalhando por dia (mínimo de ${target} cadastrados). Se esse valor for alto por engano, cancele e ajuste o campo "${uc.memberCapitalPlural}/dia" em cada turno ou clique em "Padrão". Deseja realmente criar ${toAdd} ${uc.memberPlural}?`,
      confirmLabel: `Sim, criar ${toAdd} ${uc.memberPlural}`,
      onConfirm: () => criarEquipeInicialRecomendada(true),
    });
    return;
  }
  for (let i = 0; i < toAdd; i++) {
    const n = employees.length + 1;
    const picked = pickLeastCoveredShift();
    employees.push({
      id: `E${Date.now()}_${n}_${i}`,
      name: `${uc.memberCapitalSingular} ${n}`,
      gender: "M",
      fixed_shift: picked?.name || null,
      work_regime: picked?.regime || "5x2",
      prev_sundays_streak: 0,
      prev_consecutive_days: 0,
      prev_last_shift_end_offset_min: null,
      absences: [],
      primary_role: normalizeRoleLabelClient(picked?.role_tag || ""),
      allowed_roles: [],
    });
  }
  markTeamDirty();
  syncWizard12x36Section();
  renderShifts();
  renderEmployees();
  showToast(`Equipe inicial criada com ${employees.length} ${uc.memberPlural} distribuídos nos ${shifts.length} turno(s).`, "success");
}

function completarEquipeRecomendada(confirmed = false) {
  const uc = getUnitCopy();
  const cap = computeTeamCapacityAnalysis();
  const toAdd = cap.shortfallTotal;
  if (toAdd <= 0) return;
  if (toAdd > 12 && !confirmed) {
    openConfirmModal({
      title: `Confirmar adição de ${toAdd} ${uc.memberPlural}?`,
      message: `Os turnos atuais exigem ${cap.totalDailyStaff} ${uc.memberPlural}/dia (total recomendado: ${cap.recommendedTotal}). Deseja adicionar ${toAdd} ${uc.memberPlural} agora?`,
      confirmLabel: `Adicionar ${toAdd} ${uc.memberPlural}`,
      onConfirm: () => completarEquipeRecomendada(true),
    });
    return;
  }
  for (let i = 0; i < toAdd; i++) {
    const n = employees.length + 1;
    const picked = pickLeastCoveredShift();
    employees.push({
      id: `E${Date.now()}_${n}_${i}`,
      name: `${uc.memberCapitalSingular} ${n}`,
      gender: "M",
      fixed_shift: picked?.name || null,
      work_regime: picked?.regime || "5x2",
      prev_sundays_streak: 0,
      prev_consecutive_days: 0,
      prev_last_shift_end_offset_min: null,
      absences: [],
      primary_role: normalizeRoleLabelClient(picked?.role_tag || ""),
      allowed_roles: [],
    });
  }
  markTeamDirty();
  syncWizard12x36Section();
  renderEmployees();
  showToast(`${toAdd} ${uc.memberCountUnit} adicionado(s) para atingir o mínimo recomendado da escala.`, "success");
}

async function salvarCadastroPosto(silentSuccessToast = false) {
  if (currentView === "wizard") {
    syncEmployeeContinuityFromState();
  }
  const res = await fetch(`/api/stations/${currentStationId}/config`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shifts, employees }),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    if (tratarErro402Vencimento(res, b)) return false;
    showToast(extractApiError(b, "Erro ao salvar cadastro."), "error");
    return false;
  }
  teamDirty = false;
  updateTeamDirtyUI();

  // Recarrega resumo de consistência da escala em curso após alteração na equipe
  const cfgRes = await fetch(`/api/stations/${currentStationId}/config`, noCache);
  if (cfgRes.ok) {
    const cfg = await cfgRes.json();
    if (Array.isArray(cfg.shifts)) {
      shifts = cfg.shifts.map(normalizeShiftObj);
      persistedShifts = shifts.map((s) => ({ ...s }));
    } else {
      persistedShifts = shifts.map((s) => ({ ...s }));
    }
    latestScheduleRoster = cfg.latest_schedule_roster || null;
  } else {
    persistedShifts = shifts.map((s) => ({ ...s }));
  }
  if (activeScheduleId) {
    await abrirEscalaSalva(activeScheduleId, false);
  }
  renderOverview();
  if (isAdminUser()) await carregarAdminDados();

  const errC = latestScheduleRoster?.consistency?.error_count || 0;
  if (errC > 0) {
    showToast(`Cadastro salvo! Atenção: a escala em curso agora possui ${errC} inconsistência(s) — revise em Escala & Mural.`, "warning");
  } else if (!silentSuccessToast) {
    showToast("Turnos, equipe e ausências salvos com sucesso!", "success");
  }
  return true;
}

/* ===================== MODAL DE AUSÊNCIAS ===================== */

function abrirModalAusencias(empIdx) {
  editingAbsenceEmpIdx = empIdx;
  const emp = employees[empIdx];
  document.getElementById("absEmpName").textContent = emp.name;
  const startIso = document.getElementById("startDate").value || toISODateLocal(new Date());
  document.getElementById("absStart").value = startIso;
  document.getElementById("absEnd").value = startIso;
  document.getElementById("absNote").value = "";
  renderModalAusencias();
  document.getElementById("absenceModal").classList.remove("hidden");
}

function fecharModalAusencias() {
  document.getElementById("absenceModal").classList.add("hidden");
  editingAbsenceEmpIdx = null;
  renderEmployees();
  renderWizardAbsences();
}

function renderModalAusencias() {
  const emp = employees[editingAbsenceEmpIdx];
  const labels = { ferias: "Férias", atestado: "Atestado", folga: "Folga Solicitada" };
  const list = emp.absences || [];
  document.getElementById("absList").innerHTML = !list.length
    ? `<p class="text-slate-400 text-center py-3">Nenhuma ausência cadastrada para este frentista.</p>`
    : list
        .map(
          (a, idx) => `
          <div class="flex items-center justify-between bg-slate-50 border border-slate-200 rounded-xl px-3 py-2">
            <span><strong>${labels[a.type] || a.type}:</strong> ${formatBR(a.start)} a ${formatBR(a.end)} ${a.note ? `<span class="text-slate-500">(${esc(a.note)})</span>` : ""}</span>
            <button type="button" onclick="employees[${editingAbsenceEmpIdx}].absences.splice(${idx},1); markTeamDirty(); renderModalAusencias();" class="text-red-600 font-bold text-base leading-none cursor-pointer">&times;</button>
          </div>
        `
        )
        .join("");
}

async function adicionarAusencia() {
  const start = document.getElementById("absStart").value;
  const end = document.getElementById("absEnd").value || start;
  const type = document.getElementById("absType").value;
  const note = document.getElementById("absNote").value.trim();
  if (!start) {
    showToast("Informe a data inicial da ausência.", "warning");
    return;
  }
  if (end < start) {
    showToast("A data final deve ser maior ou igual à inicial.", "warning");
    return;
  }
  const emp = employees[editingAbsenceEmpIdx];
  if (!emp) return;

  if (currentStationId && emp.id && !teamDirty) {
    const res = await fetch(`/api/stations/${currentStationId}/absences`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        employee_id: emp.id,
        start,
        end,
        type,
        note,
        apply_to_schedules: type === "atestado",
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(data.detail || "Não foi possível salvar a ausência (regra CLT).", "error", 5500);
      return;
    }
    await refreshStationConfigKeepView();
    renderModalAusencias();
    renderWizardAbsences();
    if (data.clt_warnings?.length) {
      showToast(`Salvo com alerta CLT: ${data.clt_warnings[0]}`, "warning", 5500);
    } else {
      showToast("Ausência registrada e salva no posto.", "success");
    }
    return;
  }

  if (type === "ferias" && diffCalendarDaysISO(start, end) < 5) {
    showToast("Pela CLT (Art. 134 §1º), nenhuma parcela de férias pode ter menos de 5 dias corridos.", "error", 5500);
    return;
  }
  emp.absences = emp.absences || [];
  emp.absences.push({ start, end, type, note });
  markTeamDirty();
  renderModalAusencias();
  showToast("Ausência adicionada. Lembre-se de salvar a equipe ou gerar a escala.", "info");
}

/* ===================== VIEW: FÉRIAS & ATESTADOS ===================== */

let currentAbsencesTab = "vacations";

function diffCalendarDaysISO(startIso, endIso) {
  if (!startIso || !endIso) return 0;
  const a = new Date(`${startIso}T12:00:00`);
  const b = new Date(`${endIso}T12:00:00`);
  return Math.round((b - a) / 86400000) + 1;
}

async function refreshStationConfigKeepView() {
  if (!currentStationId) return;
  const res = await fetch(`/api/stations/${currentStationId}/config`, noCache);
  if (!res.ok) return;
  const data = await res.json();
  const stInList = stations.find((s) => s.id === currentStationId);
  if (stInList && data.unit_type) {
    stInList.unit_type = data.unit_type;
    if ("parent_station_id" in data) stInList.parent_station_id = data.parent_station_id;
  }
  shifts = (data.shifts || []).map(normalizeShiftObj);
  persistedShifts = shifts.map((s) => ({ ...s }));
  employees = (data.employees || []).map((e) => ({
    ...e,
    work_regime: e.work_regime || "5x2",
    prev_last_shift_end_offset_min: e.prev_last_shift_end_offset_min ?? null,
    absences: e.absences || [],
    primary_role: normalizeRoleLabelClient(e.primary_role || ""),
    allowed_roles: normalizeAllowedRolesClient(e.allowed_roles || []),
  }));
  stationHistory = data.history || [];
  latestScheduleRoster = data.latest_schedule_roster || null;
  teamDirty = false;
  updateTeamDirtyUI();
  renderEmployees();
  renderOverview();
  if (activeScheduleId) {
    await abrirEscalaSalva(activeScheduleId, false);
  }
}

function switchAbsencesTab(tab) {
  currentAbsencesTab = ["medical", "requests"].includes(tab) ? tab : "vacations";
  const isVac = currentAbsencesTab === "vacations";
  const isReq = currentAbsencesTab === "requests";
  const vacTab = document.getElementById("absTab-vacations");
  const medTab = document.getElementById("absTab-medical");
  const reqTab = document.getElementById("absTab-requests");
  const vacPanel = document.getElementById("absPanel-vacations");
  const medPanel = document.getElementById("absPanel-medical");
  const reqPanel = document.getElementById("absPanel-requests");
  const tabOn = "px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-white text-slate-900 shadow-xs cursor-pointer";
  const tabOff = "px-3.5 py-1.5 rounded-lg text-xs font-semibold text-slate-600 hover:text-slate-900 cursor-pointer";
  if (reqTab) reqTab.className = isReq ? tabOn : tabOff;
  if (reqPanel) reqPanel.classList.toggle("hidden", !isReq);
  if (isReq) {
    if (vacTab) vacTab.className = tabOff;
    if (medTab) medTab.className = tabOff;
    if (vacPanel) vacPanel.classList.add("hidden");
    if (medPanel) medPanel.classList.add("hidden");
    carregarSolicitacoesEquipe();
    return;
  }

  if (vacTab) {
    vacTab.className = isVac
      ? "px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-white text-slate-900 shadow-xs cursor-pointer"
      : "px-3.5 py-1.5 rounded-lg text-xs font-semibold text-slate-600 hover:text-slate-900 cursor-pointer";
  }
  if (medTab) {
    medTab.className = currentAbsencesTab === "medical"
      ? "px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-white text-slate-900 shadow-xs cursor-pointer"
      : "px-3.5 py-1.5 rounded-lg text-xs font-semibold text-slate-600 hover:text-slate-900 cursor-pointer";
  }
  if (vacPanel) vacPanel.classList.toggle("hidden", !isVac);
  if (medPanel) medPanel.classList.toggle("hidden", isVac);
  renderAbsencesView();
}

async function refreshAbsencesFromServer() {
  if (!currentStationId) return;
  const res = await fetch(`/api/stations/${currentStationId}/config`, noCache);
  if (!res.ok) return;
  const data = await res.json();
  if (Array.isArray(data.employees)) {
    employees = data.employees.map((e) => ({ ...e, absences: e.absences || [] }));
  }
  stationHistory = data.history || stationHistory;
  latestScheduleRoster = data.latest_schedule_roster || latestScheduleRoster;
  if (currentView === "absences") renderAbsencesView();
}

function abrirFeriasParaFrentista(empId) {
  currentAbsencesTab = "vacations";
  navigateTo("absences");
  switchAbsencesTab("vacations");
  const sel = document.getElementById("vacEmpSelect");
  const flt = document.getElementById("vacFilterEmp");
  if (sel && employees.some((e) => e.id === empId)) sel.value = empId;
  if (flt && employees.some((e) => e.id === empId)) flt.value = empId;
  updateVacDurationPreview();
  renderVacationSummaryAndList();
}

function limparFiltroFerias() {
  const flt = document.getElementById("vacFilterEmp");
  if (flt) flt.value = "";
  renderVacationSummaryAndList();
}

function findHolidayProximityForVacation(startIso) {
  if (!startIso) return null;
  for (const hIso of selectedHolidays.keys()) {
    const entry = getHolidayEntry(hIso);
    const diff = diffCalendarDaysISO(startIso, hIso) - 1;
    if (diff >= 0 && diff <= 2) {
      return { date: hIso, name: entry?.name || "Feriado cadastrado", diff };
    }
  }
  return null;
}

function findOverlappingSchedules(startIso, endIso) {
  if (!startIso || !endIso) return [];
  return stationHistory.filter((h) => {
    const hEnd = addDaysISO(h.start_date, h.num_days - 1);
    return h.start_date <= endIso && hEnd >= startIso;
  });
}

function updateVacDurationPreview() {
  const start = document.getElementById("vacStart")?.value || "";
  const end = document.getElementById("vacEnd")?.value || start;
  const type = document.getElementById("vacType")?.value || "ferias";
  const empId = document.getElementById("vacEmpSelect")?.value || "";
  const hintEl = document.getElementById("vacDurationHint");
  const overlapEl = document.getElementById("vacOverlapAlert");
  if (!hintEl) return;

  if (!start || !end) {
    hintEl.innerHTML = "";
    if (overlapEl) overlapEl.innerHTML = "";
    return;
  }
  if (end < start) {
    hintEl.innerHTML = `<span class="text-red-700 font-semibold">Data final deve ser maior ou igual à data inicial.</span>`;
    return;
  }

  const days = diffCalendarDaysISO(start, end);
  const msgs = [];

  if (type === "ferias") {
    if (days < 5) {
      msgs.push(`<span class="text-red-700 font-semibold">CLT Art. 134 §1º: parcela de ${days} dia(s) inválida (mínimo 5 dias corridos).</span>`);
    } else {
      msgs.push(`<span class="text-teal-800 font-semibold">${days} dias corridos de férias</span>`);
    }
    const holHit = findHolidayProximityForVacation(start);
    if (holHit) {
      msgs.push(`<span class="text-red-700 font-semibold">CLT Art. 134 §3º: vedado iniciar férias nos 2 dias anteriores a feriado (${esc(holHit.name)} em ${formatBR(holHit.date)}).</span>`);
    }
    const emp = employees.find((e) => e.id === empId);
    if (emp) {
      const yr = start.slice(0, 4);
      const existing = (emp.absences || []).filter((a) => a.type === "ferias" && String(a.start || "").startsWith(yr));
      const newCount = existing.length + 1;
      const allDurs = [...existing.map((a) => diffCalendarDaysISO(a.start, a.end || a.start)), days];
      const totalD = allDurs.reduce((s, d) => s + d, 0);
      if (newCount > 3) {
        msgs.push(`<span class="text-amber-800 font-semibold">Atenção CLT Art. 134 §1º: esta seria a ${newCount}ª parcela em ${yr} (limite legal: 3 parcelas).</span>`);
      } else if (newCount >= 2 && !allDurs.some((d) => d >= 14)) {
        msgs.push(`<span class="text-amber-800 font-semibold">Atenção CLT Art. 134 §1º: ao parcelar, ao menos uma parcela deve ter &ge; 14 dias corridos.</span>`);
      }
      if (totalD > 30) {
        msgs.push(`<span class="text-amber-800 font-semibold">Total no ano chegaria a ${totalD} dias (acima de 30 dias — Art. 130 CLT).</span>`);
      }
    }
  } else {
    msgs.push(`<span class="text-slate-700 font-semibold">${days} dia(s) de folga solicitada</span>`);
  }

  hintEl.innerHTML = msgs.join("<br />");

  if (overlapEl) {
    const overlapping = findOverlappingSchedules(start, end);
    if (overlapping.length) {
      const h = overlapping[0];
      const hEnd = addDaysISO(h.start_date, h.num_days - 1);
      overlapEl.innerHTML = `
        <div class="rounded-xl border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <strong>Atenção:</strong> o período selecionado (${formatBR(start)} a ${formatBR(end)}) coincide com a escala já salva de <strong>${formatBR(h.start_date)} a ${formatBR(hEnd)}</strong>.
            <div class="text-[11px] text-amber-800 mt-0.5">Marque abaixo se deseja também atualizar a escala vigente (caso contrário, o auditor CLT sinalizará conflito até ajustar).</div>
          </div>
          <label class="inline-flex items-center gap-2 shrink-0 font-semibold cursor-pointer bg-white px-3 py-1.5 rounded-lg border border-amber-300">
            <input id="vacApplyOverlap" type="checkbox" checked class="accent-amber-600" />
            Aplicar na escala salva
          </label>
        </div>
      `;
    } else {
      overlapEl.innerHTML = "";
    }
  }
}

function renderAbsencesView() {
  const vacEmpSel = document.getElementById("vacEmpSelect");
  const vacFilter = document.getElementById("vacFilterEmp");
  const medEmpSel = document.getElementById("medEmpSelect");
  if (!vacEmpSel || !medEmpSel) return;

  const prevVacEmp = vacEmpSel.value;
  const prevFilter = vacFilter ? vacFilter.value : "";
  const prevMedEmp = medEmpSel.value;

  const empOptions = employees
    .map((e) => `<option value="${esc(e.id)}">${esc(e.name)} (${e.gender} • ${esc(e.fixed_shift || "Variável")})</option>`)
    .join("");
  vacEmpSel.innerHTML = empOptions || `<option value="">Nenhum frentista cadastrado</option>`;
  medEmpSel.innerHTML = empOptions || `<option value="">Nenhum frentista cadastrado</option>`;
  if (vacFilter) {
    vacFilter.innerHTML = `<option value="">Todos os frentistas</option>${employees.map((e) => `<option value="${esc(e.id)}">${esc(e.name)}</option>`).join("")}`;
    if (prevFilter && employees.some((e) => e.id === prevFilter)) vacFilter.value = prevFilter;
  }
  if (prevVacEmp && employees.some((e) => e.id === prevVacEmp)) vacEmpSel.value = prevVacEmp;
  if (prevMedEmp && employees.some((e) => e.id === prevMedEmp)) medEmpSel.value = prevMedEmp;

  const latest = getLatestScheduleMeta();
  const vacStartEl = document.getElementById("vacStart");
  const vacEndEl = document.getElementById("vacEnd");
  if (vacStartEl && !vacStartEl.value) {
    const defStart = latest ? latest.next_start_date : (document.getElementById("startDate")?.value || toISODateLocal(new Date()));
    vacStartEl.value = defStart;
    if (vacEndEl && !vacEndEl.value) vacEndEl.value = addDaysISO(defStart, 14);
  }
  const medStartEl = document.getElementById("medStart");
  const medEndEl = document.getElementById("medEnd");
  if (medStartEl && !medStartEl.value) {
    const todayIso = toISODateLocal(new Date());
    const defMed = latest && (todayIso < latest.start_date || todayIso > latest.end_date) ? latest.start_date : todayIso;
    medStartEl.value = defMed;
    if (medEndEl && !medEndEl.value) medEndEl.value = defMed;
  }

  vacEmpSel.onchange = updateVacDurationPreview;
  updateVacDurationPreview();
  renderVacationSummaryAndList();
  renderMedicalHistoryList();
  carregarSolicitacoesEquipe();
}

function renderVacationSummaryAndList() {
  const sumEl = document.getElementById("vacEmployeeSummary");
  const listEl = document.getElementById("vacScheduleList");
  const boardEl = document.getElementById("vacTimelineBoard");
  const filterBannerEl = document.getElementById("vacFilterBanner");
  const manualNoteEl = document.getElementById("vacManualScheduleNote");
  const yearSel = document.getElementById("vacYearSelect");
  const filterEmp = document.getElementById("vacFilterEmp")?.value || "";
  if (!sumEl || !listEl) return;

  if (!employees.length) {
    sumEl.innerHTML = `<div class="text-slate-400 text-center py-3">Nenhum frentista cadastrado.</div>`;
    listEl.innerHTML = `<div class="text-slate-400 text-center py-8">Cadastre a equipe primeiro em Equipe &amp; Turnos.</div>`;
    if (boardEl) boardEl.innerHTML = "";
    if (filterBannerEl) filterBannerEl.innerHTML = "";
    if (manualNoteEl) manualNoteEl.innerHTML = "";
    return;
  }

  const normType = (a) => String(a?.type || "").trim().toLowerCase();

  // Populate year selector with all years present in programmed vacations + current/next year
  const yearsSet = new Set();
  const baseYear = +(document.getElementById("vacStart")?.value?.slice(0, 4) || new Date().getFullYear());
  yearsSet.add(baseYear);
  yearsSet.add(baseYear + 1);
  for (const e of employees) {
    for (const a of e.absences || []) {
      const t = normType(a);
      if ((t === "ferias" || t === "folga") && a.start) {
        yearsSet.add(+String(a.start).slice(0, 4));
        if (a.end) yearsSet.add(+String(a.end).slice(0, 4));
      }
    }
  }
  const sortedYears = Array.from(yearsSet).filter((y) => !Number.isNaN(y) && y > 2000).sort((a, b) => a - b);
  let selectedYear = +(yearSel?.value || 0);
  if (!selectedYear || !sortedYears.includes(selectedYear)) {
    // Prefer first year that actually has a vacation, otherwise baseYear
    const yearWithVac = sortedYears.find((y) =>
      employees.some((e) => (e.absences || []).some((a) => normType(a) === "ferias" && String(a.start || "").startsWith(String(y))))
    );
    selectedYear = yearWithVac || baseYear;
  }
  if (yearSel) {
    yearSel.innerHTML = sortedYears.map((y) => `<option value="${y}" ${y === selectedYear ? "selected" : ""}>${y}</option>`).join("");
  }

  if (filterBannerEl) {
    if (filterEmp) {
      const fEmpObj = employees.find((e) => e.id === filterEmp);
      filterBannerEl.innerHTML = `
        <div class="flex items-center justify-between gap-2 px-3 py-1.5 rounded-lg bg-teal-50 border border-teal-200 text-xs text-teal-900">
          <span>Filtrando calendário por: <strong>${esc(fEmpObj?.name || filterEmp)}</strong></span>
          <button type="button" onclick="limparFiltroFerias()" class="font-bold text-teal-800 hover:underline cursor-pointer">Mostrar todos</button>
        </div>
      `;
    } else {
      filterBannerEl.innerHTML = "";
    }
  }

  sumEl.innerHTML = employees
    .map((e) => {
      const vacs = (e.absences || []).filter((a) => normType(a) === "ferias");
      const totalDays = vacs.reduce((acc, a) => acc + diffCalendarDaysISO(a.start, a.end || a.start), 0);
      const count = vacs.length;
      const has14 = vacs.some((a) => diffCalendarDaysISO(a.start, a.end || a.start) >= 14);
      const statusPill =
        count === 0
          ? `<span class="text-[10px] px-2 py-0.5 rounded-full bg-slate-100 text-slate-600">Sem férias</span>`
          : count > 3 || totalDays > 30 || (count >= 2 && !has14)
            ? `<span class="text-[10px] px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 font-semibold">${count} parc. • ${totalDays}d (revisar CLT)</span>`
            : `<span class="text-[10px] px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 font-semibold">${count} parc. • ${totalDays}/30d</span>`;
      return `
        <div class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-slate-50 border border-slate-200/80">
          <span class="font-medium text-slate-800 truncate">${esc(e.name)}</span>
          ${statusPill}
        </div>
      `;
    })
    .join("");

  // Visual 12-month vacation board (Quadro Anual de Férias)
  if (boardEl) {
    const months = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"];
    const visibleEmps = filterEmp ? employees.filter((e) => e.id === filterEmp) : employees;
    const rowsHtml = visibleEmps
      .map((e) => {
        const empItems = (e.absences || []).filter((a) => {
          const t = normType(a);
          return t === "ferias" || t === "folga";
        });
        const cells = months
          .map((_, mIdx) => {
            const mStr = String(mIdx + 1).padStart(2, "0");
            const mStart = `${selectedYear}-${mStr}-01`;
            const lastD = new Date(selectedYear, mIdx + 1, 0).getDate();
            const mEnd = `${selectedYear}-${mStr}-${String(lastD).padStart(2, "0")}`;
            let feriasDays = 0;
            let folgaDays = 0;
            const tips = [];
            for (const a of empItems) {
              const aStart = a.start;
              const aEnd = a.end || a.start;
              if (!aStart || aEnd < mStart || aStart > mEnd) continue;
              const cStart = aStart > mStart ? aStart : mStart;
              const cEnd = aEnd < mEnd ? aEnd : mEnd;
              const d = diffCalendarDaysISO(cStart, cEnd);
              if (normType(a) === "ferias") {
                feriasDays += d;
                tips.push(`Férias: ${formatBR(aStart)} a ${formatBR(aEnd)}`);
              } else {
                folgaDays += d;
                tips.push(`Folga: ${formatBR(aStart)} a ${formatBR(aEnd)}`);
              }
            }
            if (feriasDays > 0) {
              return `<td class="p-1 text-center border-l border-slate-100" title="${esc(tips.join(" | "))}"><span class="inline-block w-full px-1 py-0.5 rounded bg-blue-600 text-white font-bold text-[10px]">${feriasDays}d</span></td>`;
            }
            if (folgaDays > 0) {
              return `<td class="p-1 text-center border-l border-slate-100" title="${esc(tips.join(" | "))}"><span class="inline-block w-full px-1 py-0.5 rounded bg-amber-200 text-amber-950 font-bold text-[10px]">${folgaDays}f</span></td>`;
            }
            return `<td class="p-1 text-center border-l border-slate-100 text-slate-300">&middot;</td>`;
          })
          .join("");
        return `
          <tr class="border-t border-slate-100 hover:bg-slate-50/70">
            <td class="py-1.5 pr-2 pl-2 font-semibold text-slate-800 whitespace-nowrap">${esc(e.name)}</td>
            ${cells}
          </tr>
        `;
      })
      .join("");

    boardEl.innerHTML = `
      <div class="rounded-xl border border-slate-200 overflow-hidden bg-white">
        <table class="w-full text-[11px] border-collapse">
          <thead>
            <tr class="bg-slate-100 text-slate-600">
              <th class="py-1.5 px-2 text-left font-bold">Frentista (${selectedYear})</th>
              ${months.map((m) => `<th class="py-1.5 px-1 text-center font-bold border-l border-slate-200/70">${m}</th>`).join("")}
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    `;
  }

  const items = [];
  for (const e of employees) {
    if (filterEmp && e.id !== filterEmp) continue;
    for (const a of e.absences || []) {
      const t = normType(a);
      if (t === "ferias" || t === "folga") {
        items.push({ empId: e.id, empName: e.name, ...a, type: t, end: a.end || a.start });
      }
    }
  }
  items.sort((a, b) => a.start.localeCompare(b.start));

  if (!items.length) {
    listEl.innerHTML = `<div class="rounded-xl border border-dashed border-slate-300 p-6 text-center text-slate-500">Nenhuma férias ou folga futura programada${filterEmp ? " para este frentista" : ""}.<br /><span class="text-[11px] text-slate-400">Use o formulário ao lado para agendar férias (inclusive parceladas em até 3 períodos CLT).</span></div>`;
  } else {
    const latest = getLatestScheduleMeta();
    listEl.innerHTML = items
      .map((it) => {
        const days = diffCalendarDaysISO(it.start, it.end);
        const isFerias = it.type === "ferias";
        const badge = isFerias
          ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-blue-100 text-blue-800">FÉRIAS (${days}d)</span>`
          : `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 text-amber-900">FOLGA SOLIC. (${days}d)</span>`;
        const timingTag =
          latest && it.end < latest.start_date
            ? `<span class="text-[10px] text-slate-400">Passado</span>`
            : latest && it.start <= latest.end_date && it.end >= latest.start_date
              ? `<span class="text-[10px] font-semibold text-amber-700">Escala vigente</span>`
              : `<span class="text-[10px] font-semibold text-teal-700">Próxima(s) escala(s)</span>`;
        return `
          <div class="flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl border border-slate-200 bg-slate-50/70 hover:bg-slate-50">
            <div class="space-y-0.5 min-w-0">
              <div class="flex flex-wrap items-center gap-1.5">
                <strong class="text-slate-900">${esc(it.empName)}</strong>
                ${badge}
                ${timingTag}
              </div>
              <div class="text-slate-600">${formatBR(it.start)} a ${formatBR(it.end)} ${it.note ? `• <span class="text-slate-500">${esc(it.note)}</span>` : ""}</div>
            </div>
            <button type="button" data-click-action="remove-absence" data-emp-id="${esc(it.empId)}" data-start="${esc(it.start)}" data-end="${esc(it.end)}" data-type="${esc(it.type)}"
              class="text-xs font-semibold text-red-600 hover:text-red-800 px-2.5 py-1 rounded-lg hover:bg-red-50 cursor-pointer shrink-0">
              Remover
            </button>
          </div>
        `;
      })
      .join("");
  }

  // Detect any manual FÉRIAS cells in active schedule that aren't registered in employees.absences
  if (manualNoteEl) {
    const manualOnly = [];
    if (lastResult?.days?.length) {
      for (const e of employees) {
        if (filterEmp && e.id !== filterEmp) continue;
        const regDates = new Set();
        for (const a of e.absences || []) {
          if (normType(a) !== "ferias") continue;
          let cur = a.start;
          const end = a.end || a.start;
          let guard = 0;
          while (cur && cur <= end && guard++ < 120) {
            regDates.add(cur);
            cur = addDaysISO(cur, 1);
          }
        }
        const extraDays = lastResult.days.filter((d) => d.assignments?.[e.id] === "FÉRIAS" && !regDates.has(d.date));
        if (extraDays.length) {
          manualOnly.push(`${e.name} (${extraDays.length} dia(s): ${extraDays[0].date_br} a ${extraDays[extraDays.length - 1].date_br})`);
        }
      }
    }
    manualNoteEl.innerHTML = manualOnly.length
      ? `<div class="rounded-xl border border-blue-200 bg-blue-50/70 p-3 text-[11px] text-blue-950">
          <strong>Observação:</strong> a escala vigente também possui dias marcados manualmente como <code>FÉRIAS</code> diretamente no mural para: ${esc(manualOnly.join("; "))}. Para que constem no histórico anual e nas próximas escalas, registre o período no formulário ao lado.
        </div>`
      : "";
  }
}

function renderMedicalHistoryList() {
  const listEl = document.getElementById("medHistoryList");
  if (!listEl) return;

  const items = [];
  for (const e of employees) {
    for (const a of e.absences || []) {
      if (a.type === "atestado") {
        items.push({ empId: e.id, empName: e.name, ...a, end: a.end || a.start });
      }
    }
  }
  items.sort((a, b) => b.start.localeCompare(a.start));

  if (!items.length) {
    listEl.innerHTML = `<div class="rounded-xl border border-dashed border-slate-300 p-8 text-center text-slate-500">Nenhum atestado médico registrado neste posto ainda.</div>`;
    return;
  }

  listEl.innerHTML = items
    .map((it) => {
      const days = diffCalendarDaysISO(it.start, it.end);
      return `
        <div class="flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl border border-red-200/80 bg-red-50/40">
          <div class="space-y-0.5 min-w-0">
            <div class="flex flex-wrap items-center gap-1.5">
              <strong class="text-slate-900">${esc(it.empName)}</strong>
              <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-red-100 text-red-800">ATESTADO (${days}d)</span>
            </div>
            <div class="text-slate-600">${formatBR(it.start)} a ${formatBR(it.end)} ${it.note ? `• <span class="text-slate-500">${esc(it.note)}</span>` : ""}</div>
          </div>
          <button type="button" data-click-action="remove-absence" data-emp-id="${esc(it.empId)}" data-start="${esc(it.start)}" data-end="${esc(it.end)}" data-type="atestado" data-emp-name="${esc(it.empName)}"
            class="text-xs font-semibold text-red-600 hover:text-red-800 px-2.5 py-1 rounded-lg hover:bg-red-100/70 cursor-pointer shrink-0">
            Remover
          </button>
        </div>
      `;
    })
    .join("");
}

async function salvarFeriasOuFolga() {
  const empId = document.getElementById("vacEmpSelect")?.value;
  const type = document.getElementById("vacType")?.value || "ferias";
  const start = document.getElementById("vacStart")?.value;
  const end = document.getElementById("vacEnd")?.value || start;
  const note = (document.getElementById("vacNote")?.value || "").trim();
  const applyOverlap = !!document.getElementById("vacApplyOverlap")?.checked;

  if (!empId) {
    showToast("Selecione um frentista.", "warning");
    return;
  }
  if (!start || !end || end < start) {
    showToast("Informe um período válido (data final >= inicial).", "warning");
    return;
  }

  const res = await fetch(`/api/stations/${currentStationId}/absences`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      employee_id: empId,
      start,
      end,
      type,
      note,
      apply_to_schedules: applyOverlap,
    }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(data.detail || "Não foi possível salvar programação (verifique regras CLT).", "error", 6000);
    return;
  }

  document.getElementById("vacNote").value = "";
  // Atualiza estado local imediatamente a partir da resposta da API e garante visibilidade no quadro
  if (Array.isArray(data.employee_absences)) {
    const targetEmp = employees.find((e) => e.id === empId);
    if (targetEmp) targetEmp.absences = data.employee_absences;
  }
  const fltEl = document.getElementById("vacFilterEmp");
  if (fltEl && fltEl.value && fltEl.value !== empId) {
    fltEl.value = "";
  }
  const yrEl = document.getElementById("vacYearSelect");
  if (yrEl && start) {
    const savedYr = start.slice(0, 4);
    if (Array.from(yrEl.options).some((o) => o.value === savedYr)) yrEl.value = savedYr;
  }
  renderAbsencesView();
  await refreshStationConfigKeepView();
  renderAbsencesView();

  if (data.clt_warnings?.length) {
    showToast(`Programação salva com alerta CLT: ${data.clt_warnings[0]}`, "warning", 6000);
  } else {
    showToast(`${type === "ferias" ? "Férias programadas" : "Folga solicitada salva"} com sucesso.`, "success");
  }
}

async function lancarAtestadoMedico() {
  const empId = document.getElementById("medEmpSelect")?.value;
  const start = document.getElementById("medStart")?.value;
  const end = document.getElementById("medEnd")?.value || start;
  const note = (document.getElementById("medNote")?.value || "").trim();
  const applyToSchedules = !!document.getElementById("medApplyToSchedule")?.checked;

  if (!empId) {
    showToast("Selecione o frentista.", "warning");
    return;
  }
  if (!start || !end || end < start) {
    showToast("Informe um período válido para o atestado.", "warning");
    return;
  }

  const res = await fetch(`/api/stations/${currentStationId}/absences`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      employee_id: empId,
      start,
      end,
      type: "atestado",
      note,
      apply_to_schedules: applyToSchedules,
    }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(data.detail || "Erro ao registrar atestado.", "error");
    return;
  }

  document.getElementById("medNote").value = "";
  await refreshStationConfigKeepView();
  renderAbsencesView();

  const bannerEl = document.getElementById("medLastActionBanner");
  const updated = data.updated_schedules || [];
  const pubs = data.skipped_published_schedules || [];
  const empLabel = employees.find((e) => e.id === empId)?.name || empId;
  if (bannerEl && pubs.length) {
    bannerEl.innerHTML = `
      <div class="rounded-2xl border border-amber-300 bg-amber-50 text-amber-950 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div class="space-y-1 text-xs">
          <div class="font-bold text-sm">Atestado registrado — a escala publicada precisa ser retificada</div>
          <div>A escala de ${esc(formatBR(pubs[0].start_date))} a ${esc(formatBR(pubs[0].end_date))} está publicada. O reparo mínimo ajusta só o necessário e mostra quem precisa ser avisado.</div>
        </div>
        <button type="button" id="btnMedRepairPublished" class="bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold px-4 py-2 rounded-xl cursor-pointer shrink-0">Reparar escala publicada &rarr;</button>
      </div>`;
    document.getElementById("btnMedRepairPublished").onclick = () => tratarAusenciaEmEscalaPublicada(data, empLabel, start, end, "Atestado");
  } else if (bannerEl) {
    if (updated.length) {
      const sc = updated[0];
      const uncov = sc.uncovered_days || [];
      bannerEl.innerHTML = `
        <div class="rounded-2xl border ${uncov.length ? "border-red-300 bg-red-50 text-red-950" : "border-emerald-300 bg-emerald-50 text-emerald-950"} p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div class="space-y-1 text-xs">
            <div class="font-bold text-sm">Atestado aplicado na escala vigente (${sc.days_updated} dia(s) atualizado(s))</div>
            ${
              uncov.length
                ? `<div><strong>${uncov.length} turno(s) ficaram abaixo do mínimo:</strong> ${uncov.map((u) => `${esc(u.date_br)} (${esc(u.shift)})`).join(", ")}. Abra o mural e clique na célula para cobrir respeitando CLT.</div>`
                : `<div>Cobertura mínima e regras CLT preservadas na escala vigente.</div>`
            }
          </div>
          <button type="button" onclick="abrirEscalaSalva(${sc.schedule_id}, true)" class="bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold px-4 py-2 rounded-xl cursor-pointer shrink-0">
            Abrir Escala &amp; Cobrir Furos &rarr;
          </button>
        </div>
      `;
    } else {
      bannerEl.innerHTML = `
        <div class="rounded-2xl border border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-700">
          Atestado registrado no histórico (${formatBR(start)} a ${formatBR(end)}). Nenhuma escala salva cobria essas datas — se invadir um período futuro, será respeitado automaticamente ao gerar a próxima escala.
        </div>
      `;
    }
  }
  showToast("Atestado médico registrado com sucesso.", "success");
}

async function removerAusenciaPersistida(empId, start, end, type, empName) {
  const displayName = empName || employees.find((e) => e.id === empId)?.name || empId;
  if (!confirm(`Remover este registro (${formatBR(start)} a ${formatBR(end)}) de ${displayName}?`)) return;
  const res = await fetch(`/api/stations/${currentStationId}/absences`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ employee_id: empId, start, end, type }),
  });
  if (!res.ok) {
    showToast("Erro ao remover ausência.", "error");
    return;
  }
  const data = await res.json().catch(() => ({}));
  if (Array.isArray(data.employee_absences)) {
    const targetEmp = employees.find((e) => e.id === empId);
    if (targetEmp) targetEmp.absences = data.employee_absences;
  }
  renderAbsencesView();
  await refreshStationConfigKeepView();
  renderAbsencesView();
  showToast("Registro removido.", "info");
}

function abrirModalAtestadoRapido() {
  if (!employees.length || !lastResult || !activeScheduleId) {
    showToast("Abra uma escala salva para lançar um atestado rápido.", "warning");
    return;
  }
  const days = lastResult.days || [];
  const todayIso = toISODateLocal(new Date());
  const firstIso = days[0]?.date || todayIso;
  const lastIso = days[days.length - 1]?.date || todayIso;
  const defIso = todayIso >= firstIso && todayIso <= lastIso ? todayIso : firstIso;

  openGenericModal({
    title: "Lançar Atestado na Escala Vigente",
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <p class="text-slate-500">Substitui os dias escalados por <strong>ATESTADO</strong>, recalcula a auditoria CLT e indica na hora quais turnos precisam de cobertura.</p>
        <div>
          <label class="block font-semibold text-slate-700 mb-1">Frentista</label>
          <select id="qMedEmp" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white outline-none focus:border-teal-600">
            ${employees.map((e) => `<option value="${esc(e.id)}">${esc(e.name)} (${e.gender} • ${esc(e.fixed_shift || "Variável")})</option>`).join("")}
          </select>
        </div>
        <div class="grid grid-cols-2 gap-2.5">
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Início</label>
            <input id="qMedStart" type="date" value="${defIso}" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
          </div>
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Fim</label>
            <input id="qMedEnd" type="date" value="${defIso}" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
          </div>
        </div>
        <div>
          <label class="block font-semibold text-slate-700 mb-1">Observação (opcional)</label>
          <input id="qMedNote" placeholder="Ex.: Atestado 2 dias" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaveQuickMed" class="px-4 py-2 rounded-lg text-xs font-semibold bg-red-700 hover:bg-red-800 text-white cursor-pointer">Aplicar Atestado</button>
    `,
  });

  document.getElementById("btnSaveQuickMed").onclick = async () => {
    const empId = document.getElementById("qMedEmp").value;
    const start = document.getElementById("qMedStart").value;
    const end = document.getElementById("qMedEnd").value || start;
    const note = document.getElementById("qMedNote").value.trim();
    if (!start || end < start) {
      showToast("Informe um período válido.", "warning");
      return;
    }
    const res = await fetch(`/api/stations/${currentStationId}/absences`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        employee_id: empId,
        start,
        end,
        type: "atestado",
        note,
        apply_to_schedules: true,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(data.detail || "Erro ao aplicar atestado.", "error");
      return;
    }
    closeGenericModal();
    await refreshStationConfigKeepView();
    const empName = employees.find((e) => e.id === empId)?.name || empId;
    if (await tratarAusenciaEmEscalaPublicada(data, empName, start, end, "Atestado")) return;
    const sc = (data.updated_schedules || []).find((u) => u.schedule_id === activeScheduleId) || data.updated_schedules?.[0];
    const uncov = sc?.uncovered_days || [];
    if (uncov.length) {
      consistencyPanelOpen = true;
      renderResult(lastResult);
      showToast(`Atestado aplicado! ${uncov.length} turno(s) abaixo do mínimo — clique na célula do mural para cobrir.`, "warning", 6500);
    } else {
      showToast("Atestado aplicado na escala vigente e validado na CLT.", "success");
    }
  };
}

/* ===================== VIEW: HISTÓRICO ===================== */

function renderHistoryTable() {
  const el = document.getElementById("historyTableWrap");
  if (!stationHistory.length) {
    el.innerHTML = `<div class="p-8 text-center text-sm text-slate-400">Nenhuma escala salva para este posto ainda.</div>`;
    return;
  }
  const canEdit = canEditCurrent();
  el.innerHTML = `
    <table class="w-full text-xs">
      <thead>
        <tr class="text-left text-slate-500 border-b border-slate-200">
          <th class="py-2.5 px-3 font-bold">Período</th>
          <th class="py-2.5 px-3 font-bold">Duração</th>
          <th class="py-2.5 px-3 font-bold">Gerada por</th>
          <th class="py-2.5 px-3 font-bold">Data de criação</th>
          <th class="py-2.5 px-3 text-right font-bold">Ações</th>
        </tr>
      </thead>
      <tbody>
        ${stationHistory
          .map((h) => {
            const endISO = addDaysISO(h.start_date, h.num_days - 1);
            const nextISO = addDaysISO(h.start_date, h.num_days);
            const isActive = h.id === activeScheduleId;
            const isPub = h.status === "published";
            return `
              <tr class="border-b border-slate-100 hover:bg-slate-50">
                <td class="py-3 px-3 font-bold text-slate-900 whitespace-nowrap">
                  ${formatBR(h.start_date)} a ${formatBR(endISO)}
                  ${isActive ? `<span class="ml-1.5 px-2 py-0.5 rounded-full bg-teal-100 text-teal-800 text-[10px] font-bold">Aberta</span>` : ""}
                  ${isPub ? `<span class="ml-1 px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-900 border border-emerald-200 text-[10px] font-bold">Publicada</span>` : `<span class="ml-1 px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 text-[10px] font-semibold">Rascunho</span>`}
                </td>
                <td class="py-3 px-3">${h.num_days} dias</td>
                <td class="py-3 px-3">${esc(h.created_by)}</td>
                <td class="py-3 px-3 text-slate-500 whitespace-nowrap">${esc(formatDateTimeBR(h.created_at))}</td>
                <td class="py-3 px-3 text-right whitespace-nowrap space-x-1.5">
                  <button onclick="abrirEscalaSalva(${h.id}, true)" class="px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 text-white font-semibold cursor-pointer">Abrir Mural</button>
                  ${canEdit ? `<button onclick="abrirWizardNovaEscala('continue', '${nextISO}')" class="px-2.5 py-1 rounded-lg bg-teal-50 hover:bg-teal-100 text-teal-800 border border-teal-200 font-semibold cursor-pointer">Continuar (${formatBR(nextISO)})</button>` : ""}
                  ${canEdit ? `<button onclick="confirmarExcluirEscala(${h.id}, '${formatBR(h.start_date)}')" class="px-2.5 py-1 rounded-lg bg-red-50 hover:bg-red-100 text-red-700 font-semibold cursor-pointer">Excluir</button>` : ""}
                </td>
              </tr>
            `;
          })
          .join("")}
      </tbody>
    </table>
  `;
}

function confirmarExcluirEscala(id, startLabel) {
  openConfirmModal({
    title: "Excluir Escala do Histórico",
    message: `Deseja remover permanentemente a escala iniciada em ${startLabel}? Esta ação não pode ser desfeita.`,
    confirmLabel: "Excluir Escala",
    danger: true,
    onConfirm: async () => {
      const res = await fetch(`/api/schedules/${id}`, { method: "DELETE" });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        showToast(extractApiError(b, "Erro ao excluir escala."), "error");
        return;
      }
      const cfg = await (await fetch(`/api/stations/${currentStationId}/config`, noCache)).json();
      stationHistory = cfg.history || [];
      latestScheduleRoster = cfg.latest_schedule_roster || null;
      document.getElementById("navHistoryCount").textContent = stationHistory.length;
      if (activeScheduleId === id) {
        activeScheduleId = stationHistory[0]?.id || null;
        if (activeScheduleId) await abrirEscalaSalva(activeScheduleId, false);
        else {
          lastResult = null;
          manualEditMode = false;
          document.getElementById("resultSection").classList.add("hidden");
          document.getElementById("scheduleEmptyState").classList.remove("hidden");
          document.getElementById("btnExport").disabled = true;
          document.getElementById("btnPrint").disabled = true;
          document.getElementById("btnToggleManualEdit").disabled = true;
          renderScheduleEmptyCta();
        }
      }
      renderSchedulePicker();
      renderHistoryTable();
      renderOverview();
      renderNextActionBar();
      showToast("Escala removida do histórico.", "success");
    },
  });
}

/* ===================== VIEW: ADMINISTRAÇÃO ===================== */

function onNewUserRoleChange() {
  const role = document.getElementById("newUserRole")?.value;
  const wrap = document.getElementById("newUserStationsWrap");
  if (!wrap) return;
  const isAdm = role === "admin";
  wrap.classList.toggle("opacity-50", isAdm);
  wrap.classList.toggle("pointer-events-none", isAdm);
  if (isAdm) {
    const allCb = document.getElementById("newUserAllStations");
    if (allCb) allCb.checked = true;
    toggleNewUserAllStations();
  }
}

function toggleNewUserAllStations() {
  const allChecked = !!document.getElementById("newUserAllStations")?.checked;
  const box = document.getElementById("newUserStationsBox");
  if (!box) return;
  box.querySelectorAll("input[type='checkbox']").forEach((cb) => {
    cb.disabled = allChecked;
    if (allChecked) cb.checked = false;
  });
}

function onNewUserStationCheckboxChange() {
  const allCb = document.getElementById("newUserAllStations");
  const box = document.getElementById("newUserStationsBox");
  if (!allCb || !box) return;
  const anyChecked = Array.from(box.querySelectorAll("input[type='checkbox']")).some((cb) => cb.checked);
  if (anyChecked && allCb.checked) {
    allCb.checked = false;
    toggleNewUserAllStations();
  }
}

function getSelectedNewUserStationIds() {
  const role = document.getElementById("newUserRole")?.value;
  if (role === "admin") return [];
  const allChecked = !!document.getElementById("newUserAllStations")?.checked;
  if (allChecked) return [];
  const box = document.getElementById("newUserStationsBox");
  if (!box) return [];
  return Array.from(box.querySelectorAll("input[type='checkbox']:checked")).map((cb) => +cb.value);
}

async function selecionarPostoEInicio(stationId) {
  if (isSuperadminUser()) {
    navigateTo("superadmin");
    return;
  }
  const sel = document.getElementById("stationSelect");
  sel.value = String(stationId);
  currentView = "overview";
  await trocarPosto();
}

async function carregarAdminDados(options = {}) {
  if (!isAdminUser()) return;
  const skipBillingFetch = !!options.skipBillingFetch;
  const [stRes, uRes] = await Promise.all([fetch("/api/stations", noCache), fetch("/api/users", noCache)]);
  if (stRes.ok) stations = await stRes.json();
  if (uRes.ok) adminUsers = await uRes.json();
  if (!skipBillingFetch) {
    carregarBillingStatus();
  }

  if (currentUser?.organization) {
    _updateAdminStationQuotaBadge(stations.length, currentUser.organization.max_stations);
  }

  const billingBadge = (st) => {
    const map = {
      active: { cls: "bg-emerald-100 text-emerald-900 border-emerald-200", label: "Pagante Ativo" },
      trial: { cls: "bg-slate-100 text-slate-700 border-slate-200", label: "Trial" },
      past_due: { cls: "bg-amber-100 text-amber-900 border-amber-200", label: "Inadimplente" },
      suspended: { cls: "bg-red-100 text-red-900 border-red-200", label: "Suspenso" },
    };
    const m = map[st] || map.trial;
    return `<span class="inline-flex items-center px-2 py-0.5 rounded-full border text-[10px] font-bold ${m.cls}">${m.label}</span>`;
  };

  const stationById = new Map(stations.map((s) => [s.id, s]));
  const parentSelect = document.getElementById("newStationParentId");
  if (parentSelect) {
    const prevParent = parentSelect.value;
    parentSelect.innerHTML =
      `<option value="">Sem vínculo (unidade independente)</option>` +
      stations.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
    if (prevParent && stations.some((s) => String(s.id) === prevParent)) {
      parentSelect.value = prevParent;
    }
  }
  syncNewStationUnitTypeUI();

  document.getElementById("adminStationsList").innerHTML = stations
    .map((s) => {
      const unitType = s.unit_type || "posto_pista";
      const memberUnit = unitType === "posto_pista" ? "frentista(s)" : "colaborador(es)";
      const parentSt = s.parent_station_id ? stationById.get(s.parent_station_id) : null;
      const unitBadgeHtml =
        unitType !== "posto_pista"
          ? `<span class="inline-flex items-center px-2 py-0.5 rounded-full border text-[10px] font-bold bg-indigo-50 text-indigo-900 border-indigo-200">${esc(UNIT_TYPE_LABELS[unitType] || unitType)}</span>`
          : "";
      const linkedLineHtml = parentSt
        ? ` • Vinculada a ${esc(parentSt.name)}`
        : "";
      return `
      <div class="flex flex-wrap items-center justify-between gap-2 bg-slate-50 px-3.5 py-3 rounded-xl border border-slate-200">
        <div>
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="text-sm font-bold text-slate-900">${esc(s.name)} ${s.code ? `<span class="text-xs font-medium text-slate-500">(${esc(s.code)})</span>` : ""}</span>
            ${unitBadgeHtml}
            ${billingBadge(s.billing_status)}
            ${s.billing_status === "active" && s.integration_auto_send ? `<span class="px-1.5 py-0.5 rounded bg-teal-100 text-teal-900 text-[10px] font-bold">Auto-Envio ON</span>` : ""}
          </div>
          <div class="text-[11px] text-slate-500 mt-0.5">${s.emp_count ?? 0} ${memberUnit} • ${s.schedule_count ?? 0} escala(s) salva(s)${linkedLineHtml}</div>
        </div>
        <div class="flex flex-wrap items-center gap-2 shrink-0 text-xs">
          <button onclick="selecionarPostoEInicio(${s.id})" class="px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 text-white font-semibold cursor-pointer">Abrir</button>
          <button onclick="abrirModalIntegracoesPosto(${s.id})" class="px-2.5 py-1 rounded-lg bg-teal-50 hover:bg-teal-100 border border-teal-200 text-teal-900 font-semibold cursor-pointer">Integrações &amp; Plano</button>
          <button onclick="abrirModalEditarPosto(${s.id})" class="text-teal-700 hover:underline font-semibold cursor-pointer">Editar</button>
          <button onclick="confirmarExcluirPosto(${s.id})" class="text-red-600 hover:underline font-semibold cursor-pointer">Excluir</button>
        </div>
      </div>
    `;
    })
    .join("");

  const stBox = document.getElementById("newUserStationsBox");
  if (stBox) {
    stBox.innerHTML = stations
      .map(
        (s) => `
        <label class="inline-flex items-center gap-1.5 px-2 py-1 rounded-md border border-slate-200 bg-slate-50/70 hover:bg-slate-100 cursor-pointer truncate">
          <input type="checkbox" value="${s.id}" onchange="onNewUserStationCheckboxChange()" class="accent-teal-700 shrink-0" />
          <span class="truncate">${esc(s.name)}</span>
        </label>
      `
      )
      .join("");
  }
  toggleNewUserAllStations();
  onNewUserRoleChange();

  const roleBadge = {
    superadmin: "bg-amber-600 text-white",
    admin: "bg-slate-900 text-white",
    gerente: "bg-teal-100 text-teal-900",
    usuario: "bg-slate-200 text-slate-700",
  };

  document.getElementById("adminUsersList").innerHTML = adminUsers
    .map((u) => {
      const sNames = u.station_names || [];
      const isOrgAdmin = u.role === "admin" || u.role === "superadmin";
      const stationBadgesHtml =
        isOrgAdmin || !sNames.length
          ? `<span class="inline-block px-2 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px] font-medium">${isOrgAdmin ? "Acesso a todos os postos da organização" : "Nenhum posto vinculado"}</span>`
          : sNames
              .map((sn) => `<span class="inline-block px-2 py-0.5 rounded bg-teal-50 border border-teal-200 text-teal-900 text-[10px] font-semibold">${esc(sn)}</span>`)
              .join(" ");
      const canManageTarget = u.role !== "superadmin" || isSuperadminUser();
      return `
      <div class="flex flex-wrap items-center justify-between gap-2 bg-slate-50 px-3.5 py-2.5 rounded-xl border border-slate-200 text-xs">
        <div class="min-w-0 space-y-1">
          <div>
            <span class="font-bold text-slate-900">${esc(u.username)}</span>
            ${u.email ? `<span class="ml-1 text-[11px] text-slate-500">(${esc(u.email)})</span>` : ""}
            <span class="ml-1.5 px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${roleBadge[u.role] || roleBadge.usuario}">${esc(u.role)}</span>
          </div>
          <div class="flex flex-wrap gap-1">${stationBadgesHtml}</div>
        </div>
        <div class="flex items-center gap-2.5 shrink-0">
          ${!isOrgAdmin ? `<button onclick="abrirModalEditarPostosUsuario(${u.id})" class="text-slate-700 hover:text-slate-950 hover:underline font-semibold cursor-pointer">Editar Postos</button>` : ""}
          ${canManageTarget ? `<button onclick="abrirModalResetSenha(${u.id})" class="text-teal-700 hover:underline font-semibold cursor-pointer">Resetar Senha</button>` : ""}
          ${u.id !== currentUser.id && canManageTarget ? `<button onclick="confirmarExcluirUsuario(${u.id})" class="text-red-600 hover:underline font-semibold cursor-pointer">Excluir</button>` : ""}
        </div>
      </div>
    `;
    })
    .join("");
}

function syncNewStationUnitTypeUI() {
  const typeEl = document.getElementById("newStationUnitType");
  const parentWrap = document.getElementById("newStationParentWrap");
  const parentEl = document.getElementById("newStationParentId");
  const nameEl = document.getElementById("newStationName");
  const val = typeEl?.value || "posto_pista";
  const showParent = val === "conveniencia" || val === "comercio";
  if (parentWrap) parentWrap.classList.toggle("hidden", !showParent);
  if (!showParent && parentEl) parentEl.value = "";
  if (nameEl) {
    nameEl.placeholder =
      val === "conveniencia"
        ? "Nome da Loja (ex: Conveniência Matriz)"
        : val === "comercio"
          ? "Nome da Unidade (ex: Loja Centro)"
          : "Nome do Posto (ex: Posto Rodovia)";
  }
}

function syncModalStationUnitTypeUI() {
  const typeEl = document.getElementById("modStUnitType");
  const parentWrap = document.getElementById("modStParentWrap");
  const parentEl = document.getElementById("modStParentId");
  const val = typeEl?.value || "posto_pista";
  const showParent = val === "conveniencia" || val === "comercio" || Boolean(parentEl?.value);
  if (parentWrap) parentWrap.classList.toggle("hidden", !showParent);
}

function prefillLinkedConveniencia() {
  const curSt = stations.find((s) => s.id === currentStationId) || stations.find((s) => (s.unit_type || "posto_pista") === "posto_pista") || stations[0];
  const typeEl = document.getElementById("newStationUnitType");
  if (typeEl) typeEl.value = "conveniencia";
  syncNewStationUnitTypeUI();
  const parentEl = document.getElementById("newStationParentId");
  if (parentEl && curSt) parentEl.value = String(curSt.id);
  const nameEl = document.getElementById("newStationName");
  if (nameEl) {
    if (!nameEl.value.trim() && curSt) {
      nameEl.value = `${curSt.name} — Conveniência`;
    }
    nameEl.focus();
  }
}

async function criarPosto() {
  const name = document.getElementById("newStationName").value.trim();
  const code = document.getElementById("newStationCode").value.trim();
  const unit_type = document.getElementById("newStationUnitType")?.value || "posto_pista";
  const rawParent = unit_type === "posto_pista" ? "" : document.getElementById("newStationParentId")?.value || "";
  const parent_station_id = rawParent ? Number(rawParent) : null;
  if (name.length < 2) {
    showToast("Informe um nome de unidade com pelo menos 2 caracteres.", "warning");
    return;
  }
  const payload = { name, code, unit_type };
  if (parent_station_id) payload.parent_station_id = parent_station_id;
  const res = await fetch("/api/stations", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    showToast(extractApiError(b, "Erro ao criar unidade."), "error");
    return;
  }
  document.getElementById("newStationName").value = "";
  document.getElementById("newStationCode").value = "";
  if (document.getElementById("newStationUnitType")) document.getElementById("newStationUnitType").value = "posto_pista";
  if (document.getElementById("newStationParentId")) document.getElementById("newStationParentId").value = "";
  syncNewStationUnitTypeUI();
  await carregarPostos();
  await carregarAdminDados();
  showToast(`Unidade "${name}" criada! Clique em "Abrir" para configurar turnos e equipe.`, "success");
}

function abrirModalEditarPosto(id) {
  const st = stations.find((s) => s.id === id);
  if (!st) return;
  const curUnitType = st.unit_type || "posto_pista";
  const curParentId = st.parent_station_id || null;
  const showParentInitially = curUnitType !== "posto_pista" || curParentId !== null;
  const descendantIds = new Set([id]);
  let expanded = true;
  while (expanded) {
    expanded = false;
    for (const s of stations) {
      if (s.parent_station_id && descendantIds.has(s.parent_station_id) && !descendantIds.has(s.id)) {
        descendantIds.add(s.id);
        expanded = true;
      }
    }
  }
  const eligibleParents = stations.filter((s) => !descendantIds.has(s.id));
  openGenericModal({
    title: "Editar Unidade",
    bodyHtml: `
      <div class="space-y-3">
        <div>
          <label for="modStName" class="block text-xs font-semibold text-slate-700 mb-1">Nome da Unidade</label>
          <input id="modStName" value="${esc(st.name)}" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
        </div>
        <div>
          <label for="modStCode" class="block text-xs font-semibold text-slate-700 mb-1">Sigla (opcional)</label>
          <input id="modStCode" value="${esc(st.code || "")}" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
        </div>
        <div>
          <label for="modStUnitType" class="block text-xs font-semibold text-slate-700 mb-1">Tipo de unidade</label>
          <select id="modStUnitType" data-change-action="modal-station-unit-type" class="w-full border border-slate-300 bg-white rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600">
            <option value="posto_pista" ${curUnitType === "posto_pista" ? "selected" : ""}>Posto de Combustível (Pista)</option>
            <option value="conveniencia" ${curUnitType === "conveniencia" ? "selected" : ""}>Loja de Conveniência</option>
            <option value="comercio" ${curUnitType === "comercio" ? "selected" : ""}>Comércio em geral</option>
          </select>
        </div>
        <div id="modStParentWrap" class="${showParentInitially ? "" : "hidden"}">
          <label for="modStParentId" class="block text-xs font-semibold text-slate-700 mb-1">Vinculada ao posto (opcional)</label>
          <select id="modStParentId" class="w-full border border-slate-300 bg-white rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600">
            <option value="">Sem vínculo (unidade independente)</option>
            ${eligibleParents
              .map((p) => `<option value="${p.id}" ${curParentId === p.id ? "selected" : ""}>${esc(p.name)}</option>`)
              .join("")}
          </select>
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaveSt" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Salvar</button>
    `,
  });
  document.getElementById("btnSaveSt").onclick = async () => {
    const newName = document.getElementById("modStName").value.trim();
    const newCode = document.getElementById("modStCode").value.trim();
    const newUnitType = document.getElementById("modStUnitType")?.value || "posto_pista";
    const rawParent = document.getElementById("modStParentId")?.value || "";
    const newParentId = rawParent ? Number(rawParent) : null;
    if (newName.length < 2) {
      showToast("Informe um nome válido.", "warning");
      return;
    }
    const res = await fetch(`/api/stations/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: newName, code: newCode, unit_type: newUnitType, parent_station_id: newParentId }),
    });
    if (!res.ok) {
      const b = await res.json().catch(() => ({}));
      showToast(extractApiError(b, "Erro ao editar unidade."), "error");
      return;
    }
    closeGenericModal();
    await carregarPostos();
    await carregarAdminDados();
    if (id === currentStationId) {
      if (newUnitType === "posto_pista" && !stationHasConfiguredRoles()) rolesModeEnabled = false;
      syncUnitTypeUI();
      renderShifts();
      renderEmployees();
    }
    showToast("Unidade atualizada!", "success");
  };
}

function confirmarExcluirPosto(id) {
  const st = stations.find((s) => s.id === id);
  openConfirmModal({
    title: "Excluir Posto",
    message: `Tem certeza que deseja excluir o posto "${st ? st.name : id}" e todo o histórico de escalas dele?`,
    confirmLabel: "Excluir Posto",
    danger: true,
    onConfirm: async () => {
      const res = await fetch(`/api/stations/${id}`, { method: "DELETE" });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        showToast(extractApiError(b, "Não foi possível excluir o posto."), "error");
        return;
      }
      await carregarPostos();
      await carregarAdminDados();
      showToast("Posto excluído.", "success");
    },
  });
}

async function criarUsuario() {
  const role = document.getElementById("newUserRole").value;
  const allChecked = !!document.getElementById("newUserAllStations")?.checked;
  const stationIds = getSelectedNewUserStationIds();
  if (role !== "admin" && !allChecked && !stationIds.length) {
    showToast("Selecione ao menos 1 posto ou marque 'Todos os postos'.", "warning");
    return;
  }
  const res = await fetch("/api/users", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username: document.getElementById("newUsername").value.trim(),
      email: (document.getElementById("newUserEmail")?.value || "").trim(),
      password: document.getElementById("newUserPass").value,
      role,
      station_ids: role === "admin" || allChecked ? [] : stationIds,
    }),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    showToast(extractApiError(b, "Erro ao criar usuário."), "error");
    return;
  }
  document.getElementById("newUsername").value = "";
  if (document.getElementById("newUserEmail")) document.getElementById("newUserEmail").value = "";
  document.getElementById("newUserPass").value = "";
  const allCb = document.getElementById("newUserAllStations");
  if (allCb) allCb.checked = true;
  await carregarAdminDados();
  renderOverview();
  showToast("Usuário criado com sucesso!", "success");
}

function abrirModalEditarPostosUsuario(id) {
  const u = adminUsers.find((item) => item.id === id);
  if (!u || u.role === "admin" || u.role === "superadmin") return;
  const curIds = new Set(u.station_ids || []);
  const isAll = curIds.size === 0;

  openGenericModal({
    title: `Postos de ${u.username} (${u.role})`,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <p class="text-slate-600">Marque os postos que este usuário pode acessar${u.role === "gerente" ? " e administrar" : ""}.</p>
        <label class="flex items-center gap-2 p-2.5 rounded-lg bg-teal-50 border border-teal-200 font-semibold text-teal-900 cursor-pointer">
          <input id="modUsrAllStations" type="checkbox" ${isAll ? "checked" : ""} class="accent-teal-700" />
          Acesso a todos os postos da rede
        </label>
        <div id="modUsrStationsList" class="space-y-1.5 max-h-56 overflow-y-auto thin-scroll">
          ${stations
            .map(
              (s) => `
              <label class="flex items-center gap-2 px-3 py-2 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 cursor-pointer">
                <input type="checkbox" value="${s.id}" ${!isAll && curIds.has(s.id) ? "checked" : ""} ${isAll ? "disabled" : ""} class="accent-teal-700" />
                <span class="font-medium text-slate-800">${esc(s.name)} ${s.code ? `<span class="text-slate-500">(${esc(s.code)})</span>` : ""}</span>
              </label>
            `
            )
            .join("")}
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaveUsrStations" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Salvar Vínculos</button>
    `,
  });

  const allCb = document.getElementById("modUsrAllStations");
  const listEl = document.getElementById("modUsrStationsList");
  allCb.onchange = () => {
    listEl.querySelectorAll("input[type='checkbox']").forEach((cb) => {
      cb.disabled = allCb.checked;
      if (allCb.checked) cb.checked = false;
    });
  };

  document.getElementById("btnSaveUsrStations").onclick = async () => {
    const selected = allCb.checked
      ? []
      : Array.from(listEl.querySelectorAll("input[type='checkbox']:checked")).map((cb) => +cb.value);
    if (!allCb.checked && !selected.length) {
      showToast("Marque ao menos 1 posto ou selecione 'Acesso a todos os postos'.", "warning");
      return;
    }
    const res = await fetch(`/api/users/${id}/stations`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ station_ids: selected }),
    });
    if (!res.ok) {
      const b = await res.json().catch(() => ({}));
      showToast(extractApiError(b, "Erro ao atualizar vínculos do usuário."), "error");
      return;
    }
    closeGenericModal();
    await carregarAdminDados();
    renderOverview();
    showToast(`Postos de "${u.username}" atualizados!`, "success");
  };
}

function abrirModalResetSenha(id) {
  const u = adminUsers.find((item) => item.id === id);
  const username = u ? u.username : `#${id}`;
  openGenericModal({
    title: `Resetar Senha — ${username}`,
    bodyHtml: `
      <div class="space-y-2">
        <label class="block text-xs font-semibold text-slate-700">Nova senha (mínimo 8 caracteres)</label>
        <input id="modResetPw" type="password" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnDoResetPw" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Atualizar Senha</button>
    `,
  });
  document.getElementById("btnDoResetPw").onclick = async () => {
    const nw = document.getElementById("modResetPw").value;
    if (nw.length < 8) {
      showToast("A senha deve ter no mínimo 8 caracteres.", "warning");
      return;
    }
    const res = await fetch(`/api/users/${id}/reset-password`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ new_password: nw }),
    });
    if (res.ok) {
      closeGenericModal();
      showToast(`Senha de "${username}" atualizada!`, "success");
    } else {
      const b = await res.json().catch(() => ({}));
      showToast(extractApiError(b, "Erro ao resetar senha."), "error");
    }
  };
}

function confirmarExcluirUsuario(id) {
  const u = adminUsers.find((item) => item.id === id);
  const username = u ? u.username : `#${id}`;
  const extraWarn =
    u && u.role === "gerente"
      ? ` Este usuário tem perfil Gerente (${u.station_name || "todos os postos"}). As escalas já salvas serão mantidas, mas ele perderá acesso para gerar ou editar escalas.`
      : "";
  openConfirmModal({
    title: "Excluir Usuário",
    message: `Deseja remover o acesso do usuário "${username}"?${extraWarn}`,
    confirmLabel: "Excluir Usuário",
    danger: true,
    onConfirm: async () => {
      const res = await fetch(`/api/users/${id}`, { method: "DELETE" });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        showToast(extractApiError(b, "Erro ao excluir usuário."), "error");
        return;
      }
      await carregarAdminDados();
      showToast(`Usuário "${username}" removido.`, "success");
    },
  });
}

async function abrirModalIntegracoesPosto(stationId) {
  const res = await fetch(`/api/stations/${stationId}/integrations`, noCache);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(data, "Erro ao carregar integrações do posto."), "error");
    return;
  }

  const renderModal = (cfg, revealSecrets = null) => {
    const isPaid = cfg.billing_status === "active";
    const r = cfg.integration_readiness || {};
    const readinessHtml = r.total_active_employees
      ? `<div class="rounded-lg border ${r.ready ? "border-emerald-200 bg-emerald-50 text-emerald-900" : "border-amber-200 bg-amber-50 text-amber-950"} px-3 py-2 text-[11px]">
          <strong>Prontidão dos frentistas:</strong> ${r.with_cpf || 0}/${r.total_active_employees} com CPF válido • ${r.with_registration_code || 0}/${r.total_active_employees} com matrícula.
          ${r.ready ? "Pronto para envio automático." : "Recomendado preencher CPF em Equipe & Turnos para chave única na folha/eSocial."}
        </div>`
      : "";

    const revealedHtml =
      revealSecrets && (revealSecrets.plain_api_token || revealSecrets.plain_webhook_secret)
        ? `<div class="rounded-xl border border-emerald-300 bg-emerald-50 p-3 text-[11px] text-emerald-950 space-y-1.5">
            <div class="font-bold">Credenciais geradas (exibidas apenas uma vez — copie agora):</div>
            ${revealSecrets.plain_api_token ? `<div><strong>API Token (Bearer):</strong> <code class="font-mono bg-white px-1.5 py-0.5 rounded border border-emerald-200 break-all">${esc(revealSecrets.plain_api_token)}</code></div>` : ""}
            ${revealSecrets.plain_webhook_secret ? `<div><strong>Segredo HMAC Webhook:</strong> <code class="font-mono bg-white px-1.5 py-0.5 rounded border border-emerald-200 break-all">${esc(revealSecrets.plain_webhook_secret)}</code></div>` : ""}
          </div>`
        : "";

    openGenericModal({
      title: `Integrações & Plano — ${cfg.station_name}`,
      bodyHtml: `
        <div class="space-y-3 text-xs">
          ${revealedHtml}
          ${readinessHtml}
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Status de Assinatura do Posto</label>
            <select id="intBillingStatus" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white outline-none focus:border-teal-600 font-semibold">
              <option value="trial" ${cfg.billing_status === "trial" ? "selected" : ""}>Trial (Gratuito / Avaliação — sem envio automático)</option>
              <option value="active" ${cfg.billing_status === "active" ? "selected" : ""}>Pagante Ativo (Libera Webhook, API Token e E-mails automáticos)</option>
              <option value="past_due" ${cfg.billing_status === "past_due" ? "selected" : ""}>Inadimplente (Integrações pausadas)</option>
              <option value="suspended" ${cfg.billing_status === "suspended" ? "selected" : ""}>Suspenso (Integrações bloqueadas)</option>
            </select>
          </div>

          ${
            cfg.complimentary_active
              ? `<div class="rounded-xl border border-indigo-200 bg-indigo-50 p-2.5 text-[11px] text-indigo-950">
                  <strong>Cortesia Beta Ativa:</strong> todas as integrações deste posto estão liberadas gratuitamente${cfg.complimentary_until ? ` até <strong>${esc(formatBR(cfg.complimentary_until))}</strong>` : ""}.
                </div>`
              : ""
          }
          <div id="intPaidGateNotice" class="${isPaid ? "hidden" : ""} rounded-xl border border-amber-200 bg-amber-50 p-2.5 text-[11px] text-amber-950 space-y-2">
            ${
              isSuperadminUser()
                ? `<div><strong>Posto em modo não pagante:</strong> como Superadmin, você pode alterar o status acima para <strong>Pagante Ativo</strong> e salvar para testar webhooks, e-mails automáticos e API Token sem assinatura.</div>`
                : `<div><strong>Recurso exclusivo de posto pagante:</strong> assine um plano para habilitar envio automático de webhooks, e-mails e consumo por API Token (HTTP 402 enquanto não pagante).</div>
            <button type="button" onclick="closeGenericModal(); abrirModalAssinatura();" class="px-3 py-1.5 rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-[11px] font-semibold cursor-pointer">
              Assinar Plano &rarr;
            </button>`
            }
          </div>

          <div id="intPaidControls" class="space-y-3 ${isPaid ? "" : "opacity-60"}">
            <label class="flex items-start gap-2.5 p-2.5 rounded-xl border border-slate-200 bg-slate-50 cursor-pointer">
              <input id="intAutoSend" type="checkbox" ${cfg.auto_send ? "checked" : ""} ${isPaid ? "" : "disabled"} class="mt-0.5 accent-teal-700" />
              <span>
                <strong class="text-slate-900">Envio automático ao publicar/congelar escala</strong><br/>
                <span class="text-[11px] text-slate-500">Dispara webhook assinado HMAC-SHA256 e notifica os destinatários configurados assim que a escala é publicada.</span>
              </span>
            </label>

            <div>
              <label class="block font-semibold text-slate-700 mb-1">URL do Webhook (ERP / Folha / Automação HTTPS)</label>
              <input id="intWebhookUrl" type="url" value="${esc(cfg.webhook_url || "")}" placeholder="https://api.contabilidade.com.br/webhooks/escala"
                class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600 font-mono text-[11px]" />
              <div class="flex flex-wrap items-center justify-between gap-2 mt-1 text-[11px] text-slate-500">
                <span>Segredo HMAC: <code>${cfg.has_webhook_secret ? esc(cfg.webhook_secret_preview) : "será gerado ao salvar"}</code></span>
                <label class="inline-flex items-center gap-1 cursor-pointer">
                  <input id="intRotateSecret" type="checkbox" ${isPaid ? "" : "disabled"} class="accent-teal-700" />
                  Rotacionar HMAC
                </label>
              </div>
            </div>

            <div>
              <label class="block font-semibold text-slate-700 mb-1">E-mails para envio automático (separados por vírgula)</label>
              <input id="intEmails" type="text" value="${esc((cfg.emails || []).join(", "))}" placeholder="folha@contabilidade.com.br, rh@rede.com.br"
                class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
            </div>

            <div class="rounded-xl border border-slate-200 bg-slate-50 p-2.5 space-y-1.5">
              <div class="flex items-center justify-between gap-2">
                <span class="font-semibold text-slate-800">API Pull (Bearer Token)</span>
                <label class="inline-flex items-center gap-1 text-[11px] cursor-pointer">
                  <input id="intRotateToken" type="checkbox" ${isPaid ? "" : "disabled"} class="accent-teal-700" />
                  ${cfg.has_api_token ? "Rotacionar Token" : "Gerar Token"}
                </label>
              </div>
              <div class="text-[11px] text-slate-600">Token atual: <code>${cfg.has_api_token ? esc(cfg.api_token_preview) : "nenhum"}</code></div>
              <div class="text-[10px] font-mono text-slate-500 break-all">GET ${esc(window.location.origin + (cfg.pull_endpoint || ""))}</div>
            </div>
          </div>
        </div>
      `,
      footerHtml: `
        <button type="button" id="btnTestWebhook" ${isPaid && cfg.webhook_url ? "" : "disabled"} class="px-3 py-2 rounded-lg text-xs font-semibold bg-white hover:bg-slate-100 border border-slate-300 disabled:opacity-40 text-slate-800 cursor-pointer mr-auto">
          Testar Webhook
        </button>
        <button type="button" onclick="closeGenericModal()" class="px-3.5 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Fechar</button>
        <button type="button" id="btnSaveStationInt" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Salvar Integrações</button>
      `,
    });
    billingActiveModalMode = "integrations";
    billingIntegrationsStationId = stationId;

    const billSel = document.getElementById("intBillingStatus");
    const syncPaidToggle = () => {
      const active = billSel.value === "active";
      document.getElementById("intPaidGateNotice").classList.toggle("hidden", active);
      document.getElementById("intPaidControls").classList.toggle("opacity-60", !active);
      const autoCb = document.getElementById("intAutoSend");
      const rotTok = document.getElementById("intRotateToken");
      const rotSec = document.getElementById("intRotateSecret");
      autoCb.disabled = !active;
      rotTok.disabled = !active;
      rotSec.disabled = !active;
      if (!active) {
        autoCb.checked = false;
        rotTok.checked = false;
        rotSec.checked = false;
      }
    };
    billSel.onchange = syncPaidToggle;

    document.getElementById("btnTestWebhook").onclick = async () => {
      const rTest = await fetch(`/api/stations/${stationId}/integrations/test-webhook`, { method: "POST" });
      const dTest = await rTest.json().catch(() => ({}));
      if (!rTest.ok) {
        showToast(extractApiError(dTest, "Falha ao testar webhook."), "error");
        return;
      }
      if (dTest.ok) {
        showToast(`Webhook respondeu HTTP ${dTest.delivery?.http_status || 200}!`, "success");
      } else {
        showToast(`Webhook não confirmou entrega: ${dTest.delivery?.error || "sem resposta"}.`, "warning", 6000);
      }
    };

    document.getElementById("btnSaveStationInt").onclick = async () => {
      const emailsRaw = (document.getElementById("intEmails").value || "")
        .split(/[,;\n]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const payload = {
        billing_status: billSel.value,
        webhook_url: (document.getElementById("intWebhookUrl").value || "").trim(),
        emails: emailsRaw,
        auto_send: !!document.getElementById("intAutoSend").checked,
        rotate_api_token: !!document.getElementById("intRotateToken").checked,
        rotate_webhook_secret: !!document.getElementById("intRotateSecret").checked,
      };
      const rSave = await fetch(`/api/stations/${stationId}/integrations`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const dSave = await rSave.json().catch(() => ({}));
      if (!rSave.ok) {
        showToast(extractApiError(dSave, "Erro ao salvar integrações."), "error", 6000);
        return;
      }
      await carregarAdminDados();
      showToast("Configurações de plano e integrações salvas!", "success");
      if (dSave.plain_api_token || dSave.plain_webhook_secret) {
        renderModal(dSave, dSave);
      } else {
        closeGenericModal();
      }
    };
  };

  renderModal(data, null);
}

/* ===================== REPARO, COBERTURA PONTUAL, RETIFICAÇÃO E EQUIPE ===================== */

let repairState = null;

function todayISO() {
  return toISODateLocal(new Date());
}

function isDayLockedForRetification(dayIso) {
  return isCurrentSchedulePublished() && dayIso < todayISO();
}

function currentDraftForServer() {
  return manualEditMode && manualDraftDays ? manualDraftDays : [];
}

function defaultRepairCutoff() {
  const days = lastResult?.days || [];
  if (!days.length) return todayISO();
  const first = days[0].date;
  const last = days[days.length - 1].date;
  const t = todayISO();
  if (t < first) return first;
  if (t > last) return last;
  return t;
}

function renderChangeChip(c) {
  return `<span class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md border text-[11px] ${c.urgent ? "border-red-300 bg-red-50 text-red-900" : "border-slate-200 bg-white text-slate-700"}">
    <strong>${esc(c.date_br.slice(0, 5))}</strong> ${esc(c.before)} &rarr; <strong>${esc(c.after)}</strong>
  </span>`;
}

function renderWhoToNotify(affected, minNoticeHours) {
  const active = (affected || []).filter((a) => a.active);
  if (!active.length) {
    return `<div class="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">Ninguém da equipe precisa ser avisado: nenhuma escala individual mudou.</div>`;
  }
  const urgent = active.filter((a) => a.urgent).length;
  return `
    <div class="rounded-xl border-2 border-amber-300 bg-amber-50/70 p-3 space-y-2">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="text-sm font-bold text-amber-950">Quem precisa ser avisado (${active.length})</div>
        ${urgent ? `<span class="text-[11px] font-bold px-2 py-0.5 rounded-full bg-red-600 text-white">${urgent} com mudança em menos de ${minNoticeHours}h &mdash; avise pessoalmente</span>` : ""}
      </div>
      <p class="text-[11px] text-amber-900">Ao aplicar, cada pessoa recebe o aviso no app da equipe com as datas alteradas e confirma a ciência.</p>
      <div class="space-y-1.5">
        ${active
          .map(
            (a) => `
          <div class="bg-white rounded-lg border ${a.urgent ? "border-red-300" : "border-amber-200"} p-2">
            <div class="text-xs font-bold text-slate-900 mb-1">${esc(a.employee_name)} ${a.urgent ? `<span class="ml-1 text-[10px] font-bold text-red-700">URGENTE</span>` : ""}</div>
            <div class="flex flex-wrap gap-1">${a.changes.map(renderChangeChip).join("")}</div>
          </div>`
          )
          .join("")}
      </div>
    </div>`;
}

function abrirModalReparo(opts = {}) {
  if (!activeScheduleId || !lastResult || !canEditCurrent()) return;
  closeCellEditPopover();
  repairState = { cutoff: opts.cutoff || defaultRepairCutoff(), reason: opts.reason || "", plan: null, mode: "auto" };
  renderRepairModal();
  executarPlanoReparo("auto");
}

function renderRepairModal() {
  const st = repairState;
  const published = isCurrentSchedulePublished();
  const plan = st.plan;
  const steps = [
    ["Cobertura pontual", "Clique na contagem vermelha de um turno no mural para ver quem pode cobrir."],
    ["Reparo mínimo", "Mexe no menor número de pessoas possível, CLT intacta."],
    ["Planos B", "Tira alguém do turno fixo pontualmente ou sinaliza falta de reforço — nunca viola a CLT."],
    ["Regenerar restante", "Redistribui todo o período a partir do corte (passado preservado)."],
  ];
  const activeStep = !plan ? 1 : plan.mode === "regenerate" ? 3 : plan.mode === "minimal" ? 1 : 2;
  const stepsHtml = steps
    .map(
      ([t, d], i) => `
      <div class="flex-1 min-w-[140px] rounded-lg border p-2 ${i === activeStep ? "border-teal-500 bg-teal-50" : "border-slate-200 bg-white"}">
        <div class="text-[11px] font-bold ${i === activeStep ? "text-teal-900" : "text-slate-700"}">${i + 1}. ${t}</div>
        <div class="text-[10px] text-slate-500 leading-snug">${d}</div>
      </div>`
    )
    .join("");

  let resultHtml = `<div class="text-xs text-slate-500 py-6 text-center">Calculando a menor mudança possível&hellip;</div>`;
  if (plan && plan.feasible === false) {
    resultHtml = `
      <div class="rounded-xl border border-red-300 bg-red-50 p-3 text-xs text-red-950 space-y-1">
        <div class="font-bold text-sm">Nenhum plano legal encontrado a partir de ${esc(formatBR(plan.cutoff_date))}</div>
        <div>${esc(plan.message || "")}</div>
        <div class="text-[11px]">Tentativas: ${(plan.attempts || []).map((a) => `<span class="line-through">${esc(a.label)}</span>`).join(" • ")}</div>
      </div>`;
  } else if (plan && plan.feasible) {
    const errC = plan.audit?.error_count || 0;
    const shortfall = plan.coverage_shortfall || [];
    const devs = plan.fixed_shift_deviations || [];
    const failed = (plan.attempts || []).filter((a) => !a.feasible);
    resultHtml = `
      <div class="space-y-3">
        <div class="flex flex-wrap items-center gap-2">
          <span class="px-2.5 py-1 rounded-full text-[11px] font-bold ${plan.mode === "minimal" ? "bg-emerald-100 text-emerald-900" : plan.mode === "regenerate" ? "bg-indigo-100 text-indigo-900" : "bg-amber-100 text-amber-900"}">${esc(plan.mode_label)}</span>
          ${failed.length ? `<span class="text-[11px] text-slate-500">Antes tentei: ${failed.map((a) => `<span class="line-through">${esc(a.label)}</span>`).join(", ")}</span>` : ""}
        </div>
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
          <div class="rounded-lg border border-slate-200 p-2"><div class="text-[10px] uppercase font-semibold text-slate-500">Células alteradas</div><div class="text-lg font-extrabold text-slate-900">${plan.total_changes}</div></div>
          <div class="rounded-lg border border-slate-200 p-2"><div class="text-[10px] uppercase font-semibold text-slate-500">Pessoas afetadas</div><div class="text-lg font-extrabold text-slate-900">${(plan.affected_employees || []).filter((a) => a.active).length}</div></div>
          <div class="rounded-lg border border-slate-200 p-2"><div class="text-[10px] uppercase font-semibold text-slate-500">Erros após</div><div class="text-lg font-extrabold ${errC ? "text-red-600" : "text-emerald-700"}">${errC}</div></div>
          <div class="rounded-lg border border-slate-200 p-2"><div class="text-[10px] uppercase font-semibold text-slate-500">Avisos urgentes</div><div class="text-lg font-extrabold ${plan.urgent_count ? "text-red-600" : "text-slate-900"}">${plan.urgent_count}</div></div>
        </div>
        ${
          shortfall.length
            ? `<div class="rounded-xl border border-red-300 bg-red-50 p-3 text-xs text-red-950">
                <div class="font-bold">A equipe atual não cobre estes turnos sem violar a CLT &mdash; providencie reforço (folguista, temporário ou outro posto):</div>
                <div class="mt-1 flex flex-wrap gap-1">${shortfall.map((s) => `<span class="px-1.5 py-0.5 rounded bg-white border border-red-200"><strong>${esc(s.date_br.slice(0, 5))}</strong> ${esc(s.shift)}: falta ${s.missing}</span>`).join("")}</div>
              </div>`
            : ""
        }
        ${
          devs.length
            ? `<div class="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
                <div class="font-bold">Saídas pontuais do turno fixo (${devs.length}):</div>
                <div class="mt-1 flex flex-wrap gap-1">${devs.map((d) => `<span class="px-1.5 py-0.5 rounded bg-white border border-amber-200">${esc(d.employee_name)} <strong>${esc(d.date_br.slice(0, 5))}</strong>: ${esc(d.fixed_shift)} &rarr; ${esc(d.assigned_shift)}</span>`).join("")}</div>
              </div>`
            : ""
        }
        ${
          (plan.past_fact_changes || []).length
            ? `<div class="rounded-xl border border-slate-200 bg-slate-50 p-2.5 text-[11px] text-slate-700">Dias passados recebem apenas fatos registrados (ex.: atestado retroativo): ${plan.past_fact_changes.map((a) => `${esc(a.employee_name)} (${a.changes.length})`).join(", ")}.</div>`
            : ""
        }
        ${renderWhoToNotify(plan.affected_employees, plan.min_notice_hours || 48)}
      </div>`;
  }

  const reasonField = published
    ? `<div>
        <label class="block text-xs font-semibold text-slate-700 mb-1">Motivo da retificação <span class="text-red-600">*</span></label>
        <input id="repairReason" value="${esc(st.reason)}" oninput="repairState.reason=this.value" maxlength="300" placeholder="Ex.: Atestado de Carlos (04 a 08/01)" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 text-xs outline-none focus:border-teal-600" />
        <p class="text-[10px] text-slate-500 mt-0.5">A versão atual fica arquivada com a assinatura SHA-256; a nova versão vale a partir da data de corte.</p>
      </div>`
    : "";

  openGenericModal({
    title: published ? "Retificar escala publicada" : "Resolver escala automaticamente",
    wide: true,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <div class="flex flex-wrap gap-2">${stepsHtml}</div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 items-end">
          <div>
            <label class="block text-xs font-semibold text-slate-700 mb-1">Mudar a partir de (data de corte)</label>
            <input id="repairCutoff" type="date" value="${esc(st.cutoff)}" ${published ? `min="${todayISO()}"` : ""} onchange="repairState.cutoff=this.value; executarPlanoReparo('auto')" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 text-xs outline-none focus:border-teal-600" />
            <p class="text-[10px] text-slate-500 mt-0.5">Dias anteriores já aconteceram: ficam travados, mas contam para 6 dias seguidos, domingos e 11h.</p>
          </div>
          ${reasonField}
        </div>
        ${st.mode !== "auto" || (manualEditMode && countManualDiffs() > 0) ? `<p class="text-[11px] text-slate-500">${manualEditMode && countManualDiffs() > 0 ? `Suas ${countManualDiffs()} alteração(ões) manuais ficam fixas; o sistema ajusta o resto.` : ""}</p>` : ""}
        <div id="repairResult">${resultHtml}</div>
      </div>`,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" onclick="executarPlanoReparo('regenerate')" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-indigo-300 text-indigo-800 hover:bg-indigo-50 cursor-pointer" title="Última opção: redistribui todo o período restante">Regenerar todo o restante</button>
      <button type="button" id="btnApplyRepair" ${plan && plan.feasible ? "" : "disabled"} onclick="aplicarPlanoReparo()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 disabled:bg-slate-300 text-white cursor-pointer">${published ? "Aplicar e avisar equipe" : "Aplicar na escala"}</button>
    `,
  });
}

async function executarPlanoReparo(mode) {
  if (!repairState) return;
  repairState.mode = mode;
  repairState.plan = null;
  renderRepairModal();
  const res = await fetch(`/api/schedules/${activeScheduleId}/repair/plan`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days: currentDraftForServer(), cutoff_date: repairState.cutoff, mode }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 402) {
      closeGenericModal();
      if (tratarErro402Vencimento(res, data)) return;
    }
    repairState.plan = { feasible: false, cutoff_date: repairState.cutoff, attempts: [], message: extractApiError(data, "Não foi possível calcular o reparo.") };
  } else {
    repairState.plan = data;
  }
  renderRepairModal();
}

async function aplicarPlanoReparo() {
  const plan = repairState?.plan;
  if (!plan?.feasible) return;
  const published = isCurrentSchedulePublished();
  if (!published) {
    closeGenericModal();
    ensureManualEditStarted();
    plan.days.forEach((d, i) => {
      if (manualDraftDays[i] && manualDraftDays[i].date === d.date) manualDraftDays[i].assignments = { ...d.assignments };
    });
    if (currentScheduleSubtab !== "matrix") switchScheduleSubtab("matrix");
    await revisarConsistenciaManual(false);
    showToast(`Plano aplicado na edição (${plan.total_changes} alteração(ões)). Confira e clique em Salvar.`, "success", 6000);
    return;
  }
  const reason = (repairState.reason || "").trim();
  if (reason.length < 5) {
    showToast("Informe o motivo da retificação (mínimo 5 caracteres).", "warning");
    document.getElementById("repairReason")?.focus();
    return;
  }
  await enviarRetificacao(plan.days, plan.cutoff_date, reason, `repair:${plan.mode}`);
}

async function enviarRetificacao(days, cutoff, reason, source) {
  const btn = document.getElementById("btnApplyRepair") || document.getElementById("btnConfirmRetify");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`/api/schedules/${activeScheduleId}/retify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ days, cutoff_date: cutoff, reason, source }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 402) {
        closeGenericModal();
        if (tratarErro402Vencimento(res, data)) return;
      }
      showToast(extractApiError(data, "Não foi possível retificar a escala."), "error", 7000);
      return;
    }
    closeGenericModal();
    manualEditMode = false;
    manualDraftDays = null;
    manualPreviewResult = null;
    lastResult = data;
    const cfgRes = await fetch(`/api/stations/${currentStationId}/config`, noCache);
    if (cfgRes.ok) {
      const cfg = await cfgRes.json();
      stationHistory = cfg.history || stationHistory;
    }
    renderSchedulePicker();
    renderHistoryTable();
    renderResult(lastResult);
    const r = data.retification || {};
    if (r.republished) {
      showToast(`Versão ${data.version} publicada a partir de ${formatBR(r.cutoff_date)}. ${r.team_notified.length} pessoa(s) avisada(s) no app.`, "success", 7000);
    } else if (r.kept_as_draft) {
      showToast(`Versão ${data.version} salva como rascunho: ainda há ${data.consistency?.error_count || 0} erro(s). A equipe continua vendo a última versão publicada.`, "warning", 8000);
    } else {
      showToast("Alterações salvas.", "success");
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

function abrirModalRetificacaoManual() {
  const n = countManualDiffs();
  if (!n) {
    showToast("Nenhuma alteração para retificar.", "info");
    return;
  }
  const changedDates = [];
  for (let i = 0; i < manualDraftDays.length; i++) {
    const orig = lastResult.days[i]?.assignments || {};
    const draft = manualDraftDays[i].assignments || {};
    if (Object.keys({ ...orig, ...draft }).some((k) => (orig[k] || "FOLGA") !== (draft[k] || "FOLGA"))) changedDates.push(manualDraftDays[i].date);
  }
  const cutoff = changedDates.length ? changedDates.sort()[0] : defaultRepairCutoff();
  const errC = manualPreviewResult?.consistency?.error_count || 0;
  openGenericModal({
    title: "Retificar escala publicada",
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <p class="text-slate-600">${n} alteração(ões) a partir de <strong>${esc(formatBR(cutoff))}</strong>. A versão atual fica arquivada com a assinatura SHA-256 e quem teve a escala alterada recebe aviso no app.</p>
        ${errC ? `<div class="rounded-lg border border-red-300 bg-red-50 p-2 text-red-900">Ainda há ${errC} erro(s): a nova versão ficará em rascunho e a equipe continuará vendo a versão publicada até você corrigir. Experimente <strong>Resolver automaticamente</strong>.</div>` : ""}
        <div>
          <label class="block font-semibold text-slate-700 mb-1">Motivo <span class="text-red-600">*</span></label>
          <input id="retifyReason" maxlength="300" placeholder="Ex.: Folga concedida a Ana em 12/01" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
        </div>
      </div>`,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Voltar</button>
      ${errC ? `<button type="button" onclick="closeGenericModal(); abrirModalReparo()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-teal-400 text-teal-800 cursor-pointer">Resolver automaticamente</button>` : ""}
      <button type="button" id="btnConfirmRetify" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Retificar e avisar</button>`,
  });
  document.getElementById("btnConfirmRetify").onclick = () => {
    const reason = document.getElementById("retifyReason").value.trim();
    if (reason.length < 5) {
      showToast("Informe o motivo (mínimo 5 caracteres).", "warning");
      return;
    }
    enviarRetificacao(manualDraftDays, cutoff, reason, "manual");
  };
}

async function abrirAssistenteCobertura(dayIdx, shiftName) {
  const data = getActiveDisplayResult();
  const day = data?.days?.[dayIdx];
  if (!day || !canEditCurrent() || !activeScheduleId) return;
  if (isDayLockedForRetification(day.date)) {
    showToast("Este dia já passou e não pode ser alterado.", "warning");
    return;
  }
  openGenericModal({
    title: `Quem pode cobrir ${shiftName} em ${day.date_br}?`,
    wide: true,
    bodyHtml: `<div class="text-xs text-slate-500 py-6 text-center">Simulando cada frentista contra as regras CLT&hellip;</div>`,
    footerHtml: `<button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Fechar</button>`,
  });
  const res = await fetch(`/api/schedules/${activeScheduleId}/coverage-candidates`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days: currentDraftForServer(), date: day.date, shift: shiftName }),
  });
  const out = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 402) {
      closeGenericModal();
      if (tratarErro402Vencimento(res, out)) return;
    }
    document.getElementById("genericModalBody").innerHTML = `<div class="text-xs text-red-700">${esc(extractApiError(out, "Erro ao consultar candidatos."))}</div>`;
    return;
  }
  const rows = (out.candidates || [])
    .map(
      (c) => `
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2 p-2.5 rounded-xl border ${c.ok ? "border-emerald-300 bg-emerald-50/60" : "border-slate-200 bg-white"}">
        <div class="min-w-0">
          <div class="text-xs font-bold text-slate-900">${esc(c.employee_name)}
            <span class="ml-1 text-[10px] font-semibold px-1.5 py-0.5 rounded ${c.ok ? "bg-emerald-600 text-white" : "bg-red-100 text-red-800"}">${c.ok ? "Pode cobrir" : `${c.new_errors.length} conflito(s)`}</span>
          </div>
          <div class="text-[11px] text-slate-600">Hoje: <strong>${esc(c.current)}</strong>${c.fixed_shift ? ` • Turno fixo: ${esc(c.fixed_shift)}` : ""} • ${c.days_worked} dia(s) no período</div>
          ${c.new_errors.length ? `<div class="text-[11px] text-red-800 mt-0.5">${c.new_errors.slice(0, 2).map(esc).join("<br>")}</div>` : ""}
          ${c.new_warnings.length ? `<div class="text-[11px] text-amber-800 mt-0.5">${c.new_warnings.slice(0, 2).map(esc).join("<br>")}</div>` : ""}
        </div>
        <button type="button" data-click-action="coverage-assign" data-day-idx="${Number(dayIdx)}" data-emp-id="${esc(c.employee_id)}" data-shift="${esc(shiftName)}" class="shrink-0 px-3 py-1.5 rounded-lg text-xs font-semibold ${c.ok ? "bg-emerald-700 hover:bg-emerald-800 text-white" : "bg-white border border-slate-300 text-slate-700 hover:bg-slate-50"} cursor-pointer">Escalar</button>
      </div>`
    )
    .join("");
  document.getElementById("genericModalBody").innerHTML = `
    <div class="space-y-2 text-xs">
      <p class="text-slate-600">${out.ok_count ? `<strong>${out.ok_count}</strong> pessoa(s) cobrem sem criar infração.` : "Ninguém cobre diretamente sem criar outra infração (ex.: 6º dia na semana). O reparo mínimo pode trocar folgas entre pessoas para abrir espaço."}</p>
      ${rows || `<div class="text-slate-500">Nenhum frentista disponível.</div>`}
    </div>`;
  document.getElementById("genericModalFooter").innerHTML = `
    <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Fechar</button>
    <button type="button" onclick="closeGenericModal(); abrirModalReparo({ cutoff: '${day.date < todayISO() ? defaultRepairCutoff() : day.date}' })" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Reparo mínimo automático</button>`;
}

function escalarCandidatoCobertura(dayIdx, empId, shiftName) {
  closeGenericModal();
  ensureManualEditStarted();
  if (currentScheduleSubtab !== "matrix") switchScheduleSubtab("matrix");
  onManualCellChange(dayIdx, empId, shiftName);
  renderResult(manualPreviewResult, true);
  showToast("Cobertura aplicada na edição. Confira o resultado e salve.", "success");
}

async function abrirHistoricoVersoes() {
  if (!activeScheduleId) return;
  const res = await fetch(`/api/schedules/${activeScheduleId}/versions`, noCache);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(data, "Erro ao carregar versões."), "error");
    return;
  }
  const rows = (data.versions || [])
    .map(
      (v) => `
      <div class="rounded-xl border ${v.current ? "border-teal-400 bg-teal-50/50" : "border-slate-200 bg-white"} p-3 space-y-1">
        <div class="flex flex-wrap items-center gap-2">
          <span class="font-bold text-slate-900 text-sm">v${v.version}</span>
          <span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${v.status === "published" ? "bg-emerald-100 text-emerald-900" : "bg-slate-100 text-slate-700"}">${v.status === "published" ? "Publicada" : "Rascunho"}</span>
          ${v.current ? `<span class="text-[10px] font-bold text-teal-800">ATUAL</span>` : `<span class="text-[10px] text-slate-500">Arquivada ${esc(formatDateTimeBR(v.archived_at))} por ${esc(v.archived_by || "")}</span>`}
          ${v.team_ack?.total ? `<span class="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-white border border-slate-200">Ciência: ${v.team_ack.acked}/${v.team_ack.total}</span>` : ""}
        </div>
        ${v.effective_from ? `<div class="text-[11px] text-slate-700">Vigência a partir de <strong>${esc(formatBR(v.effective_from))}</strong>${v.reason ? ` — ${esc(v.reason)}` : ""}</div>` : ""}
        ${v.published_at ? `<div class="text-[11px] text-slate-600">Publicada por ${esc(v.published_by || "")} em ${esc(formatDateTimeBR(v.published_at))}</div>` : ""}
        ${v.legal_hash ? `<code class="block text-[10px] font-mono text-slate-600 break-all">SHA-256 ${esc(v.legal_hash)}</code>` : ""}
      </div>`
    )
    .join("");
  const pend = data.pending_acknowledgements || [];
  openGenericModal({
    title: "Versões desta escala",
    wide: true,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        ${pend.length ? `<div class="rounded-xl border border-amber-300 bg-amber-50 p-3"><div class="font-bold text-amber-950 mb-1">Ainda não confirmaram ciência da versão atual (${pend.length}):</div><div class="flex flex-wrap gap-1">${pend.map((p) => `<span class="px-1.5 py-0.5 rounded bg-white border ${p.urgent ? "border-red-300 text-red-800" : "border-amber-200"}">${esc(p.employee_name)}</span>`).join("")}</div></div>` : ""}
        ${rows}
      </div>`,
    footerHtml: `<button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Fechar</button>`,
  });
}

/* ---------- App da equipe: links pessoais ---------- */

async function abrirModalAppEquipe() {
  if (!currentStationId) return;
  if (teamDirty) {
    showToast("Salve o cadastro da equipe antes de gerar links do app.", "warning");
    return;
  }
  const res = await fetch(`/api/stations/${currentStationId}/crew`, noCache);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(data, "Erro ao carregar acessos da equipe."), "error");
    return;
  }
  crewAccessSummary = data;
  renderNextActionBar();
  const rows = (data.employees || [])
    .map(
      (e) => `
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2 p-2.5 rounded-xl border border-slate-200">
        <div>
          <div class="text-xs font-bold text-slate-900">${esc(e.name)}</div>
          <div class="text-[11px] text-slate-500">${e.has_link ? `Link ativo${e.last_seen_at ? ` • último acesso ${esc(formatDateTimeBR(e.last_seen_at))}` : " • ainda não acessou"}` : "Ainda não recebeu o link"}${e.has_link && e.pending_acknowledgements ? ` • <span class="text-amber-700 font-semibold">ainda não confirmou que viu ${e.pending_acknowledgements} aviso(s)</span>` : ""}</div>
          <div id="crewLink-${esc(e.employee_id)}"></div>
        </div>
        <div class="flex gap-1.5 shrink-0">
          <button type="button" data-click-action="crew-link-generate" data-emp-id="${esc(e.employee_id)}" data-emp-name="${esc(e.name)}" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">${e.has_link ? "Novo link" : "Gerar link"}</button>
          ${e.has_link ? `<button type="button" data-click-action="crew-link-revoke" data-emp-id="${esc(e.employee_id)}" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-white border border-red-300 text-red-700 hover:bg-red-50 cursor-pointer">Revogar</button>` : ""}
        </div>
      </div>`
    )
    .join("");
  openGenericModal({
    title: "Enviar a escala para a equipe",
    wide: true,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <p class="text-slate-600">Cada frentista recebe um <strong>link pessoal</strong> (sem senha) para ver a própria escala publicada, receber avisos de mudança e fazer solicitações de folga, férias ou troca. Envie pelo WhatsApp. Gerar um novo link invalida o anterior (use em caso de troca de celular).</p>
        ${data.pending_requests ? `<div class="rounded-lg border border-amber-300 bg-amber-50 p-2 text-amber-950"><strong>${data.pending_requests}</strong> solicitação(ões) aguardando resposta em <button type="button" class="underline font-semibold cursor-pointer" onclick="closeGenericModal(); navigateTo('absences'); switchAbsencesTab('requests')">Férias &amp; Atestados &rarr; Solicitações</button>.</div>` : ""}
        ${rows || `<div class="text-slate-500">Cadastre frentistas primeiro.</div>`}
      </div>`,
    footerHtml: `<button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Fechar</button>`,
  });
}

async function gerarLinkAppEquipe(empId, empName) {
  const res = await fetch(`/api/stations/${currentStationId}/crew/${encodeURIComponent(empId)}/link`, { method: "POST" });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(data, "Erro ao gerar link."), "error");
    return;
  }
  const url = `${window.location.origin}${data.path}`;
  const stName = stations.find((s) => s.id === currentStationId)?.name || "posto";
  const msg = `Olá, ${empName}! Este é o seu acesso pessoal à escala do ${stName}. Veja seus turnos, avisos e faça solicitações por aqui (não compartilhe): ${url}`;
  const box = document.getElementById(`crewLink-${empId}`);
  if (box) {
    box.innerHTML = `
      <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
        <input readonly value="${esc(url)}" class="w-64 max-w-full border border-slate-300 rounded px-2 py-1 text-[11px] font-mono bg-slate-50" onclick="this.select()" />
        <button type="button" class="px-2 py-1 rounded bg-slate-900 text-white text-[11px] font-semibold cursor-pointer" data-click-action="copy-text" data-copy-text="${esc(url)}" data-copy-label="Link copiado!">Copiar</button>
        <a target="_blank" rel="noopener" href="https://wa.me/?text=${encodeURIComponent(msg)}" class="px-2 py-1 rounded bg-emerald-600 text-white text-[11px] font-semibold">WhatsApp</a>
      </div>
      <p class="text-[10px] text-slate-500 mt-0.5">O link só é exibido agora. Se perder, gere um novo.</p>`;
  }
  showToast(`Link de ${empName} gerado. Envie pelo WhatsApp.`, "success");
  carregarResumoAcessosEquipe();
}

async function revogarLinkAppEquipe(empId) {
  const res = await fetch(`/api/stations/${currentStationId}/crew/${encodeURIComponent(empId)}/link`, { method: "DELETE" });
  if (!res.ok) {
    showToast("Erro ao revogar link.", "error");
    return;
  }
  showToast("Acesso revogado.", "info");
  abrirModalAppEquipe();
  carregarResumoAcessosEquipe();
}

/* ---------- Solicitações da equipe (caixa do gerente) ---------- */

let crewRequestsCache = [];

async function carregarSolicitacoesEquipe() {
  if (!currentStationId) return;
  const res = await fetch(`/api/stations/${currentStationId}/crew-requests`, noCache);
  crewRequestsCache = res.ok ? await res.json().catch(() => []) : [];
  const pend = crewRequestsCache.filter((r) => r.status === "pending").length;
  const badge = document.getElementById("absTabRequestsBadge");
  if (badge) {
    badge.textContent = pend;
    badge.classList.toggle("hidden", !pend);
  }
  renderSolicitacoesEquipe();
}

function renderSolicitacoesEquipe() {
  const el = document.getElementById("crewRequestsList");
  if (!el) return;
  if (!crewRequestsCache.length) {
    el.innerHTML = `<div class="text-xs text-slate-500 p-4 text-center">Nenhuma solicitação recebida ainda. Gere os links em <strong>Equipe &rarr; App da Equipe</strong>.</div>`;
    return;
  }
  const statusLbl = {
    pending: ["Aguardando", "bg-amber-100 text-amber-900"],
    approved: ["Aprovada", "bg-emerald-100 text-emerald-900"],
    rejected: ["Recusada", "bg-red-100 text-red-800"],
    cancelled: ["Cancelada", "bg-slate-100 text-slate-600"],
  };
  el.innerHTML = crewRequestsCache
    .map((r) => {
      const [lbl, cls] = statusLbl[r.status] || [r.status, "bg-slate-100"];
      const period = r.start_date === r.end_date ? formatBR(r.start_date) : `${formatBR(r.start_date)} a ${formatBR(r.end_date)}`;
      const canDecide = r.status === "pending" && canEditCurrent();
      return `
        <div class="rounded-xl border ${r.status === "pending" ? "border-amber-300 bg-amber-50/40" : "border-slate-200 bg-white"} p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div class="text-xs space-y-0.5">
            <div class="font-bold text-slate-900">${esc(r.employee_name)} &mdash; ${esc(r.type_label)} <span class="ml-1 text-[10px] px-1.5 py-0.5 rounded-full font-bold ${cls}">${lbl}</span></div>
            <div class="text-slate-700">${esc(period)}${r.desired_shift ? ` • turno desejado: <strong>${esc(r.desired_shift)}</strong>` : ""}</div>
            ${r.note ? `<div class="text-slate-500 italic">“${esc(r.note)}”</div>` : ""}
            ${r.response_note ? `<div class="text-slate-600">Resposta: ${esc(r.response_note)}</div>` : ""}
            <div class="text-[10px] text-slate-400">Enviada ${esc(formatDateTimeBR(r.created_at))}${r.decided_by ? ` • decidida por ${esc(r.decided_by)}` : ""}</div>
          </div>
          ${
            canDecide
              ? `<div class="flex gap-1.5 shrink-0">
                  <button type="button" onclick="decidirSolicitacaoEquipe(${r.id}, 'reject')" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-white border border-red-300 text-red-700 hover:bg-red-50 cursor-pointer">Recusar</button>
                  <button type="button" onclick="decidirSolicitacaoEquipe(${r.id}, 'approve')" class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-emerald-700 hover:bg-emerald-800 text-white cursor-pointer">Aprovar</button>
                </div>`
              : ""
          }
        </div>`;
    })
    .join("");
}

function decidirSolicitacaoEquipe(requestId, decision) {
  const r = crewRequestsCache.find((x) => x.id === requestId);
  if (!r) return;
  const isApprove = decision === "approve";
  const effect =
    isApprove && ["folga", "ferias", "atestado"].includes(r.type)
      ? "Ao aprovar, a ausência é registrada e aplicada nos rascunhos. Se cair numa escala publicada, você será levado ao reparo para retificar e avisar quem mudar."
      : isApprove
        ? "Ao aprovar, o frentista é avisado. Faça a troca no mural (Retificar) para refletir na escala."
        : "O frentista recebe a recusa com sua justificativa.";
  openGenericModal({
    title: `${isApprove ? "Aprovar" : "Recusar"} solicitação de ${r.employee_name}`,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <p class="text-slate-600">${effect}</p>
        <div>
          <label class="block font-semibold text-slate-700 mb-1">Mensagem ao frentista ${isApprove ? "(opcional)" : "(recomendado)"}</label>
          <input id="crewDecisionNote" maxlength="500" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" placeholder="${isApprove ? "Ex.: Aprovado, bom descanso!" : "Ex.: Dia com cobertura mínima, podemos ver outra data?"}" />
        </div>
      </div>`,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Voltar</button>
      <button type="button" id="btnConfirmCrewDecision" class="px-4 py-2 rounded-lg text-xs font-semibold ${isApprove ? "bg-emerald-700 hover:bg-emerald-800" : "bg-red-700 hover:bg-red-800"} text-white cursor-pointer">${isApprove ? "Aprovar" : "Recusar"}</button>`,
  });
  document.getElementById("btnConfirmCrewDecision").onclick = async () => {
    const note = document.getElementById("crewDecisionNote").value.trim();
    const res = await fetch(`/api/crew-requests/${requestId}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision, response_note: note }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(data, "Não foi possível registrar a decisão."), "error", 7000);
      return;
    }
    closeGenericModal();
    await refreshStationConfigKeepView();
    await carregarSolicitacoesEquipe();
    const pubs = data.needs_retification || [];
    if (pubs.length) {
      showToast("Aprovado. A escala publicada precisa ser retificada — abrindo o reparo.", "warning", 6000);
      await abrirEscalaSalva(pubs[0].schedule_id, true);
      const period = r.start_date === r.end_date ? formatBR(r.start_date) : `${formatBR(r.start_date)} a ${formatBR(r.end_date)}`;
      abrirModalReparo({ reason: `${r.type_label} aprovada para ${r.employee_name} (${period})` });
    } else {
      showToast(isApprove ? "Solicitação aprovada e frentista avisado." : "Solicitação recusada e frentista avisado.", "success");
    }
  };
}

async function tratarAusenciaEmEscalaPublicada(data, empName, start, end, typeLabel) {
  const pubs = data?.skipped_published_schedules || [];
  if (!pubs.length) return false;
  const target = pubs.find((p) => p.schedule_id === activeScheduleId) || pubs[0];
  await abrirEscalaSalva(target.schedule_id, true);
  const period = start === end ? formatBR(start) : `${formatBR(start)} a ${formatBR(end)}`;
  abrirModalReparo({ reason: `${typeLabel} de ${empName} (${period})` });
  return true;
}

/* ===================== ASSINATURA / PLANO (COBRANÇA & CORTESIA BETA) ===================== */

const BILLING_POLL_INTERVAL_MS = 5000;

let billingStatusCache = null;
let billingSelectedCycle = "monthly";
let billingPollTimer = null;
let billingPollInFlight = false;
let billingPollingEnabled = false;
let billingAwaitingConfirmation = false;
let billingJustActivated = false;
let billingLastRenderSignature = "";
let billingActiveModalMode = null;
let billingIntegrationsStationId = null;
let billingFocusListenersBound = false;
let billingPixQrCache = null;
let billingPixQrFetchedSubId = "";
let billingPixQrInFlight = false;

function _sanitizeBase64Png(raw) {
  if (typeof raw !== "string") return "";
  let cleaned = raw.trim();
  if (!cleaned) return "";
  cleaned = cleaned.replace(/^data:image\/png;base64,/i, "").replace(/\s+/g, "");
  if (cleaned.length < 4 || cleaned.length % 4 === 1) return "";
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(cleaned)) return "";
  return cleaned;
}

function _hasUsablePixQr(pixQr) {
  if (!pixQr || typeof pixQr !== "object") return false;
  const img = _sanitizeBase64Png(pixQr.encoded_image || pixQr.encodedImage || "");
  const payload = typeof pixQr.payload === "string" ? pixQr.payload : "";
  return Boolean(img || payload.trim());
}

function _formatPixValidity(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/);
  if (m) {
    const [, y, mo, d, hh, mm] = m;
    return hh && mm ? `${d}/${mo}/${y} às ${hh}:${mm}` : `${d}/${mo}/${y}`;
  }
  return s;
}

function _getPendingBillingType(bs) {
  if (!bs) return "";
  const raw =
    bs.pending_billing_type ??
    bs.billing_type ??
    bs.asaas?.payment_method ??
    bs.organization?.billing_payment_method ??
    "";
  return String(raw || "").trim().toUpperCase();
}

function _isPendingPixBilling(bs) {
  if (!bs || !isBillingPendingConfirmation(bs)) return false;
  if (isStationLimitExempt(bs) || isSuperadminUser()) return false;
  const bt = _getPendingBillingType(bs);
  return bt === "PIX" || bt === "UNDEFINED";
}

function _clearBillingPixQrState(options = {}) {
  billingPixQrCache = null;
  if (!options.keepFetchedSubId) {
    billingPixQrFetchedSubId = "";
  }
  billingPixQrInFlight = false;
}

function _normalizePixQrRecord(rawPixQr, meta = {}) {
  if (!_hasUsablePixQr(rawPixQr)) return null;
  const encodedImage = _sanitizeBase64Png(rawPixQr.encoded_image || rawPixQr.encodedImage || "");
  const payload = typeof rawPixQr.payload === "string" ? rawPixQr.payload : "";
  const rawVal = rawPixQr.value ?? meta.value;
  const numVal = rawVal !== null && rawVal !== undefined && rawVal !== "" ? Number(rawVal) : null;
  return {
    subscription_id: String(meta.subscription_id || "").trim(),
    payment_id: String(rawPixQr.payment_id || rawPixQr.paymentId || "").trim(),
    encoded_image: encodedImage,
    payload,
    expiration_date: String(rawPixQr.expiration_date || rawPixQr.expirationDate || "").trim(),
    value: Number.isFinite(numVal) ? numVal : null,
    due_date: String(rawPixQr.due_date || rawPixQr.dueDate || meta.due_date || "").trim(),
    plan: String(meta.plan || "").trim(),
    plan_name: String(meta.plan_name || "").trim(),
    cycle: String(meta.cycle || "monthly").trim().toLowerCase(),
  };
}

function copiarCodigoPix(btn, fieldId) {
  const field = fieldId ? document.getElementById(fieldId) : null;
  const code = field ? String(field.value || "") : String(billingPixQrCache?.payload || "");
  if (!code) return;

  const confirmCopy = () => {
    showToast("Código Pix copiado!", "success", 4000);
    if (btn) {
      const prev = btn.dataset?.origLabel || btn.textContent || "Copiar código Pix";
      if (btn.dataset && !btn.dataset.origLabel) btn.dataset.origLabel = prev;
      btn.textContent = "Código Pix copiado!";
      btn.classList?.add("pix-copy-btn-copied");
      setTimeout(() => {
        btn.textContent = btn.dataset?.origLabel || "Copiar código Pix";
        btn.classList?.remove("pix-copy-btn-copied");
      }, 2800);
    }
    const feedbackEl = fieldId ? document.getElementById(`${fieldId}_feedback`) : null;
    if (feedbackEl) {
      feedbackEl.textContent = "Código Pix copiado!";
      feedbackEl.classList?.remove("hidden");
      setTimeout(() => feedbackEl.classList?.add("hidden"), 3200);
    }
  };

  if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard
      .writeText(code)
      .then(confirmCopy)
      .catch(() => {
        try {
          if (field && typeof field.select === "function") field.select();
          if (typeof document !== "undefined" && typeof document.execCommand === "function") {
            document.execCommand("copy");
          }
        } catch {}
        confirmCopy();
      });
  } else {
    try {
      if (field && typeof field.select === "function") field.select();
      if (typeof document !== "undefined" && typeof document.execCommand === "function") {
        document.execCommand("copy");
      }
    } catch {}
    confirmCopy();
  }
}

async function carregarPixQrCodeSePendente(bs) {
  if (!bs || !_isPendingPixBilling(bs)) return null;
  if (currentUser && !["admin", "gerente"].includes(currentUser.role)) return null;
  const subId = String(bs.asaas?.subscription_id || bs.organization?.billing_subscription_id || "").trim();
  if (!subId) return null;
  if (billingPixQrFetchedSubId === subId || billingPixQrInFlight) return billingPixQrCache;

  billingPixQrInFlight = true;
  billingPixQrFetchedSubId = subId;
  try {
    const res = await fetch("/api/billing/pix-qrcode", noCache);
    if (!res.ok) return null;
    const data = await res.json().catch(() => ({}));
    if (billingPixQrFetchedSubId !== subId) return null;
    const pendingPlanId = data.plan || bs.asaas?.pending_plan || bs.organization?.billing_pending_plan || bs.organization?.plan || "";
    const planObj = (bs.plans || []).find((p) => p.id === pendingPlanId);
    const cycle = data.cycle || bs.asaas?.cycle || bs.organization?.billing_cycle || "monthly";
    const fallbackVal = planObj ? (cycle === "yearly" ? planObj.yearly_price : planObj.monthly_price) : null;
    const normalized = _normalizePixQrRecord(data.pix_qr, {
      subscription_id: subId,
      plan: pendingPlanId,
      plan_name: data.plan_name || planObj?.name || "",
      cycle,
      value: fallbackVal,
    });
    billingPixQrCache = normalized;
    return normalized;
  } catch {
    return null;
  } finally {
    billingPixQrInFlight = false;
  }
}

function _buildPixQrCardHtml(pixQr, options = {}) {
  if (!_hasUsablePixQr(pixQr)) return "";
  const cleanB64 = _sanitizeBase64Png(pixQr.encoded_image || pixQr.encodedImage || "");
  const payload = typeof pixQr.payload === "string" ? pixQr.payload : "";
  const cycleLabel = pixQr.cycle === "yearly" ? "Ciclo Anual (-20%)" : "Ciclo Mensal";
  const planTitle = pixQr.plan_name || (pixQr.plan === "rede" ? "Rede (até 5 postos)" : pixQr.plan === "posto_unico" ? "Posto Único" : "Assinatura");
  const valueStr = pixQr.value !== null && pixQr.value !== undefined ? _formatBRL(pixQr.value) : "";
  const expStr = _formatPixValidity(pixQr.expiration_date);
  const dueStr = _formatPixValidity(pixQr.due_date);
  const validityLabel = expStr ? `Válido até ${expStr}` : dueStr ? `Vencimento: ${dueStr}` : "";
  const fieldId = options.fieldId || `pixCopyPaste_${options.containerId || "panel"}`;
  const fromSubscribe = !!options.fromSubscribe;
  const canCancel = Boolean(options.canManage && options.subscriptionId && !fromSubscribe);

  return `
    <div data-billing-pix-card="true" class="pix-qr-card p-4 space-y-3 text-xs text-slate-800">
      <div class="flex flex-wrap items-start justify-between gap-2">
        <div class="space-y-0.5">
          <div class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-teal-100 text-teal-900 text-[10px] font-bold uppercase tracking-wide">
            Pix • Pagamento na tela
          </div>
          <div class="font-display text-sm font-bold text-slate-900 pt-0.5">
            ${fromSubscribe ? "Assinatura criada com sucesso! Pague via Pix abaixo" : "Pagamento Pix pendente — pague direto nesta tela"}
          </div>
        </div>
        ${
          valueStr
            ? `<div class="text-right">
                <div class="text-[10px] font-semibold uppercase tracking-wide text-slate-500">Valor</div>
                <div class="font-display text-lg font-extrabold text-teal-900">${esc(valueStr)}</div>
              </div>`
            : ""
        }
      </div>

      <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-600 bg-white/80 border border-teal-100 rounded-lg px-3 py-2">
        <span><strong>Plano:</strong> ${esc(planTitle)} (${esc(cycleLabel)})</span>
        ${validityLabel ? `<span><strong>${expStr ? "Validade" : "Vencimento"}:</strong> ${esc(expStr || dueStr)}</span>` : ""}
      </div>

      <div class="grid grid-cols-1 ${cleanB64 && payload ? "sm:grid-cols-[auto_1fr]" : ""} gap-4 items-center">
        ${
          cleanB64
            ? `<div class="flex flex-col items-center gap-1.5">
                <div class="pix-qr-frame">
                  <img src="data:image/png;base64,${cleanB64}" alt="QR Code Pix para pagamento da assinatura" class="pix-qr-image w-44 h-44 sm:w-48 sm:h-48 object-contain" />
                </div>
                <span class="text-[11px] text-slate-500 text-center">Aponte a câmera do app do seu banco</span>
              </div>`
            : ""
        }
        ${
          payload
            ? `<div class="space-y-2 min-w-0">
                <label for="${esc(fieldId)}" class="block text-[11px] font-bold text-slate-700">Pix Copia e Cola</label>
                <textarea id="${esc(fieldId)}" readonly rows="3" onclick="this.select()" aria-label="Código Pix Copia e Cola"
                  class="pix-copy-paste-field w-full rounded-lg border border-teal-300 bg-white px-2.5 py-2 font-mono text-[11px] text-slate-800 select-all outline-none focus:border-teal-600">${esc(payload)}</textarea>
                <div class="flex flex-wrap items-center gap-2">
                  <button type="button" data-click-action="copy-pix" data-field-id="${esc(fieldId)}"
                    class="pix-copy-btn w-full sm:w-auto inline-flex items-center justify-center px-4 py-2 rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold shadow-xs transition cursor-pointer">
                    Copiar código Pix
                  </button>
                  <span id="${esc(fieldId)}_feedback" class="hidden text-[11px] font-semibold text-emerald-800"></span>
                </div>
              </div>`
            : ""
        }
      </div>

      <div class="rounded-lg border border-emerald-200 bg-emerald-50/80 px-3 py-2 text-[11px] text-emerald-950 flex items-start gap-2">
        <span class="inline-block w-2 h-2 mt-1 rounded-full bg-emerald-600 animate-pulse shrink-0"></span>
        <span>
          Assim que você concluir o pagamento no aplicativo do seu banco, <strong>sua assinatura será ativada automaticamente nesta tela em poucos segundos</strong> — não é preciso recarregar a página.
        </span>
      </div>

      ${
        canCancel
          ? `<div class="flex justify-end pt-0.5">
              <button type="button" onclick="cancelarAssinaturaAsaas()"
                class="px-3 py-1.5 rounded-lg bg-white hover:bg-red-50 border border-slate-200 hover:border-red-200 text-slate-600 hover:text-red-700 text-[11px] font-semibold transition cursor-pointer">
                Cancelar cobrança pendente
              </button>
            </div>`
          : ""
      }
    </div>
  `;
}

function _copyTextWithToast(text, label = "Copiado!") {
  const val = String(text || "");
  if (!val) return;
  if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard
      .writeText(val)
      .then(() => showToast(label, "success"))
      .catch(() => showToast(val, "info", 6000));
  } else {
    showToast(val, "info", 6000);
  }
}

function _formatBRL(v) {
  const n = Number(v || 0);
  return `R$ ${n.toFixed(2).replace(".", ",")}`;
}

const BILLING_METHOD_ORDER = ["PIX", "BOLETO", "CREDIT_CARD"];
const BILLING_METHOD_META = {
  PIX: {
    optionLabel: "Pix Recorrente (compensação imediata)",
    shortLabel: "Pix",
    detailLabel: "Pix com QR Code na tela",
    singleTitle: "Pix Recorrente",
    singleDesc: "Pagamento via Pix com QR Code direto no app e liberação imediata.",
    singleBadge: "Liberação imediata",
  },
  BOLETO: {
    optionLabel: "Boleto Bancário",
    shortLabel: "Boleto",
    detailLabel: "Boleto",
    singleTitle: "Boleto Bancário",
    singleDesc: "Pagamento via boleto bancário com compensação automática.",
    singleBadge: "",
  },
  CREDIT_CARD: {
    optionLabel: "Cartão de Crédito",
    shortLabel: "Cartão",
    detailLabel: "Cartão",
    singleTitle: "Cartão de Crédito",
    singleDesc: "Pagamento recorrente via cartão de crédito.",
    singleBadge: "",
  },
};

function _getAllowedBillingTypes(bs) {
  const raw = Array.isArray(bs?.allowed_billing_types) ? bs.allowed_billing_types : [];
  const valid = new Set(
    raw
      .map((item) => String(item || "").trim().toUpperCase())
      .filter((item) => BILLING_METHOD_ORDER.includes(item))
  );
  if (!valid.size) return ["PIX"];
  return BILLING_METHOD_ORDER.filter((bt) => valid.has(bt));
}

function _formatAllowedMethodsList(allowedTypes, options = {}) {
  const list = Array.isArray(allowedTypes) && allowedTypes.length ? allowedTypes : ["PIX"];
  const labels = list.map((bt) => {
    const meta = BILLING_METHOD_META[bt];
    if (!meta) return bt;
    return options.pixDetail && bt === "PIX" ? meta.detailLabel : meta.shortLabel;
  });
  if (labels.length === 1) return labels[0];
  if (labels.length === 2) return `${labels[0]} ou ${labels[1]}`;
  return `${labels.slice(0, -1).join(", ")} ou ${labels[labels.length - 1]}`;
}

function _formatBillingSubtitle(allowedTypes) {
  const list = Array.isArray(allowedTypes) && allowedTypes.length ? allowedTypes : ["PIX"];
  if (list.length === 1 && list[0] === "PIX") {
    return "Acompanhe o status do seu plano, cortesia beta ou assinatura recorrente — pagamento via Pix com QR Code direto no app e liberação imediata.";
  }
  return `Acompanhe o status do seu plano, cortesia beta ou assinatura recorrente (${_formatAllowedMethodsList(list, { pixDetail: true })}).`;
}

function _formatPaymentMethodLabel(method) {
  const key = String(method || "").trim().toUpperCase();
  const labels = {
    PIX: "Pix",
    BOLETO: "Boleto Bancário",
    CREDIT_CARD: "Cartão de Crédito",
    UNDEFINED: "Cobrança recorrente",
  };
  return labels[key] || "Cobrança recorrente";
}

function _extractBillingSnapshot(bsOrOrg) {
  if (!bsOrOrg) return null;
  const org = bsOrOrg.organization || bsOrOrg;
  const provider = bsOrOrg.asaas || {};
  const mode = bsOrOrg.billing_mode || org.billing_mode || org.status || "";
  const status = org.status || "";
  const subscriptionId = provider.subscription_id ?? org.billing_subscription_id ?? "";
  const invoiceUrl = provider.invoice_url ?? org.billing_invoice_url ?? "";
  const pendingPlan = provider.pending_plan ?? org.billing_pending_plan ?? "";
  const lastEvent = String(provider.last_event ?? org.billing_last_event ?? "").trim().toUpperCase();
  return { mode, status, subscriptionId, invoiceUrl, pendingPlan, lastEvent };
}

function isPaidSubscriptionActive(bsOrOrg) {
  const snap = _extractBillingSnapshot(bsOrOrg);
  if (!snap) return false;
  return snap.mode === "asaas_active" || snap.mode === "active";
}

function isBillingPendingConfirmation(bsOrOrg) {
  const snap = _extractBillingSnapshot(bsOrOrg);
  if (!snap) return false;
  if (isPaidSubscriptionActive(bsOrOrg)) return false;
  if (typeof bsOrOrg?.payment_pending === "boolean") {
    return bsOrOrg.payment_pending;
  }
  if (
    snap.lastEvent === "SUBSCRIPTION_CANCELED" ||
    snap.lastEvent === "SUBSCRIPTION_DELETED" ||
    snap.lastEvent === "PAYMENT_REFUNDED"
  ) {
    return false;
  }
  return (
    Boolean(snap.pendingPlan) ||
    snap.lastEvent === "SUBSCRIPTION_CREATED" ||
    Boolean(snap.invoiceUrl) ||
    (snap.mode === "past_due" && Boolean(snap.subscriptionId))
  );
}

function _computeBillingRenderSignature(bs) {
  if (!bs) return "";
  const org = bs.organization || {};
  const provider = bs.asaas || {};
  const comp = bs.complimentary || {};
  return JSON.stringify([
    bs.billing_mode || "",
    org.status || "",
    org.plan || "",
    org.max_stations || 0,
    bs.station_count || 0,
    !!bs.station_limit_exempt,
    isBillingPendingConfirmation(bs),
    provider.subscription_id || "",
    provider.invoice_url || "",
    provider.payment_method || "",
    bs.pending_billing_type || "",
    _getAllowedBillingTypes(bs).join(","),
    provider.cycle || "",
    provider.last_event || "",
    !!comp.active,
    !!comp.expired,
    comp.until || "",
    billingJustActivated,
    billingPixQrCache?.payment_id || "",
    _hasUsablePixQr(billingPixQrCache),
  ]);
}

function _pauseBillingPollTimer() {
  if (billingPollTimer !== null) {
    if (typeof clearInterval === "function") clearInterval(billingPollTimer);
    billingPollTimer = null;
  }
}

function _scheduleBillingPollInterval() {
  if (!billingPollingEnabled) return;
  if (typeof document !== "undefined" && document.hidden) {
    _pauseBillingPollTimer();
    return;
  }
  if (billingPollTimer !== null) return;
  if (typeof setInterval === "function") {
    billingPollTimer = setInterval(() => pollBillingStatusOnce("interval"), BILLING_POLL_INTERVAL_MS);
  }
}

function _onBillingVisibilityChange() {
  if (typeof document === "undefined") return;
  if (document.hidden) {
    _pauseBillingPollTimer();
    return;
  }
  if (!currentUser) return;
  if (
    billingPollingEnabled ||
    billingAwaitingConfirmation ||
    isBillingPendingConfirmation(billingStatusCache || currentUser.organization)
  ) {
    billingPollingEnabled = true;
    _scheduleBillingPollInterval();
    pollBillingStatusOnce("visibilitychange");
  }
}

function _onBillingWindowFocus() {
  if (!currentUser) return;
  if (typeof document !== "undefined" && document.hidden) return;
  if (
    billingPollingEnabled ||
    billingAwaitingConfirmation ||
    isBillingPendingConfirmation(billingStatusCache || currentUser.organization)
  ) {
    billingPollingEnabled = true;
    _scheduleBillingPollInterval();
    pollBillingStatusOnce("focus");
  }
}

function _onBillingPageUnload() {
  stopBillingStatusPolling({ resetAwaiting: false });
}

function _bindBillingFocusListeners() {
  if (billingFocusListenersBound) return;
  billingFocusListenersBound = true;
  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", _onBillingVisibilityChange);
  }
  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("focus", _onBillingWindowFocus);
    window.addEventListener("beforeunload", _onBillingPageUnload);
    window.addEventListener("pagehide", _onBillingPageUnload);
  }
}

function startBillingStatusPolling(options = {}) {
  const awaitingConfirmation = options.awaitingConfirmation !== false;
  billingPollingEnabled = true;
  if (awaitingConfirmation) {
    billingAwaitingConfirmation = true;
  }
  _bindBillingFocusListeners();
  if (typeof document !== "undefined" && document.hidden) {
    _pauseBillingPollTimer();
    return;
  }
  _scheduleBillingPollInterval();
}

function stopBillingStatusPolling(options = {}) {
  const resetAwaiting = options.resetAwaiting !== false;
  _pauseBillingPollTimer();
  billingPollingEnabled = false;
  if (resetAwaiting) {
    billingAwaitingConfirmation = false;
  }
}

async function pollBillingStatusOnce(reason = "interval") {
  if (!currentUser) {
    stopBillingStatusPolling();
    return null;
  }
  if (reason === "interval" && typeof document !== "undefined" && document.hidden) {
    _pauseBillingPollTimer();
    return null;
  }
  if (billingPollInFlight) return null;
  billingPollInFlight = true;
  try {
    return await carregarBillingStatus({ fromPoll: true, pollReason: reason });
  } finally {
    billingPollInFlight = false;
  }
}

function _syncStationsBillingFromStatus(bs) {
  if (!bs) return;
  if (Array.isArray(bs.stations) && Array.isArray(stations)) {
    const byId = new Map(bs.stations.map((s) => [s.id, s]));
    for (const st of stations) {
      const updated = byId.get(st.id);
      if (updated) {
        st.billing_status = updated.billing_status;
        if (updated.integration_auto_send !== undefined) {
          st.integration_auto_send = updated.integration_auto_send;
        }
      }
    }
  }
  if (bs.organization) {
    const count = bs.station_count ?? (Array.isArray(stations) ? stations.length : 0);
    _updateAdminStationQuotaBadge(count, bs.organization.max_stations, bs);
  }
}

function _onBillingSubscriptionActivated(bs) {
  stopBillingStatusPolling();
  _clearBillingPixQrState();
  billingJustActivated = true;
  billingLastRenderSignature = _computeBillingRenderSignature(bs);
  if (currentUser) {
    currentUser.billing_expired_lock = Boolean(bs?.billing_expired_lock);
    if (bs?.trial_days_remaining !== undefined) currentUser.trial_days_remaining = bs.trial_days_remaining;
    if (bs?.complimentary_days_remaining !== undefined) currentUser.complimentary_days_remaining = bs.complimentary_days_remaining;
    if (typeof bs?.beta_feedback_submitted === "boolean") currentUser.beta_feedback_submitted = bs.beta_feedback_submitted;
  }
  if (!isBillingExpiredLock()) {
    document.getElementById("billingExpiredModal")?.classList.add("hidden");
  }
  renderSidebarOrgCard();
  renderBillingPanel("adminBillingBody");

  if (!isSuperadminUser() && bs.organization?.status !== "suspended") {
    document.getElementById("suspendedView")?.classList.add("hidden");
  }

  const modalEl = document.getElementById("genericModal");
  const modalOpen = !!(modalEl && !modalEl.classList.contains("hidden"));
  if (modalOpen && (billingActiveModalMode === "status" || billingActiveModalMode === "checkout")) {
    renderBillingModalContent(false);
  } else if (modalOpen && billingActiveModalMode === "integrations" && billingIntegrationsStationId) {
    abrirModalIntegracoesPosto(billingIntegrationsStationId);
  }

  if (isAdminUser()) {
    carregarAdminDados({ skipBillingFetch: true });
  }

  showToast("Assinatura ativada com sucesso! Todos os recursos e postos do seu plano já estão liberados.", "success", 7000);
}

async function carregarBillingStatus(options = {}) {
  try {
    const prevSource = billingStatusCache || currentUser?.organization || null;
    const wasActivePaid = isPaidSubscriptionActive(prevSource);
    const wasPending = billingAwaitingConfirmation || isBillingPendingConfirmation(prevSource);

    const res = await fetch("/api/billing/status", noCache);
    if (!res.ok) {
      if (res.status === 401 || res.status === 403) {
        stopBillingStatusPolling();
      }
      return null;
    }

    const nextBs = await res.json();
    billingStatusCache = nextBs;
    if (currentUser && billingStatusCache.organization) {
      currentUser.organization = billingStatusCache.organization;
      if (typeof billingStatusCache.billing_expired_lock === "boolean") {
        currentUser.billing_expired_lock = billingStatusCache.billing_expired_lock;
      }
      if (billingStatusCache.trial_days_remaining !== undefined) {
        currentUser.trial_days_remaining = billingStatusCache.trial_days_remaining;
      }
      if (billingStatusCache.complimentary_days_remaining !== undefined) {
        currentUser.complimentary_days_remaining = billingStatusCache.complimentary_days_remaining;
      }
      if (typeof billingStatusCache.beta_feedback_submitted === "boolean") {
        currentUser.beta_feedback_submitted = billingStatusCache.beta_feedback_submitted;
      }
      if (!isBillingExpiredLock()) {
        document.getElementById("billingExpiredModal")?.classList.add("hidden");
      }
      renderSidebarOrgCard();
    }
    _syncStationsBillingFromStatus(nextBs);

    const nowActivePaid = isPaidSubscriptionActive(nextBs);
    const nowPending = isBillingPendingConfirmation(nextBs);
    if (wasPending && !wasActivePaid && nowActivePaid) {
      _onBillingSubscriptionActivated(nextBs);
      return nextBs;
    }

    const currentSubId = String(nextBs.asaas?.subscription_id || nextBs.organization?.billing_subscription_id || "").trim();
    if (nowPending || options.forceAwaitConfirmation) {
      startBillingStatusPolling({ awaitingConfirmation: true });
      if (!_isPendingPixBilling(nextBs)) {
        _clearBillingPixQrState();
      } else if (
        billingPixQrCache &&
        currentSubId &&
        billingPixQrCache.subscription_id &&
        billingPixQrCache.subscription_id !== currentSubId
      ) {
        _clearBillingPixQrState();
      }
      if (
        !options.fromPoll &&
        !options.skipPixFetch &&
        _isPendingPixBilling(nextBs) &&
        currentSubId &&
        (billingPixQrFetchedSubId !== currentSubId || !_hasUsablePixQr(billingPixQrCache))
      ) {
        if (billingPixQrFetchedSubId === currentSubId && !_hasUsablePixQr(billingPixQrCache)) {
          billingPixQrFetchedSubId = "";
        }
        await carregarPixQrCodeSePendente(nextBs);
      }
    } else {
      stopBillingStatusPolling();
      _clearBillingPixQrState();
    }

    const nextSig = _computeBillingRenderSignature(nextBs);
    const changed = nextSig !== billingLastRenderSignature;
    billingLastRenderSignature = nextSig;

    if (!options.fromPoll || changed) {
      renderBillingPanel("adminBillingBody");
      const modalEl = document.getElementById("genericModal");
      const modalOpen = !!(modalEl && !modalEl.classList.contains("hidden"));
      if (modalOpen && billingActiveModalMode === "status" && changed) {
        renderBillingModalContent(false);
      }
    }
    return billingStatusCache;
  } catch {
    return null;
  }
}

function _buildBillingPlansHtml(bs, options = {}) {
  const plans = bs.plans || [];
  const cycle = billingSelectedCycle === "yearly" ? "yearly" : "monthly";
  const asaas = bs.asaas || {};
  const isMigrate = !!options.isMigration;
  const targetContainer = options.containerId || "adminBillingBody";
  const stCount = Number(bs.station_count || 1);
  const allowedTypes = _getAllowedBillingTypes(bs);
  const isPixOnly = allowedTypes.length === 1 && allowedTypes[0] === "PIX";
  const planHeading = isMigrate
    ? isPixOnly
      ? "Escolha o plano para migrar — Pagamento via Pix com liberação imediata"
      : "Escolha o plano para migrar"
    : isPixOnly
      ? "Escolha seu plano — Pagamento via Pix com QR Code direto no app e liberação imediata"
      : `Escolha seu plano — ${_formatAllowedMethodsList(allowedTypes)}`;

  return `
    <div class="space-y-3 pt-2">
      ${
        isMigrate
          ? `<div class="rounded-xl border border-indigo-200 bg-indigo-50/70 p-3 text-[11px] text-indigo-950">
              <strong>Transição sem interrupção:</strong> sua Cortesia Beta permanece ativa até a confirmação do pagamento. Assim que o pagamento for confirmado, sua conta passa automaticamente para assinante regular.
            </div>`
          : ""
      }
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="text-xs font-bold text-slate-800">${esc(planHeading)}</div>
        <div class="inline-flex bg-slate-100 p-0.5 rounded-lg text-[11px] font-semibold">
          <button type="button" onclick="setBillingCycle('monthly', '${targetContainer}', ${isMigrate})"
            class="px-2.5 py-1 rounded-md cursor-pointer ${cycle === "monthly" ? "bg-white text-slate-900 shadow-xs" : "text-slate-600"}">
            Mensal
          </button>
          <button type="button" onclick="setBillingCycle('yearly', '${targetContainer}', ${isMigrate})"
            class="px-2.5 py-1 rounded-md cursor-pointer ${cycle === "yearly" ? "bg-white text-teal-800 shadow-xs" : "text-slate-600"}">
            Anual (-20%)
          </button>
        </div>
      </div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
        ${plans
          .map((p) => {
            const perMonth = cycle === "yearly" ? p.yearly_monthly_equivalent : p.monthly_price;
            const totalCharge = cycle === "yearly" ? p.yearly_price : p.monthly_price;
            const tooSmall = stCount > p.max_stations;
            return `
            <div class="rounded-xl border ${p.popular ? "border-teal-500 ring-1 ring-teal-500/20 bg-teal-50/20" : "border-slate-200 bg-white"} p-4 flex flex-col justify-between gap-3">
              <div class="space-y-2">
                <div class="flex items-center justify-between gap-2">
                  <span class="font-display text-sm font-bold text-slate-900">${esc(p.name)}</span>
                  ${p.popular ? `<span class="px-2 py-0.5 rounded-full bg-teal-700 text-white text-[10px] font-bold">Mais Popular</span>` : ""}
                </div>
                <div class="text-[11px] text-slate-500">${esc(p.tagline || "")}</div>
                <div class="flex items-baseline gap-1 pt-1">
                  <span class="font-display text-2xl font-extrabold text-slate-900">${esc(_formatBRL(perMonth))}</span>
                  <span class="text-[11px] text-slate-500">/mês</span>
                </div>
                ${
                  cycle === "yearly"
                    ? `<div class="text-[11px] text-teal-800 font-semibold">Cobrança anual de ${esc(_formatBRL(totalCharge))} (economia de 20%)</div>`
                    : `<div class="text-[11px] text-slate-500">Cobrança mensal recorrente • cancele quando quiser</div>`
                }
                <ul class="space-y-1 text-[11px] text-slate-700 pt-1">
                  ${(p.features || []).map((f) => `<li class="flex items-start gap-1.5"><span class="text-teal-700 font-bold">&#10003;</span><span>${esc(f)}</span></li>`).join("")}
                </ul>
              </div>
              <button type="button" ${tooSmall ? "disabled" : ""} data-click-action="checkout-plan" data-plan-id="${esc(p.id)}" data-cycle="${esc(cycle)}"
                class="w-full py-2 rounded-lg text-xs font-semibold transition cursor-pointer ${
                  tooSmall
                    ? "bg-slate-200 text-slate-500 cursor-not-allowed"
                    : p.popular
                      ? "bg-teal-700 hover:bg-teal-800 text-white"
                      : "bg-slate-900 hover:bg-slate-800 text-white"
                }">
                ${tooSmall ? `Requer até ${p.max_stations} posto (você tem ${stCount})` : isMigrate ? `Migrar para ${p.name}` : `Assinar ${p.name}`}
              </button>
            </div>
          `;
          })
          .join("")}
      </div>

      ${
        !asaas.configured
          ? `<div class="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
              Cobrança online temporariamente indisponível neste ambiente.
            </div>`
          : ""
      }
    </div>
  `;
}

function setBillingCycle(cycle, containerId, isMigration) {
  billingSelectedCycle = cycle === "yearly" ? "yearly" : "monthly";
  if (containerId === "genericModalBody") {
    renderBillingModalContent(isMigration);
  } else {
    renderBillingPanel(containerId, { showMigrationPlans: isMigration });
  }
}

function _buildBillingStatusHtml(bs, options = {}) {
  const org = bs.organization || {};
  const comp = bs.complimentary || {};
  const asaas = bs.asaas || {};
  const mode = bs.billing_mode || "trial";
  const canManage = !!bs.can_manage_billing;
  const limitExempt = isStationLimitExempt(bs);
  const containerId = options.containerId || "adminBillingBody";
  const showMigrationPlans = !!options.showMigrationPlans;
  const isPending = isBillingPendingConfirmation(bs);
  const showPixCard = isPending && _isPendingPixBilling(bs) && _hasUsablePixQr(billingPixQrCache);
  const pixCardHtml = showPixCard
    ? _buildPixQrCardHtml(billingPixQrCache, {
        containerId,
        canManage,
        subscriptionId: asaas.subscription_id || org.billing_subscription_id || "",
      })
    : "";

  const badgeMap = {
    complimentary: { cls: "bg-indigo-100 text-indigo-900 border-indigo-200", label: "Cortesia Beta" },
    asaas_active: { cls: "bg-emerald-100 text-emerald-900 border-emerald-200", label: "Assinatura Ativa" },
    active: { cls: "bg-emerald-100 text-emerald-900 border-emerald-200", label: "Ativo" },
    past_due: { cls: "bg-amber-100 text-amber-900 border-amber-200", label: "Inadimplente" },
    complimentary_expired: { cls: "bg-amber-100 text-amber-900 border-amber-200", label: "Cortesia Beta Expirada" },
    trial: { cls: "bg-slate-100 text-slate-800 border-slate-200", label: "Trial Gratuito" },
    suspended: { cls: "bg-red-100 text-red-900 border-red-200", label: "Suspenso" },
  };
  const b = badgeMap[mode] || badgeMap.trial;

  const pendingBannerHtml = isPending
    ? `<div data-billing-pending-banner="true" class="rounded-lg border border-teal-200 bg-teal-50/70 px-3 py-2 text-[11px] text-teal-900 flex items-center gap-2">
        <span class="inline-block w-2 h-2 rounded-full bg-teal-600 animate-pulse shrink-0"></span>
        <span>Aguardando confirmação do pagamento. O status será atualizado automaticamente assim que o pagamento for confirmado.</span>
      </div>`
    : "";

  const activatedBannerHtml =
    billingJustActivated && isPaidSubscriptionActive(bs)
      ? `<div data-billing-activated-banner="true" class="rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2 text-[11px] text-emerald-950 font-semibold">
          Pagamento confirmado! Sua assinatura foi ativada automaticamente e todos os recursos do plano já estão liberados.
        </div>`
      : "";

  let detailBlock = "";
  if (mode === "complimentary") {
    const untilFmt = comp.until ? formatBR(comp.until) : "Sem data definida";
    const daysTxt =
      comp.days_remaining !== null && comp.days_remaining !== undefined
        ? `${comp.days_remaining} dia(s) restante(s)`
        : "Prazo indeterminado";
    detailBlock = `
      <div class="rounded-xl border border-indigo-200 bg-indigo-50/70 p-4 space-y-2.5">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="space-y-0.5">
            <div class="text-xs font-bold text-indigo-950">Cortesia / Beta Gratuito Ativo — Sem cobrança</div>
            <div class="text-[11px] text-indigo-900">
              Todos os postos da organização (${limitExempt ? `${bs.station_count} — ilimitado (Superadmin)` : `${bs.station_count} / ${org.max_stations}`}) estão liberados como pagantes ativos, incluindo webhooks HMAC, API Pull e envio automático.
            </div>
          </div>
          ${
            canManage && !limitExempt && !showMigrationPlans
              ? `<button type="button" onclick="abrirMigracaoCortesiaParaAsaas('${containerId}')"
                  class="px-3 py-1.5 rounded-lg bg-white hover:bg-indigo-100 border border-indigo-300 text-indigo-900 text-xs font-semibold cursor-pointer shrink-0">
                  Migrar para plano pago
                </button>`
              : ""
          }
        </div>
        <div class="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-indigo-950">
          <span><strong>Validade da cortesia:</strong> ${esc(untilFmt)} (${esc(daysTxt)})</span>
          ${comp.coupon_code ? `<span><strong>Convite:</strong> <code class="font-mono">${esc(comp.coupon_code)}</code></span>` : ""}
          ${comp.reason ? `<span><strong>Motivo:</strong> ${esc(comp.reason)}</span>` : ""}
        </div>
        ${
          comp.expiring_soon
            ? `<div class="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-[11px] text-amber-950">
                <strong>Aviso de vencimento próximo:</strong> sua Cortesia Beta expira em <strong>${comp.days_remaining} dia(s)</strong> (${esc(untilFmt)}). Você pode migrar antecipadamente para o plano pago para manter suas integrações ativas sem interrupção.
              </div>`
            : ""
        }
        ${
          isPending && asaas.invoice_url && !showPixCard
            ? `<div class="pt-1">
                <a href="${esc(asaas.invoice_url)}" target="_blank" rel="noopener noreferrer"
                  class="inline-flex items-center px-3 py-1.5 rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold">
                  Abrir Fatura Pendente &rarr;
                </a>
              </div>`
            : ""
        }
      </div>
    `;
  } else if (mode === "asaas_active") {
    const cycleLabel = asaas.cycle === "yearly" ? "Anual (-20%)" : "Mensal";
    detailBlock = `
      <div class="rounded-xl border border-emerald-200 bg-emerald-50/70 p-4 flex flex-wrap items-center justify-between gap-3">
        <div class="space-y-1">
          <div class="text-xs font-bold text-emerald-950">Assinatura Recorrente Ativa</div>
          <div class="text-[11px] text-emerald-900">
            Plano <strong class="uppercase">${esc(org.plan)}</strong> (${esc(cycleLabel)}) • Forma de pagamento: <strong>${esc(_formatPaymentMethodLabel(asaas.payment_method))}</strong> • Postos: <strong>${limitExempt ? `${bs.station_count} (ilimitado — Superadmin)` : `${bs.station_count} / ${org.max_stations}`}</strong>
          </div>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          ${
            asaas.invoice_url
              ? `<a href="${esc(asaas.invoice_url)}" target="_blank" rel="noopener noreferrer"
                  class="px-3 py-1.5 rounded-lg bg-white hover:bg-emerald-100 border border-emerald-300 text-emerald-900 text-xs font-semibold">
                  Ver Fatura &rarr;
                </a>`
              : ""
          }
          ${
            canManage && asaas.subscription_id
              ? `<button type="button" onclick="cancelarAssinaturaAsaas()" class="px-3 py-1.5 rounded-lg bg-white hover:bg-red-50 border border-red-200 text-red-700 text-xs font-semibold cursor-pointer">
                  Cancelar Assinatura
                </button>`
              : ""
          }
        </div>
      </div>
    `;
  } else if (mode === "past_due" || mode === "complimentary_expired") {
    detailBlock = `
      <div class="rounded-xl border border-amber-300 bg-amber-50 p-4 space-y-2">
        <div class="text-xs font-bold text-amber-950">
          ${mode === "complimentary_expired" ? "Sua Cortesia Beta expirou" : "Assinatura inadimplente ou suspensa"}
        </div>
        <div class="text-[11px] text-amber-900">
          Suas escalas publicadas e histórico jurídico continuam preservados, mas as integrações automatizadas (webhooks, API Pull e envio automático) retornam <code>HTTP 402</code> até a ativação de um plano pago.
        </div>
        ${
          asaas.invoice_url && !showPixCard
            ? `<div class="pt-1">
                <a href="${esc(asaas.invoice_url)}" target="_blank" rel="noopener noreferrer"
                  class="inline-flex items-center px-3 py-1.5 rounded-lg bg-amber-700 hover:bg-amber-800 text-white text-xs font-semibold">
                  Abrir Fatura Pendente &rarr;
                </a>
              </div>`
            : ""
        }
      </div>
    `;
  } else if (mode === "trial") {
    const trialMsg = org.trial_expired
      ? "Seu período de teste gratuito encerrou."
      : org.trial_ends_at
        ? `Período de teste gratuito ativo até ${formatBR(org.trial_ends_at)} (${org.trial_days_remaining ?? 0} dia(s) restante(s)).`
        : "Organização em período de avaliação (Trial).";
    detailBlock = limitExempt
      ? ""
      : `
      <div class="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-1.5">
        <div class="text-xs font-bold text-slate-900">${esc(trialMsg)}</div>
        <div class="text-[11px] text-slate-600">
          No Trial você já gera escalas 5x2/12x36 e laudos CLT sem cartão. Assine abaixo para liberar Webhooks HMAC-SHA256, API Pull, envio automático e mais postos.
        </div>
        ${
          asaas.invoice_url && !showPixCard
            ? `<div class="pt-1">
                <a href="${esc(asaas.invoice_url)}" target="_blank" rel="noopener noreferrer"
                  class="inline-flex items-center px-3 py-1.5 rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold">
                  Abrir Fatura Gerada &rarr;
                </a>
              </div>`
            : ""
        }
      </div>
    `;
  }

  const superadminExemptHtml = limitExempt
    ? `<div data-superadmin-exempt-banner="true" class="rounded-xl border border-amber-200 bg-amber-50/80 px-3.5 py-2.5 text-[11px] text-amber-950">
        <strong>Acesso Superadmin da Plataforma:</strong> seu usuário é isento do limite de postos por plano e pode criar quantos postos precisar em <strong>Postos &amp; Usuários</strong>. As cotas de plano continuam válidas normalmente para organizações clientes.
      </div>`
    : "";

  const shouldShowPlans =
    !limitExempt && canManage && (bs.show_subscribe_cta || (mode === "complimentary" && showMigrationPlans));

  return `
    <div class="space-y-3 text-xs">
      <div class="flex flex-wrap items-center gap-2">
        <span class="px-2.5 py-0.5 rounded-full border text-[11px] font-bold ${b.cls}">${esc(b.label)}</span>
        <span class="px-2 py-0.5 rounded bg-slate-100 text-slate-800 font-bold uppercase text-[10px]">Plano: ${esc(org.plan || "trial")}</span>
        <span class="text-slate-500 text-[11px]">Postos: <strong>${limitExempt ? `${bs.station_count}</strong> <span class="text-amber-800 font-semibold">(ilimitado — Superadmin)</span>` : `${bs.station_count} / ${org.max_stations}</strong>`}</span>
      </div>
      ${superadminExemptHtml}
      ${activatedBannerHtml}
      ${pendingBannerHtml}
      ${pixCardHtml}
      ${detailBlock}
      ${shouldShowPlans ? _buildBillingPlansHtml(bs, { isMigration: mode === "complimentary", containerId }) : ""}
      ${!limitExempt && !canManage && bs.show_subscribe_cta ? `<div class="text-[11px] text-slate-500">Solicite ao Administrador da organização para concluir a assinatura do plano.</div>` : ""}
    </div>
  `;
}

function renderBillingPanel(containerId = "adminBillingBody", options = {}) {
  const el = document.getElementById(containerId);
  if (!el || !billingStatusCache) return;
  const subEl = document.getElementById("adminBillingSubtitle");
  if (subEl) {
    subEl.textContent = _formatBillingSubtitle(_getAllowedBillingTypes(billingStatusCache));
  }
  el.innerHTML = _buildBillingStatusHtml(billingStatusCache, { ...options, containerId });
}

function abrirMigracaoCortesiaParaAsaas(containerId) {
  if (containerId === "genericModalBody") {
    renderBillingModalContent(true);
  } else {
    renderBillingPanel(containerId, { showMigrationPlans: true });
  }
}

function renderBillingModalContent(showMigrationPlans = false) {
  if (!billingStatusCache) return;
  openGenericModal({
    title: "Plano & Assinatura da Organização",
    bodyHtml: _buildBillingStatusHtml(billingStatusCache, {
      containerId: "genericModalBody",
      showMigrationPlans,
    }),
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Fechar</button>
    `,
    wide: true,
  });
  billingActiveModalMode = "status";
}

async function abrirModalAssinatura(showMigrationPlans = false) {
  const bs = await carregarBillingStatus();
  if (!bs) {
    showToast("Não foi possível carregar o status da assinatura.", "error");
    return;
  }
  renderBillingModalContent(showMigrationPlans);
}

function abrirCheckoutAsaas(planId, cycle) {
  const bs = billingStatusCache;
  const planObj = (bs?.plans || []).find((p) => p.id === planId);
  if (!planObj) return;
  billingJustActivated = false;
  const isYearly = cycle === "yearly";
  const value = isYearly ? planObj.yearly_price : planObj.monthly_price;
  const orgName = bs?.organization?.name || "";
  const defaultEmail = currentUser?.email || "";
  const allowedTypes = _getAllowedBillingTypes(bs);
  const defaultMethod = allowedTypes[0] || "PIX";
  const isSingleMethod = allowedTypes.length === 1;
  const singleMeta = BILLING_METHOD_META[defaultMethod] || BILLING_METHOD_META.PIX;

  const paymentMethodFieldHtml = isSingleMethod
    ? `
        <div>
          <label class="block font-semibold text-slate-700 mb-1">Forma de pagamento</label>
          <input type="hidden" id="asaasPayMethod" value="${esc(defaultMethod)}" />
          <div data-billing-single-method="${esc(defaultMethod)}" class="rounded-lg border border-teal-200 bg-teal-50/50 px-3 py-2 text-xs text-teal-950 flex items-center justify-between gap-2">
            <div>
              <div class="font-bold">${esc(singleMeta.singleTitle)}</div>
              <div class="text-[11px] text-teal-800">${esc(singleMeta.singleDesc)}</div>
            </div>
            ${singleMeta.singleBadge ? `<span class="px-2 py-0.5 rounded-full bg-teal-700 text-white text-[10px] font-bold shrink-0">${esc(singleMeta.singleBadge)}</span>` : ""}
          </div>
        </div>`
    : `
        <div>
          <label class="block font-semibold text-slate-700 mb-1">Forma de pagamento *</label>
          <select id="asaasPayMethod" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white outline-none focus:border-teal-600 font-semibold">
            ${allowedTypes
              .map((bt) => {
                const meta = BILLING_METHOD_META[bt];
                return `<option value="${esc(bt)}">${esc(meta ? meta.optionLabel : bt)}</option>`;
              })
              .join("")}
          </select>
        </div>`;

  openGenericModal({
    title: `Assinar ${planObj.name} — ${isYearly ? "Anual (-20%)" : "Mensal"}`,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <div class="rounded-xl border border-teal-200 bg-teal-50/70 p-3 text-teal-950">
          <div class="font-bold">${esc(planObj.name)} • ${isYearly ? "Ciclo Anual" : "Ciclo Mensal"}</div>
          <div class="mt-0.5">Valor da cobrança recorrente: <strong>${esc(_formatBRL(value))}</strong>${isYearly ? ` (equivale a ${_formatBRL(planObj.yearly_monthly_equivalent)}/mês)` : "/mês"}</div>
        </div>
        ${paymentMethodFieldHtml}
        <div>
          <label class="block font-semibold text-slate-700 mb-1">Nome / Razão Social *</label>
          <input id="asaasPayerName" value="${esc(orgName)}" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          <div>
            <label class="block font-semibold text-slate-700 mb-1">E-mail de cobrança *</label>
            <input id="asaasPayerEmail" type="email" value="${esc(defaultEmail)}" placeholder="financeiro@posto.com.br" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
          </div>
          <div>
            <label class="block font-semibold text-slate-700 mb-1">CPF ou CNPJ *</label>
            <input id="asaasPayerCpfCnpj" required inputmode="numeric" maxlength="18" placeholder="CPF (11 dígitos) ou CNPJ (14 dígitos)" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600 font-mono" />
          </div>
        </div>
        <div id="asaasCheckoutResult" class="hidden"></div>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Fechar</button>
      <button type="button" id="btnConfirmAsaasSub" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Gerar Assinatura</button>
    `,
  });
  billingActiveModalMode = "checkout";

  const payMethodEl = document.getElementById("asaasPayMethod");
  if (payMethodEl) {
    const currentMethod = String(payMethodEl.value || "").trim().toUpperCase();
    if (!allowedTypes.includes(currentMethod)) {
      payMethodEl.value = defaultMethod;
    }
    if (!isSingleMethod) {
      payMethodEl.onchange = () => {
        _clearBillingPixQrState();
        const resBox = document.getElementById("asaasCheckoutResult");
        if (resBox) {
          resBox.innerHTML = "";
          resBox.classList.add("hidden");
        }
        const btn = document.getElementById("btnConfirmAsaasSub");
        if (btn) btn.classList.remove("hidden");
        const box = document.querySelector("#genericModal > div");
        if (box) {
          box.classList.remove("max-w-xl");
          box.classList.add("max-w-md");
        }
        renderBillingPanel("adminBillingBody");
      };
    }
  }

  document.getElementById("btnConfirmAsaasSub").onclick = async () => {
    const btn = document.getElementById("btnConfirmAsaasSub");
    const resBox = document.getElementById("asaasCheckoutResult");
    const rawBillingType = String(document.getElementById("asaasPayMethod")?.value || defaultMethod).trim().toUpperCase();
    const selectedBillingType = allowedTypes.includes(rawBillingType) ? rawBillingType : defaultMethod;
    const payerName = (document.getElementById("asaasPayerName")?.value || "").trim();
    const payerEmail = (document.getElementById("asaasPayerEmail")?.value || "").trim();
    const rawCpfCnpj = (document.getElementById("asaasPayerCpfCnpj")?.value || "").trim();
    const cpfCnpjDigits = rawCpfCnpj.replace(/\D+/g, "");
    if (cpfCnpjDigits.length !== 11 && cpfCnpjDigits.length !== 14) {
      showToast("Informe um CPF (11 dígitos) ou CNPJ (14 dígitos) válido para gerar a assinatura.", "warning", 5000);
      document.getElementById("asaasPayerCpfCnpj")?.focus?.();
      return;
    }
    if (selectedBillingType !== "PIX") {
      _clearBillingPixQrState();
    }
    btn.disabled = true;
    btn.textContent = "Gerando cobrança...";
    try {
      const r = await fetch("/api/billing/asaas/subscribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          plan: planId,
          cycle,
          billing_type: selectedBillingType,
          payer_name: payerName,
          payer_email: payerEmail,
          cpf_cnpj: rawCpfCnpj,
        }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        showToast(extractApiError(data, "Não foi possível iniciar a assinatura."), "error", 6000);
        return;
      }

      const subId = String(data.subscription_id || "").trim();
      const isNativePix = selectedBillingType === "PIX" && _hasUsablePixQr(data.pix_qr);
      if (isNativePix) {
        billingPixQrCache = _normalizePixQrRecord(data.pix_qr, {
          subscription_id: subId,
          plan: data.plan || planId,
          plan_name: data.plan_name || planObj.name,
          cycle: data.cycle || cycle,
          value: data.value ?? value,
          due_date: data.next_due_date || "",
        });
        billingPixQrFetchedSubId = subId;
      } else {
        _clearBillingPixQrState();
        billingPixQrFetchedSubId = subId;
      }

      await carregarBillingStatus({ forceAwaitConfirmation: true, skipPixFetch: true });

      if (isNativePix && billingPixQrCache) {
        showToast("QR Code Pix gerado! Escaneie ou copie o código Pix para ativar sua assinatura automaticamente.", "success", 6000);
        const box = document.querySelector("#genericModal > div");
        if (box) {
          box.classList.remove("max-w-md");
          box.classList.add("max-w-xl");
        }
        if (resBox) {
          resBox.classList.remove("hidden");
          resBox.innerHTML = _buildPixQrCardHtml(billingPixQrCache, {
            fromSubscribe: true,
            fieldId: "pixPayloadCheckout",
            canManage: false,
          });
        }
      } else {
        showToast("Assinatura criada com sucesso! Acesse o link da fatura para concluir o pagamento.", "success", 6000);
        if (resBox) {
          resBox.classList.remove("hidden");
          resBox.innerHTML = `
            <div class="rounded-xl border border-emerald-300 bg-emerald-50 p-3 space-y-2 text-emerald-950">
              <div class="font-bold">Assinatura criada com sucesso!</div>
              <div>Assim que o pagamento for confirmado, todos os postos serão liberados automaticamente. Esta tela atualiza o status sozinha — não é preciso recarregar a página.</div>
              ${
                data.invoice_url
                  ? `<div class="pt-1 flex flex-wrap gap-2">
                      <a href="${esc(data.invoice_url)}" target="_blank" rel="noopener noreferrer"
                        class="inline-flex items-center px-3.5 py-2 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-semibold">
                        Abrir Fatura / Pagar &rarr;
                      </a>
                      <button type="button" data-click-action="copy-text" data-copy-text="${esc(data.invoice_url)}" data-copy-label="Link da fatura copiado!"
                        class="px-3 py-2 rounded-lg bg-white border border-emerald-300 text-emerald-900 text-xs font-semibold cursor-pointer">
                        Copiar Link
                      </button>
                    </div>`
                  : ""
              }
            </div>
          `;
        }
      }
      btn.classList.add("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Gerar Assinatura";
    }
  };
}

async function cancelarAssinaturaAsaas() {
  openGenericModal({
    title: "Cancelar Assinatura Recorrente",
    bodyHtml: `
      <p class="text-xs text-slate-600">
        Ao cancelar a assinatura, futuras cobranças recorrentes serão interrompidas e as integrações automatizadas (webhooks e API Pull) passarão a retornar <code>HTTP 402</code>. Suas escalas publicadas continuam preservadas.
      </p>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Manter Assinatura</button>
      <button type="button" id="btnConfirmCancelAsaas" class="px-4 py-2 rounded-lg text-xs font-semibold bg-red-600 hover:bg-red-700 text-white cursor-pointer">Confirmar Cancelamento</button>
    `,
  });
  document.getElementById("btnConfirmCancelAsaas").onclick = async () => {
    const res = await fetch("/api/billing/asaas/cancel", { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(data, "Erro ao cancelar assinatura."), "error");
      return;
    }
    billingJustActivated = false;
    _clearBillingPixQrState();
    stopBillingStatusPolling();
    closeGenericModal();
    await carregarBillingStatus();
    await carregarAdminDados({ skipBillingFetch: true });
    showToast("Assinatura cancelada.", "warning");
  };
}

/* ===================== PAINEL SUPERADMIN (SAAS GLOBAL) ===================== */

let superadminLaunch = null;
let superadminSupport = { requests: [], counts: {} };
let superadminBetaFeedback = { feedbacks: [], counts: {} };
let superadminOrgs = [];
let superadminWaitlist = { leads: [], pending_count: 0, total_count: 0, counts_by_status: {} };
let superadminBetaCoupons = [];
let superadminCampaigns = [];
let superadminSettings = null;
let superadminLegalLogs = [];
let currentSuperadminTab = "launch";
let launchQuickFilter = "all";
let launchStageFilter = "";
let supportOrgFilterId = null;
let supportOrgFilterName = "";

const _SUPPORT_CATEGORY_LABELS = {
  setup: "Configuração (Setup)",
  escala: "Escala",
  cobranca: "Cobrança",
  bug: "Problema / Bug",
  duvida: "Dúvida",
};

const _SUPPORT_STATUS_META = {
  open: { label: "Aberto", cls: "bg-red-100 text-red-900 border-red-200" },
  in_progress: { label: "Em andamento", cls: "bg-amber-100 text-amber-900 border-amber-200" },
  resolved: { label: "Resolvido", cls: "bg-emerald-100 text-emerald-900 border-emerald-200" },
};

const _LAUNCH_STAGE_META = [
  { key: "sem_turnos", label: "Sem turnos", short: "1. Turnos", cls: "bg-slate-100 text-slate-800 border-slate-300" },
  { key: "sem_frentistas", label: "Sem frentistas", short: "2. Equipe", cls: "bg-slate-100 text-slate-800 border-slate-300" },
  { key: "sem_escala", label: "Sem escala", short: "3. Gerar", cls: "bg-amber-100 text-amber-900 border-amber-200" },
  { key: "so_rascunho", label: "Só rascunho", short: "4. Rascunho", cls: "bg-amber-100 text-amber-900 border-amber-300" },
  { key: "escala_publicada", label: "Escala publicada", short: "5. Publicada", cls: "bg-teal-100 text-teal-900 border-teal-200" },
  { key: "equipe_conectada", label: "Equipe conectada", short: "6. /equipe", cls: "bg-emerald-100 text-emerald-900 border-emerald-200" },
];

const _LAUNCH_BILLING_META = {
  paying_asaas: { label: "Assinatura Ativa", cls: "bg-emerald-100 text-emerald-900 border-emerald-200" },
  checkout_pending: { label: "Pagamento Pendente", cls: "bg-amber-100 text-amber-900 border-amber-300" },
  complimentary: { label: "Cortesia Beta", cls: "bg-indigo-100 text-indigo-900 border-indigo-200" },
  complimentary_expired: { label: "Cortesia Expirada", cls: "bg-orange-100 text-orange-900 border-orange-200" },
  trial: { label: "Em Trial", cls: "bg-sky-100 text-sky-900 border-sky-200" },
  trial_expired: { label: "Trial Expirado", cls: "bg-orange-100 text-orange-900 border-orange-300" },
  past_due: { label: "Inadimplente", cls: "bg-orange-100 text-orange-950 border-orange-300" },
  suspended: { label: "Suspensa", cls: "bg-red-100 text-red-900 border-red-200" },
  active_manual: { label: "Ativa", cls: "bg-emerald-100 text-emerald-900 border-emerald-200" },
};

function switchSuperadminTab(tab) {
  currentSuperadminTab = tab;
  ["launch", "support", "feedback", "orgs", "waitlist", "beta", "campaigns", "settings"].forEach((t) => {
    const btn = document.getElementById(`saTab-${t}`);
    const panel = document.getElementById(`saPanel-${t}`);
    if (panel) panel.classList.toggle("hidden", t !== tab);
    if (btn) {
      btn.classList.toggle("bg-white", t === tab);
      btn.classList.toggle("text-slate-900", t === tab);
      btn.classList.toggle("shadow-xs", t === tab);
      btn.classList.toggle("text-slate-600", t !== tab);
    }
  });
}

async function carregarSuperadminDados() {
  if (!isSuperadminUser()) return;
  const [launchRes, supRes, fbRes, orgRes, wlRes, betaRes, campRes, setRes, legRes] = await Promise.all([
    fetch("/api/superadmin/launch-overview", noCache),
    fetch("/api/superadmin/support-requests", noCache),
    fetch("/api/superadmin/beta-feedback", noCache),
    fetch("/api/superadmin/organizations", noCache),
    fetch("/api/superadmin/waitlist", noCache),
    fetch("/api/superadmin/beta-coupons", noCache),
    fetch("/api/superadmin/campaigns", noCache),
    fetch("/api/superadmin/settings", noCache),
    fetch("/api/superadmin/legal-acceptances", noCache),
  ]);
  if (launchRes.ok) {
    const d = await launchRes.json();
    if (d && !Array.isArray(d)) superadminLaunch = d;
  }
  if (supRes.ok) {
    const d = await supRes.json();
    if (d && !Array.isArray(d)) superadminSupport = d;
  }
  if (fbRes.ok) {
    const d = await fbRes.json();
    if (d && !Array.isArray(d)) superadminBetaFeedback = d;
  }
  if (orgRes.ok) superadminOrgs = await orgRes.json();
  if (wlRes.ok) superadminWaitlist = await wlRes.json();
  if (betaRes.ok) superadminBetaCoupons = await betaRes.json();
  if (campRes.ok) superadminCampaigns = await campRes.json();
  if (setRes.ok) superadminSettings = await setRes.json();
  if (legRes.ok) superadminLegalLogs = await legRes.json();

  renderSuperadminLaunch();
  renderSuperadminSupport();
  renderSuperadminBetaFeedback();
  renderSuperadminOrgs();
  renderSuperadminWaitlist();
  renderSuperadminBetaCoupons();
  renderSuperadminCampaigns();
  renderSuperadminSettings();
  renderSuperadminLegalAcceptances();
  switchSuperadminTab(currentSuperadminTab);
}

function setLaunchQuickFilter(filter) {
  launchQuickFilter = filter || "all";
  renderSuperadminLaunch();
}

function toggleLaunchStageFilter(stage) {
  launchStageFilter = launchStageFilter === stage ? "" : stage;
  renderSuperadminLaunch();
}

function abrirContaDoLancamento(orgId) {
  const client = (superadminLaunch?.clients || []).find((c) => Number(c.id) === Number(orgId));
  const searchEl = document.getElementById("saOrgSearch");
  if (searchEl) searchEl.value = client ? client.name : "";
  renderSuperadminOrgs();
  switchSuperadminTab("orgs");
}

function abrirChamadosDaOrg(orgId) {
  const client = (superadminLaunch?.clients || []).find((c) => Number(c.id) === Number(orgId));
  supportOrgFilterId = orgId ? Number(orgId) : null;
  supportOrgFilterName = client ? client.name : "";
  renderSuperadminSupport();
  switchSuperadminTab("support");
}

function renderSuperadminLaunch() {
  const kpiEl = document.getElementById("saLaunchKpiGrid");
  const funnelEl = document.getElementById("saLaunchFunnelGrid");
  const filtersEl = document.getElementById("saLaunchQuickFilters");
  const listEl = document.getElementById("saLaunchClientsList");
  const stageChipEl = document.getElementById("saLaunchStageActiveChip");
  if (!kpiEl || !funnelEl || !listEl) return;

  const data = superadminLaunch && !Array.isArray(superadminLaunch) ? superadminLaunch : null;
  const s = (data && data.summary) || {};
  const funnel = (data && data.setup_funnel) || {};
  const clients = Array.isArray(data && data.clients) ? data.clients : [];

  const total = Number(s.clients_total ?? clients.length);
  const limit = Number(s.signup_org_limit ?? 0);
  const quotaSub = limit > 0
    ? `Lote: ${total} / ${limit} (${s.signup_spots_remaining ?? Math.max(0, limit - total)} livre(s))`
    : "Sem limite público";
  const inSetup = Number(s.clients_in_setup ?? 0);
  const activated = Number(s.clients_activated ?? 0);
  const activationPct = total > 0 ? Math.round((activated / total) * 100) : 0;
  const crewLinks = Number(s.crew_active_links ?? 0);
  const ackRate = s.crew_ack_rate_pct !== null && s.crew_ack_rate_pct !== undefined ? `${s.crew_ack_rate_pct}%` : "—";
  const paying = Number(s.clients_paying_asaas ?? 0);
  const comp = Number(s.clients_complimentary ?? 0);
  const compExp = Number(s.clients_complimentary_expiring_soon ?? 0);
  const trial = Number(s.clients_trial ?? 0);
  const trialExp = Number(s.clients_trial_expired ?? 0);
  const pastDue = Number(s.clients_past_due ?? 0);
  const checkoutPend = Number(s.clients_checkout_pending ?? 0);
  const wlPending = Number(s.waitlist_pending ?? 0);
  const supOpen = Number(s.support_open ?? 0);
  const sup7d = Number(s.support_total_7d ?? 0);
  const fbCount = Number(s.beta_feedback_count ?? 0);
  const fbAvg = s.beta_feedback_avg_rating !== null && s.beta_feedback_avg_rating !== undefined ? `${Number(s.beta_feedback_avg_rating).toFixed(1)}/5` : "—";

  kpiEl.innerHTML = `
    <div class="bg-white rounded-xl border border-slate-200 p-4">
      <div class="text-[11px] font-semibold uppercase text-slate-500">Clientes Atuais</div>
      <div class="font-display text-2xl font-extrabold text-slate-900 mt-1">${total}</div>
      <div class="text-[11px] text-slate-500 mt-1">${esc(quotaSub)}</div>
    </div>
    <div class="bg-white rounded-xl border border-amber-200 p-4">
      <div class="text-[11px] font-semibold uppercase text-amber-700">Em Setup</div>
      <div class="font-display text-2xl font-extrabold text-amber-800 mt-1">${inSetup}</div>
      <div class="text-[11px] text-amber-800/80 mt-1">Sem escala publicada</div>
    </div>
    <div class="bg-white rounded-xl border border-emerald-200 p-4">
      <div class="text-[11px] font-semibold uppercase text-emerald-700">Ativados</div>
      <div class="font-display text-2xl font-extrabold text-emerald-800 mt-1">${activated} <span class="text-xs font-bold text-emerald-700">(${activationPct}%)</span></div>
      <div class="text-[11px] text-slate-500 mt-1">${crewLinks} link(s) /equipe • ciência ${esc(ackRate)}</div>
    </div>
    <div class="bg-white rounded-xl border border-indigo-200 p-4">
      <div class="text-[11px] font-semibold uppercase text-indigo-700">Comercial</div>
      <div class="font-display text-2xl font-extrabold text-indigo-900 mt-1">${paying} <span class="text-xs font-semibold text-slate-500">pagante(s)</span></div>
      <div class="text-[10px] text-slate-600 mt-1 leading-snug">
        Cortesia: <strong>${comp}</strong>${compExp ? ` (${compExp} venc.)` : ""} • Trial: <strong>${trial}</strong>${trialExp ? ` (${trialExp} exp.)` : ""}${pastDue || checkoutPend ? ` • Pend./Inad.: <strong>${pastDue + checkoutPend}</strong>` : ""}
      </div>
    </div>
    <button type="button" onclick="switchSuperadminTab('waitlist')" class="text-left bg-white hover:bg-amber-50/40 rounded-xl border border-slate-200 p-4 transition cursor-pointer">
      <div class="text-[11px] font-semibold uppercase text-slate-500">Fila de Espera</div>
      <div class="font-display text-2xl font-extrabold ${wlPending > 0 ? "text-amber-700" : "text-slate-900"} mt-1">${wlPending}</div>
      <div class="text-[11px] text-teal-700 font-semibold mt-1">Pendente(s) &rarr;</div>
    </button>
    <button type="button" onclick="switchSuperadminTab('support')" class="text-left bg-white hover:bg-red-50/40 rounded-xl border ${supOpen > 0 ? "border-red-300" : "border-slate-200"} p-4 transition cursor-pointer">
      <div class="text-[11px] font-semibold uppercase ${supOpen > 0 ? "text-red-700" : "text-slate-500"}">Suporte Aberto</div>
      <div class="font-display text-2xl font-extrabold ${supOpen > 0 ? "text-red-700" : "text-slate-900"} mt-1">${supOpen}</div>
      <div class="text-[11px] text-slate-500 mt-1">${sup7d} chamado(s) nos últimos 7d &rarr;</div>
    </button>
    <button type="button" onclick="switchSuperadminTab('feedback')" class="text-left bg-white hover:bg-teal-50/40 rounded-xl border border-teal-200 p-4 transition cursor-pointer">
      <div class="text-[11px] font-semibold uppercase text-teal-700">Feedback Beta</div>
      <div class="font-display text-2xl font-extrabold text-teal-900 mt-1">${fbCount}</div>
      <div class="text-[11px] text-slate-600 mt-1">Média: <strong>${esc(fbAvg)}</strong> &rarr;</div>
    </button>
  `;

  funnelEl.innerHTML = _LAUNCH_STAGE_META
    .map((st) => {
      const count = Number(funnel[st.key] ?? 0);
      const pct = total > 0 ? Math.round((count / total) * 100) : 0;
      const active = launchStageFilter === st.key;
      return `
        <button type="button" onclick="toggleLaunchStageFilter('${st.key}')"
          class="sa-funnel-step ${active ? "active" : ""} text-left rounded-xl border border-slate-200 bg-slate-50/60 hover:bg-slate-100/80 p-3 cursor-pointer">
          <div class="text-[10px] font-bold uppercase tracking-wide text-slate-500">${esc(st.short)}</div>
          <div class="font-display text-xl font-extrabold text-slate-900 mt-0.5">${count} <span class="text-[11px] font-semibold text-slate-400">(${pct}%)</span></div>
          <div class="text-[11px] font-medium text-slate-700 mt-0.5 truncate">${esc(st.label)}</div>
        </button>
      `;
    })
    .join("");

  if (stageChipEl) {
    const activeStage = _LAUNCH_STAGE_META.find((st) => st.key === launchStageFilter);
    if (activeStage) {
      stageChipEl.innerHTML = `
        <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-teal-50 border border-teal-200 text-teal-900 text-[11px] font-semibold">
          <span>Etapa: ${esc(activeStage.label)}</span>
          <button type="button" onclick="toggleLaunchStageFilter('')" class="font-bold hover:underline cursor-pointer">&times;</button>
        </span>
      `;
      stageChipEl.classList.remove("hidden");
    } else {
      stageChipEl.innerHTML = "";
      stageChipEl.classList.add("hidden");
    }
  }

  const attentionCount = clients.filter((c) => c.needs_attention).length;
  const setupCount = clients.filter((c) => Number(c.published_schedules_count || 0) === 0).length;
  const activatedCount = clients.filter((c) => Number(c.published_schedules_count || 0) > 0).length;
  const payingCount = clients.filter((c) => c.billing_bucket === "paying_asaas").length;

  if (filtersEl) {
    const chips = [
      { key: "attention", label: `Precisam de atenção (${attentionCount})` },
      { key: "setup", label: `Em setup (${setupCount})` },
      { key: "activated", label: `Ativados (${activatedCount})` },
      { key: "paying", label: `Pagantes (${payingCount})` },
      { key: "all", label: `Todos (${clients.length})` },
    ];
    filtersEl.innerHTML = chips
      .map(
        (ch) => `
        <button type="button" onclick="setLaunchQuickFilter('${ch.key}')"
          class="sa-filter-chip ${launchQuickFilter === ch.key ? "active" : "bg-white text-slate-700 border-slate-300 hover:bg-slate-100"} px-3 py-1 rounded-full border text-xs font-semibold cursor-pointer">
          ${esc(ch.label)}
        </button>`
      )
      .join("");
  }

  const q = (document.getElementById("saLaunchSearch")?.value || "").trim().toLowerCase();
  const filtered = clients.filter((c) => {
    if (launchStageFilter && c.setup_stage !== launchStageFilter) return false;
    if (launchQuickFilter === "attention" && !c.needs_attention) return false;
    if (launchQuickFilter === "setup" && Number(c.published_schedules_count || 0) > 0) return false;
    if (launchQuickFilter === "activated" && Number(c.published_schedules_count || 0) === 0) return false;
    if (launchQuickFilter === "paying" && c.billing_bucket !== "paying_asaas") return false;
    if (!q) return true;
    const hay = `${c.name} ${c.admin_name || ""} ${c.admin_email || ""} ${c.setup_stage || ""} ${c.billing_bucket || ""} ${(c.attention_reasons || []).join(" ")}`.toLowerCase();
    return hay.includes(q);
  });

  if (!filtered.length) {
    listEl.innerHTML = `<div class="text-xs text-slate-500 py-6 text-center">Nenhum cliente encontrado com os filtros selecionados.</div>`;
    return;
  }

  const stageMap = Object.fromEntries(_LAUNCH_STAGE_META.map((st) => [st.key, st]));
  listEl.innerHTML = filtered
    .map((c) => {
      const stageMeta = stageMap[c.setup_stage] || { label: c.setup_stage || "—", cls: "bg-slate-100 text-slate-700 border-slate-200" };
      const billMeta = _LAUNCH_BILLING_META[c.billing_bucket] || { label: c.billing_label || c.status || "—", cls: "bg-slate-100 text-slate-700 border-slate-200" };
      const reasons = Array.isArray(c.attention_reasons) ? c.attention_reasons : [];
      const mailtoHref = c.admin_email
        ? `mailto:${esc(c.admin_email)}?subject=${encodeURIComponent(`Escala Legal — Acompanhamento (${c.name})`)}`
        : "";
      return `
        <div class="rounded-xl border ${c.needs_attention ? "border-amber-300 bg-amber-50/35" : "border-slate-200 bg-slate-50/60"} p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3 text-xs">
          <div class="space-y-1.5 min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-display text-sm font-bold text-slate-900">#${c.id} • ${esc(c.name)}</span>
              <span class="px-2 py-0.5 rounded-full border text-[10px] font-bold ${billMeta.cls}">${esc(billMeta.label)}</span>
              <span class="px-2 py-0.5 rounded-full border text-[10px] font-bold ${stageMeta.cls}">${esc(stageMeta.label)}</span>
              ${c.has_beta_feedback && c.beta_feedback_rating ? `<button type="button" onclick="switchSuperadminTab('feedback')" class="px-2 py-0.5 rounded-full bg-teal-50 border border-teal-300 text-teal-900 text-[10px] font-bold cursor-pointer">★ ${c.beta_feedback_rating}/5 Beta</button>` : ""}
              ${c.open_support_count > 0 ? `<span class="px-2 py-0.5 rounded-full bg-red-600 text-white text-[10px] font-bold">${c.open_support_count} chamado(s)</span>` : ""}
            </div>
            ${
              reasons.length
                ? `<div class="flex flex-wrap items-center gap-1.5">
                    ${reasons.map((r) => `<span class="px-2 py-0.5 rounded bg-amber-100 text-amber-950 border border-amber-200 text-[10px] font-semibold">⚠ ${esc(r)}</span>`).join("")}
                  </div>`
                : ""
            }
            <div class="text-slate-600 flex flex-wrap gap-x-3 gap-y-0.5">
              <span><strong>Postos:</strong> ${c.stations_count}</span>
              <span><strong>Turnos:</strong> ${c.shifts_count}</span>
              <span><strong>Frentistas:</strong> ${c.employees_count}</span>
              <span><strong>Escalas:</strong> ${c.published_schedules_count} pub. / ${c.draft_schedules_count} rasc.</span>
              <span><strong>Cadastro:</strong> ${c.created_at ? `${esc(formatBR(c.created_at))} (${c.days_since_signup}d)` : "—"}</span>
            </div>
            <div class="text-[11px] text-slate-500 flex flex-wrap gap-x-3 gap-y-0.5">
              <span><strong>Admin:</strong> ${esc(c.admin_name || "—")}${c.admin_email ? ` (${esc(c.admin_email)})` : ""}</span>
              <span><strong>Último login:</strong> ${c.last_login_at ? esc(formatDateTimeBR(c.last_login_at)) : "Nunca"}</span>
              <span><strong>Última escala:</strong> ${c.last_schedule_at ? esc(formatDateTimeBR(c.last_schedule_at)) : "—"}</span>
              ${c.feedback_email_sent_at ? `<span class="text-teal-700 font-semibold"><strong>Convite feedback:</strong> ${esc(formatDateTimeBR(c.feedback_email_sent_at))}</span>` : ""}
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-2 shrink-0">
            ${
              !c.has_beta_feedback
                ? `<button type="button" onclick="enviarEmailFeedbackOrg(${c.id})" class="px-2.5 py-1.5 rounded-lg bg-teal-50 hover:bg-teal-100 border border-teal-300 text-teal-900 font-semibold cursor-pointer">${c.feedback_email_sent_at ? "Reenviar feedback" : "Pedir feedback"}</button>`
                : ""
            }
            ${
              mailtoHref
                ? `<a href="${mailtoHref}" class="px-2.5 py-1.5 rounded-lg bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 font-semibold">E-mail</a>`
                : ""
            }
            <button type="button" onclick="abrirContaDoLancamento(${c.id})" class="px-2.5 py-1.5 rounded-lg bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 font-semibold cursor-pointer">Ver conta</button>
            <button type="button" onclick="abrirChamadosDaOrg(${c.id})" class="px-2.5 py-1.5 rounded-lg ${c.open_support_count > 0 ? "bg-red-50 hover:bg-red-100 border-red-200 text-red-800" : "bg-white hover:bg-slate-100 border-slate-300 text-slate-800"} border font-semibold cursor-pointer">Ver chamados</button>
          </div>
        </div>
      `;
    })
    .join("");
}

const _BETA_FEEDBACK_INTENT_META = {
  sim: { label: "Sim, assinaria", cls: "bg-emerald-100 text-emerald-900 border-emerald-300" },
  talvez: { label: "Talvez", cls: "bg-amber-100 text-amber-900 border-amber-300" },
  nao: { label: "Não assinaria", cls: "bg-red-100 text-red-900 border-red-300" },
};

const _BETA_FEEDBACK_TRIGGER_LABELS = {
  first_publish: "1ª escala publicada",
  trial_ending: "Contagem regressiva",
  trial_expired: "Fim do teste/cortesia",
  manual: "Botão no menu",
  email_link: "Link no e-mail",
};

async function enviarEmailFeedbackOrg(orgId) {
  const res = await fetch(`/api/superadmin/organizations/${orgId}/send-feedback-email`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Não foi possível enviar o pedido de feedback."), "error");
    return;
  }
  const sent = Number(body.sent_count || 0);
  if (sent > 0) {
    showToast(`Pedido de feedback enviado para ${sent} e-mail(s) da organização.`, "success", 5500);
  } else {
    showToast("Convite registrado, mas o envio de e-mail não foi confirmado (verifique a configuração de e-mail).", "warning", 6500);
  }
  await carregarSuperadminDados();
}

function renderSuperadminBetaFeedback() {
  const listEl = document.getElementById("saFeedbackList");
  const kpiEl = document.getElementById("saFeedbackKpiGrid");
  const badgeEl = document.getElementById("saFeedbackCountBadge");
  if (!listEl) return;

  const data = superadminBetaFeedback && !Array.isArray(superadminBetaFeedback) ? superadminBetaFeedback : { feedbacks: [], counts: {} };
  const items = Array.isArray(data.feedbacks) ? data.feedbacks : [];
  const counts = data.counts || {};
  const total = Number(counts.total ?? items.length);
  const avg = counts.avg_rating !== null && counts.avg_rating !== undefined ? `${Number(counts.avg_rating).toFixed(1)}/5` : "—";
  const sim = Number(counts.sim ?? items.filter((f) => f.would_subscribe === "sim").length);
  const talvez = Number(counts.talvez ?? items.filter((f) => f.would_subscribe === "talvez").length);
  const nao = Number(counts.nao ?? items.filter((f) => f.would_subscribe === "nao").length);
  const orgsResp = Number(counts.orgs_responded ?? 0);
  const orgsPend = Number(counts.orgs_pending ?? 0);

  if (badgeEl) {
    badgeEl.textContent = String(total);
    badgeEl.classList.toggle("hidden", total === 0);
  }

  if (kpiEl) {
    kpiEl.innerHTML = `
      <div class="bg-white rounded-xl border border-slate-200 p-3.5">
        <div class="text-[11px] font-semibold uppercase text-slate-500">Respostas</div>
        <div class="font-display text-2xl font-extrabold text-slate-900 mt-0.5">${total}</div>
      </div>
      <div class="bg-white rounded-xl border border-teal-200 p-3.5">
        <div class="text-[11px] font-semibold uppercase text-teal-700">Nota Média</div>
        <div class="font-display text-2xl font-extrabold text-teal-900 mt-0.5">${esc(avg)}</div>
      </div>
      <div class="bg-white rounded-xl border border-emerald-200 p-3.5">
        <div class="text-[11px] font-semibold uppercase text-emerald-700">Intenção</div>
        <div class="text-xs font-bold text-slate-800 mt-1.5">Sim: ${sim} • Talvez: ${talvez} • Não: ${nao}</div>
      </div>
      <div class="bg-white rounded-xl border border-slate-200 p-3.5">
        <div class="text-[11px] font-semibold uppercase text-slate-500">Cobertura Beta</div>
        <div class="text-xs font-bold text-slate-800 mt-1.5">${orgsResp} respondida(s) • ${orgsPend} pendente(s)</div>
      </div>
    `;
  }

  const intentFilter = (document.getElementById("saFeedbackIntentFilter")?.value || "").trim().toLowerCase();
  const q = (document.getElementById("saFeedbackSearch")?.value || "").trim().toLowerCase();

  const filtered = items.filter((f) => {
    if (intentFilter && f.would_subscribe !== intentFilter) return false;
    if (!q) return true;
    const hay = `${f.organization_name || ""} ${f.station_name || ""} ${f.respondent_name || ""} ${f.respondent_email || ""} ${f.best_part || ""} ${f.improvement_or_blocker || ""} ${f.admin_notes || ""}`.toLowerCase();
    return hay.includes(q);
  });

  if (!filtered.length) {
    listEl.innerHTML = `<div class="text-xs text-slate-500 py-6 text-center">Nenhum feedback encontrado com os filtros selecionados.</div>`;
    return;
  }

  listEl.innerHTML = filtered
    .map((f) => {
      const intentMeta = _BETA_FEEDBACK_INTENT_META[f.would_subscribe] || { label: f.would_subscribe || "—", cls: "bg-slate-100 text-slate-700 border-slate-200" };
      const triggerLbl = _BETA_FEEDBACK_TRIGGER_LABELS[f.trigger_context] || f.trigger_context || "manual";
      const stars = `${"★".repeat(Number(f.rating || 0))}${"☆".repeat(Math.max(0, 5 - Number(f.rating || 0)))}`;
      return `
        <div class="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2.5 text-xs">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-display text-sm font-bold text-slate-900">#${f.id} • ${esc(f.organization_name || "Organização removida")}</span>
              ${f.station_name ? `<span class="text-[11px] text-slate-500">(${esc(f.station_name)})</span>` : ""}
              <span class="px-2 py-0.5 rounded-full bg-teal-50 border border-teal-300 text-teal-900 font-bold text-[11px]">${stars} ${f.rating}/5</span>
              <span class="px-2 py-0.5 rounded-full border text-[10px] font-bold ${intentMeta.cls}">${esc(intentMeta.label)}</span>
              <span class="px-2 py-0.5 rounded-full bg-white border border-slate-200 text-slate-600 text-[10px] font-semibold">${esc(triggerLbl)}</span>
            </div>
            <div class="text-[11px] text-slate-500">${esc(formatDateTimeBR(f.created_at))}</div>
          </div>
          <div class="text-[11px] text-slate-600">
            <strong>Respondente:</strong> ${esc(f.respondent_name || "—")}${f.respondent_email ? ` (${esc(f.respondent_email)})` : ""}
          </div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            <div class="rounded-lg bg-white border border-slate-200 p-2.5">
              <div class="text-[10px] font-bold uppercase text-emerald-700 mb-1">O que mais ajudou</div>
              <div class="text-slate-800 whitespace-pre-wrap">${esc(f.best_part || "—")}</div>
            </div>
            <div class="rounded-lg bg-white border border-slate-200 p-2.5">
              <div class="text-[10px] font-bold uppercase text-amber-700 mb-1">O que travou ou faltou</div>
              <div class="text-slate-800 whitespace-pre-wrap">${esc(f.improvement_or_blocker || "—")}</div>
            </div>
          </div>
          <div class="flex flex-col sm:flex-row sm:items-center gap-2 pt-1">
            <input id="saFbNotes-${f.id}" type="text" value="${esc(f.admin_notes || "")}" placeholder="Notas internas do acompanhamento..."
              class="flex-1 bg-white border border-slate-300 rounded-lg px-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-teal-500" />
            <div class="flex items-center gap-1.5 shrink-0">
              <button type="button" onclick="salvarNotasFeedbackBetaSuperadmin(${f.id})"
                class="px-3 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold cursor-pointer">Salvar nota</button>
              <button type="button" onclick="excluirFeedbackBetaSuperadmin(${f.id})"
                class="px-2.5 py-1.5 rounded-lg bg-white hover:bg-red-50 border border-red-200 text-red-700 text-xs font-semibold cursor-pointer">Excluir</button>
            </div>
          </div>
        </div>
      `;
    })
    .join("");
}

async function salvarNotasFeedbackBetaSuperadmin(feedbackId) {
  const notesEl = document.getElementById(`saFbNotes-${feedbackId}`);
  const admin_notes = (notesEl?.value || "").trim();
  const res = await fetch(`/api/superadmin/beta-feedback/${feedbackId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ admin_notes }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao salvar nota interna."), "error");
    return;
  }
  showToast("Nota interna salva.", "success");
  await carregarSuperadminDados();
}

async function excluirFeedbackBetaSuperadmin(feedbackId) {
  openConfirmModal({
    title: "Excluir feedback do beta?",
    message: "Esta ação remove definitivamente a resposta selecionada.",
    confirmLabel: "Excluir",
    danger: true,
    onConfirm: async () => {
      const res = await fetch(`/api/superadmin/beta-feedback/${feedbackId}`, { method: "DELETE" });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        showToast(extractApiError(body, "Erro ao excluir feedback."), "error");
        return;
      }
      showToast("Feedback excluído.", "info");
      await carregarSuperadminDados();
    },
  });
}

function limparFiltroOrgSuporte() {
  supportOrgFilterId = null;
  supportOrgFilterName = "";
  renderSuperadminSupport();
}

function _buildSupportWhatsappUrl(rawPhone, name, subject) {
  const digits = String(rawPhone || "").replace(/\D+/g, "");
  if (digits.length < 8) return "";
  const normalized = digits.length === 10 || digits.length === 11 ? `55${digits}` : digits;
  const greeting = `Olá${name ? ` ${name}` : ""}! Aqui é o suporte do Escala Legal sobre o seu chamado${subject ? ` "${subject}"` : ""}.`;
  return `https://wa.me/${normalized}?text=${encodeURIComponent(greeting)}`;
}

function renderSuperadminSupport() {
  const data = superadminSupport && !Array.isArray(superadminSupport) ? superadminSupport : { requests: [], counts: {} };
  const requests = Array.isArray(data.requests) ? data.requests : [];
  const counts = data.counts || {};
  const openCount = Number(counts.open ?? requests.filter((r) => r.status === "open").length);
  const inProgressCount = Number(counts.in_progress ?? requests.filter((r) => r.status === "in_progress").length);
  const resolvedCount = Number(counts.resolved ?? requests.filter((r) => r.status === "resolved").length);
  const last7d = Number(counts.last_7d ?? 0);
  const last30d = Number(counts.last_30d ?? 0);
  const activeCount = openCount + inProgressCount;

  const badgeEl = document.getElementById("saSupportOpenBadge");
  if (badgeEl) {
    badgeEl.textContent = String(activeCount);
    badgeEl.classList.toggle("hidden", activeCount <= 0);
  }

  const kpiEl = document.getElementById("saSupportKpiGrid");
  if (kpiEl) {
    kpiEl.innerHTML = `
      <div class="bg-white rounded-xl border border-red-200 p-4"><div class="text-[11px] font-semibold uppercase text-red-700">Abertos</div><div class="font-display text-2xl font-extrabold text-red-800 mt-1">${openCount}</div></div>
      <div class="bg-white rounded-xl border border-amber-200 p-4"><div class="text-[11px] font-semibold uppercase text-amber-700">Em Andamento</div><div class="font-display text-2xl font-extrabold text-amber-800 mt-1">${inProgressCount}</div></div>
      <div class="bg-white rounded-xl border border-emerald-200 p-4"><div class="text-[11px] font-semibold uppercase text-emerald-700">Resolvidos</div><div class="font-display text-2xl font-extrabold text-emerald-800 mt-1">${resolvedCount}</div></div>
      <div class="bg-white rounded-xl border border-slate-200 p-4"><div class="text-[11px] font-semibold uppercase text-slate-500">Últimos 7 dias</div><div class="font-display text-2xl font-extrabold text-slate-900 mt-1">${last7d}</div><div class="text-[11px] text-slate-500 mt-0.5">30 dias: ${last30d}</div></div>
    `;
  }

  const orgChipEl = document.getElementById("saSupportOrgFilterChip");
  if (orgChipEl) {
    if (supportOrgFilterId) {
      orgChipEl.innerHTML = `
        <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-teal-50 border border-teal-200 text-teal-900 text-[11px] font-semibold">
          <span>Org: ${esc(supportOrgFilterName || `#${supportOrgFilterId}`)}</span>
          <button type="button" onclick="limparFiltroOrgSuporte()" class="font-bold hover:underline cursor-pointer">&times;</button>
        </span>
      `;
      orgChipEl.classList.remove("hidden");
    } else {
      orgChipEl.innerHTML = "";
      orgChipEl.classList.add("hidden");
    }
  }

  const listEl = document.getElementById("saSupportList");
  if (!listEl) return;

  const statusFilter = (document.getElementById("saSupportStatusFilter")?.value || "").trim().toLowerCase();
  const catFilter = (document.getElementById("saSupportCategoryFilter")?.value || "").trim().toLowerCase();
  const q = (document.getElementById("saSupportSearch")?.value || "").trim().toLowerCase();

  const filtered = requests.filter((r) => {
    if (supportOrgFilterId && Number(r.organization_id) !== Number(supportOrgFilterId)) return false;
    if (statusFilter && r.status !== statusFilter) return false;
    if (catFilter && r.category !== catFilter) return false;
    if (!q) return true;
    const hay = `${r.requester_name} ${r.requester_email} ${r.requester_phone} ${r.organization_name} ${r.station_name} ${r.subject} ${r.message} ${r.admin_notes || ""} ${r.category}`.toLowerCase();
    return hay.includes(q);
  });

  if (!filtered.length) {
    listEl.innerHTML = `<div class="text-xs text-slate-500 py-6 text-center">Nenhum chamado de suporte encontrado.</div>`;
    return;
  }

  listEl.innerHTML = filtered
    .map((r) => {
      const st = _SUPPORT_STATUS_META[r.status] || _SUPPORT_STATUS_META.open;
      const catLbl = _SUPPORT_CATEGORY_LABELS[r.category] || r.category || "Dúvida";
      const waUrl = _buildSupportWhatsappUrl(r.requester_phone, r.requester_name, r.subject);
      const borderCls = r.status === "open"
        ? "border-red-200 bg-red-50/25"
        : r.status === "in_progress"
          ? "border-amber-200 bg-amber-50/30"
          : "border-slate-200 bg-slate-50/60";
      return `
        <div class="rounded-xl border ${borderCls} p-4 flex flex-col lg:flex-row lg:items-start justify-between gap-3 text-xs">
          <div class="space-y-1.5 min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-display text-sm font-bold text-slate-900">#${r.id} • ${esc(r.subject)}</span>
              <span class="px-2 py-0.5 rounded-full border text-[10px] font-bold uppercase ${st.cls}">${esc(st.label)}</span>
              ${r.priority === "high" ? `<span class="px-2 py-0.5 rounded-full bg-red-600 text-white text-[10px] font-bold uppercase">Alta prioridade</span>` : ""}
              <span class="px-2 py-0.5 rounded bg-slate-200 text-slate-800 text-[10px] font-bold">${esc(catLbl)}</span>
              ${r.context_view ? `<span class="px-2 py-0.5 rounded bg-white border border-slate-200 text-slate-600 text-[10px] font-mono">${esc(r.context_view)}</span>` : ""}
            </div>
            <div class="text-slate-600 flex flex-wrap items-center gap-x-3 gap-y-1">
              <span><strong>Solicitante:</strong> ${esc(r.requester_name)}</span>
              <span><strong>Org:</strong> ${esc(r.organization_name || "Atendimento externo")}${r.station_name ? ` • ${esc(r.station_name)}` : ""}</span>
              ${r.requester_email ? `<a href="mailto:${esc(r.requester_email)}?subject=${encodeURIComponent(`Re: ${r.subject}`)}" class="text-teal-800 hover:underline font-medium">${esc(r.requester_email)}</a>` : ""}
              ${
                r.requester_phone
                  ? `<span class="inline-flex items-center gap-1.5">
                      <span>${esc(r.requester_phone)}</span>
                      ${waUrl ? `<a href="${esc(waUrl)}" target="_blank" rel="noopener noreferrer" class="px-2 py-0.5 rounded-md bg-emerald-100 hover:bg-emerald-200 text-emerald-900 border border-emerald-300 text-[10px] font-bold">WhatsApp &rarr;</a>` : ""}
                    </span>`
                  : ""
              }
            </div>
            <div class="text-slate-800 bg-white border border-slate-200 rounded-lg px-3 py-2 whitespace-pre-wrap">${esc(r.message)}</div>
            ${
              r.admin_notes
                ? `<div class="text-[11px] text-indigo-950 bg-indigo-50/70 border border-indigo-200 rounded-lg px-2.5 py-1.5"><strong>Notas internas:</strong> ${esc(r.admin_notes)}</div>`
                : ""
            }
            <div class="text-[11px] text-slate-500">
              Aberto em ${esc(formatDateTimeBR(r.created_at))}${r.resolved_at ? ` • Resolvido em ${esc(formatDateTimeBR(r.resolved_at))}` : ""}
            </div>
          </div>
          <div class="flex flex-wrap items-center gap-2 shrink-0">
            <select aria-label="Status do chamado #${r.id}" onchange="atualizarSuporteSuperadmin(${r.id}, { status: this.value })"
              class="border border-slate-300 rounded-lg px-2 py-1.5 bg-white text-slate-800 font-semibold outline-none focus:border-teal-600">
              <option value="open" ${r.status === "open" ? "selected" : ""}>Aberto</option>
              <option value="in_progress" ${r.status === "in_progress" ? "selected" : ""}>Em andamento</option>
              <option value="resolved" ${r.status === "resolved" ? "selected" : ""}>Resolvido</option>
            </select>
            <select aria-label="Prioridade do chamado #${r.id}" onchange="atualizarSuporteSuperadmin(${r.id}, { priority: this.value })"
              class="border border-slate-300 rounded-lg px-2 py-1.5 bg-white text-slate-800 font-semibold outline-none focus:border-teal-600">
              <option value="normal" ${r.priority === "normal" ? "selected" : ""}>Normal</option>
              <option value="high" ${r.priority === "high" ? "selected" : ""}>Alta</option>
            </select>
            <button type="button" onclick="abrirNotasSuporteSuperadmin(${r.id})"
              class="px-2.5 py-1.5 rounded-lg bg-white hover:bg-slate-100 border border-slate-300 text-slate-700 font-semibold cursor-pointer">
              Notas
            </button>
            <button type="button" onclick="excluirSuporteSuperadmin(${r.id})"
              class="px-2.5 py-1.5 rounded-lg bg-red-50 hover:bg-red-100 border border-red-200 text-red-700 font-semibold cursor-pointer">
              Excluir
            </button>
          </div>
        </div>
      `;
    })
    .join("");
}

async function atualizarSuporteSuperadmin(requestId, patch) {
  const res = await fetch(`/api/superadmin/support-requests/${requestId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao atualizar chamado."), "error");
    return;
  }
  await carregarSuperadminDados();
  showToast("Chamado de suporte atualizado.", "success");
}

function abrirNotasSuporteSuperadmin(requestId) {
  const list = superadminSupport?.requests || [];
  const item = list.find((r) => r.id === requestId);
  if (!item) return;
  openGenericModal({
    title: `Notas internas — Chamado #${item.id}`,
    bodyHtml: `<div class="space-y-2 text-xs">
      <div class="text-slate-600"><strong>${esc(item.subject)}</strong> • ${esc(item.requester_name)}</div>
      <label for="saSupportNotesInput" class="block font-semibold text-slate-700">Observações internas (não visíveis ao cliente)</label>
      <textarea id="saSupportNotesInput" rows="4" maxlength="2000" placeholder="Ex.: Respondido no WhatsApp, orientado a ajustar turno da madrugada."
        class="w-full border border-slate-300 rounded-lg p-2.5 outline-none focus:border-teal-600">${esc(item.admin_notes || "")}</textarea>
    </div>`,
    footerHtml: `<button type="button" onclick="closeGenericModal()" class="px-3.5 py-2 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold cursor-pointer">Cancelar</button>
      <button type="button" onclick="salvarNotasSuporteSuperadmin(${item.id})" class="px-3.5 py-2 rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold cursor-pointer">Salvar Notas</button>`,
  });
}

async function salvarNotasSuporteSuperadmin(requestId) {
  const notes = (document.getElementById("saSupportNotesInput")?.value || "").trim();
  const res = await fetch(`/api/superadmin/support-requests/${requestId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ admin_notes: notes }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao salvar notas do chamado."), "error");
    return;
  }
  closeGenericModal();
  await carregarSuperadminDados();
  showToast("Notas internas salvas.", "success");
}

async function excluirSuporteSuperadmin(requestId) {
  const res = await fetch(`/api/superadmin/support-requests/${requestId}`, { method: "DELETE" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    showToast(extractApiError(body, "Erro ao excluir chamado."), "error");
    return;
  }
  await carregarSuperadminDados();
  showToast("Chamado removido.", "success");
}

function abrirModalRegistroSuporteExterno() {
  const customerOrgs = (superadminOrgs || []).filter((o) => !o.is_platform_org);
  const orgOptions = customerOrgs
    .map((o) => `<option value="${o.id}">#${o.id} • ${esc(o.name)}</option>`)
    .join("");
  openGenericModal({
    title: "Registrar Atendimento Externo",
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <p class="text-slate-600">Registre atendimentos recebidos por WhatsApp ou e-mail para manter o volume de suporte real no painel de lançamento.</p>
        <div>
          <label for="saExtSupOrg" class="block font-semibold text-slate-700 mb-1">Organização cliente (opcional)</label>
          <select id="saExtSupOrg" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white outline-none focus:border-teal-600">
            <option value="">Sem vínculo (lead / externo)</option>
            ${orgOptions}
          </select>
        </div>
        <div class="grid grid-cols-2 gap-2.5">
          <div>
            <label for="saExtSupName" class="block font-semibold text-slate-700 mb-1">Solicitante *</label>
            <input id="saExtSupName" maxlength="120" placeholder="Nome do contato" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
          </div>
          <div>
            <label for="saExtSupPhone" class="block font-semibold text-slate-700 mb-1">WhatsApp (opc.)</label>
            <input id="saExtSupPhone" maxlength="40" placeholder="(11) 99999-8888" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
          </div>
          <div>
            <label for="saExtSupEmail" class="block font-semibold text-slate-700 mb-1">E-mail (opc.)</label>
            <input id="saExtSupEmail" type="email" maxlength="160" placeholder="contato@posto.com.br" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
          </div>
          <div>
            <label for="saExtSupCategory" class="block font-semibold text-slate-700 mb-1">Categoria</label>
            <select id="saExtSupCategory" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white outline-none focus:border-teal-600">
              <option value="duvida">Dúvida</option>
              <option value="setup">Configuração (Setup)</option>
              <option value="escala">Escala</option>
              <option value="cobranca">Cobrança</option>
              <option value="bug">Problema / Bug</option>
            </select>
          </div>
          <div>
            <label for="saExtSupStatus" class="block font-semibold text-slate-700 mb-1">Status inicial</label>
            <select id="saExtSupStatus" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white outline-none focus:border-teal-600">
              <option value="open">Aberto</option>
              <option value="in_progress">Em andamento</option>
              <option value="resolved">Resolvido</option>
            </select>
          </div>
          <div>
            <label for="saExtSupPriority" class="block font-semibold text-slate-700 mb-1">Prioridade</label>
            <select id="saExtSupPriority" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white outline-none focus:border-teal-600">
              <option value="normal">Normal</option>
              <option value="high">Alta</option>
            </select>
          </div>
        </div>
        <div>
          <label for="saExtSupSubject" class="block font-semibold text-slate-700 mb-1">Assunto *</label>
          <input id="saExtSupSubject" maxlength="160" placeholder="Ex.: Ajuda por WhatsApp no cadastro de frentistas" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
        </div>
        <div>
          <label for="saExtSupMessage" class="block font-semibold text-slate-700 mb-1">Resumo do atendimento *</label>
          <textarea id="saExtSupMessage" rows="3" maxlength="4000" placeholder="Descreva o pedido e o que foi orientado..." class="w-full border border-slate-300 rounded-lg p-2.5 outline-none focus:border-teal-600"></textarea>
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaCreateExtSup" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Registrar Atendimento</button>
    `,
  });
  document.getElementById("btnSaCreateExtSup").onclick = async () => {
    const orgRaw = (document.getElementById("saExtSupOrg")?.value || "").trim();
    const payload = {
      organization_id: orgRaw ? parseInt(orgRaw, 10) : null,
      requester_name: (document.getElementById("saExtSupName")?.value || "").trim(),
      requester_email: (document.getElementById("saExtSupEmail")?.value || "").trim(),
      requester_phone: (document.getElementById("saExtSupPhone")?.value || "").trim(),
      category: document.getElementById("saExtSupCategory")?.value || "duvida",
      status: document.getElementById("saExtSupStatus")?.value || "open",
      priority: document.getElementById("saExtSupPriority")?.value || "normal",
      subject: (document.getElementById("saExtSupSubject")?.value || "").trim(),
      message: (document.getElementById("saExtSupMessage")?.value || "").trim(),
      context_view: "externo",
    };
    const res = await fetch("/api/superadmin/support-requests", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(body, "Erro ao registrar atendimento."), "error");
      return;
    }
    closeGenericModal();
    await carregarSuperadminDados();
    showToast("Atendimento externo registrado.", "success");
  };
}

function abrirModalSuporteCliente() {
  const modal = document.getElementById("supportModal");
  if (!modal) return;
  const fallbackEl = document.getElementById("clientSupportEmailFallback");
  if (fallbackEl) {
    const email = (currentUser?.support_email || publicSignupConfig?.support_email || "suporte@escalalegal.com.br").trim();
    fallbackEl.innerHTML = `Ou escreva para <a href="mailto:${esc(email)}" class="text-teal-700 font-semibold hover:underline">${esc(email)}</a>`;
  }
  modal.classList.remove("hidden");
  carregarMeusChamadosSuporte();
}

function fecharModalSuporteCliente() {
  const modal = document.getElementById("supportModal");
  if (modal) modal.classList.add("hidden");
}

async function carregarMeusChamadosSuporte() {
  const histEl = document.getElementById("clientSupportHistory");
  if (!histEl) return;
  histEl.innerHTML = `<div class="text-slate-400 text-xs">Carregando...</div>`;
  try {
    const res = await fetch("/api/support/requests/mine", noCache);
    if (!res.ok) {
      histEl.innerHTML = `<div class="text-slate-500 text-xs">Não foi possível carregar os chamados anteriores.</div>`;
      return;
    }
    const body = await res.json();
    const list = Array.isArray(body.requests) ? body.requests : [];
    const fallbackEl = document.getElementById("clientSupportEmailFallback");
    if (fallbackEl && body.support_email) {
      fallbackEl.innerHTML = `Ou escreva para <a href="mailto:${esc(body.support_email)}" class="text-teal-700 font-semibold hover:underline">${esc(body.support_email)}</a>`;
    }
    if (!list.length) {
      histEl.innerHTML = `<div class="text-slate-500 text-xs py-2">Nenhum chamado enviado ainda.</div>`;
      return;
    }
    histEl.innerHTML = list
      .slice(0, 10)
      .map((r) => {
        const st = _SUPPORT_STATUS_META[r.status] || _SUPPORT_STATUS_META.open;
        const catLbl = _SUPPORT_CATEGORY_LABELS[r.category] || r.category || "Dúvida";
        return `
          <div class="rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2 space-y-1">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="font-semibold text-slate-900">${esc(r.subject)}</span>
              <span class="px-2 py-0.5 rounded-full border text-[10px] font-bold uppercase ${st.cls}">${esc(st.label)}</span>
            </div>
            <div class="text-[11px] text-slate-500">
              ${esc(catLbl)}${r.station_name ? ` • ${esc(r.station_name)}` : ""} • ${esc(formatDateTimeBR(r.created_at))}
            </div>
          </div>
        `;
      })
      .join("");
  } catch {
    histEl.innerHTML = `<div class="text-slate-500 text-xs">Não foi possível carregar os chamados anteriores.</div>`;
  }
}

async function enviarChamadoSuporteCliente() {
  const btn = document.getElementById("btnClientSupportSubmit");
  const payload = {
    category: document.getElementById("clientSupportCategory")?.value || "duvida",
    subject: (document.getElementById("clientSupportSubject")?.value || "").trim(),
    message: (document.getElementById("clientSupportMessage")?.value || "").trim(),
    requester_phone: (document.getElementById("clientSupportPhone")?.value || "").trim(),
    station_id: currentStationId || null,
    context_view: currentView || "",
  };
  if (payload.subject.length < 3) {
    showToast("Informe um assunto com pelo menos 3 caracteres.", "warning");
    return;
  }
  if (payload.message.length < 5) {
    showToast("Descreva sua dúvida ou problema com pelo menos 5 caracteres.", "warning");
    return;
  }
  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/support/requests", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(body, "Erro ao enviar chamado de suporte."), "error");
      return;
    }
    const subjEl = document.getElementById("clientSupportSubject");
    const msgEl = document.getElementById("clientSupportMessage");
    if (subjEl) subjEl.value = "";
    if (msgEl) msgEl.value = "";
    showToast("Chamado enviado! Nossa equipe responderá em breve.", "success");
    await carregarMeusChamadosSuporte();
  } finally {
    if (btn) btn.disabled = false;
  }
}

function _buildWhatsappWaMeUrl(rawPhone, name, stationName) {
  const digits = String(rawPhone || "").replace(/\D+/g, "");
  if (digits.length < 8) return "";
  const normalized = digits.length === 10 || digits.length === 11 ? `55${digits}` : digits;
  const greeting = `Olá${name ? ` ${name}` : ""}! Tudo bem? Vi seu interesse na fila de espera do Escala Legal${stationName ? ` para o posto ${stationName}` : ""}.`;
  return `https://wa.me/${normalized}?text=${encodeURIComponent(greeting)}`;
}

function renderSuperadminWaitlist() {
  const data = superadminWaitlist || { leads: [], pending_count: 0, total_count: 0, counts_by_status: {} };
  const leads = Array.isArray(data.leads) ? data.leads : [];
  const counts = data.counts_by_status || {};
  const pendingCount = Number(data.pending_count ?? counts.pending ?? leads.filter((l) => l.status === "pending").length);
  const totalCount = Number(data.total_count ?? leads.length);

  const badgeEl = document.getElementById("saWaitlistPendingBadge");
  if (badgeEl) {
    badgeEl.textContent = String(pendingCount);
    badgeEl.classList.toggle("hidden", pendingCount <= 0);
  }

  const kpiEl = document.getElementById("saWaitlistKpiGrid");
  if (kpiEl) {
    const contactedCount = Number(counts.contacted ?? leads.filter((l) => l.status === "contacted").length);
    const invitedCount = Number(counts.invited ?? leads.filter((l) => l.status === "invited").length);
    kpiEl.innerHTML = `
      <div class="bg-white rounded-xl border border-slate-200 p-4"><div class="text-[11px] font-semibold uppercase text-slate-500">Total na Fila</div><div class="font-display text-2xl font-extrabold text-slate-900 mt-1">${totalCount}</div></div>
      <div class="bg-white rounded-xl border border-amber-200 p-4"><div class="text-[11px] font-semibold uppercase text-amber-700">Pendentes</div><div class="font-display text-2xl font-extrabold text-amber-800 mt-1">${pendingCount}</div></div>
      <div class="bg-white rounded-xl border border-sky-200 p-4"><div class="text-[11px] font-semibold uppercase text-sky-700">Contatados</div><div class="font-display text-2xl font-extrabold text-sky-800 mt-1">${contactedCount}</div></div>
      <div class="bg-white rounded-xl border border-emerald-200 p-4"><div class="text-[11px] font-semibold uppercase text-emerald-700">Convidados</div><div class="font-display text-2xl font-extrabold text-emerald-800 mt-1">${invitedCount}</div></div>
    `;
  }

  const listEl = document.getElementById("saWaitlistList");
  if (!listEl) return;

  const statusFilter = (document.getElementById("saWaitlistStatusFilter")?.value || "").trim().toLowerCase();
  const q = (document.getElementById("saWaitlistSearch")?.value || "").trim().toLowerCase();

  const filtered = leads.filter((l) => {
    if (statusFilter && l.status !== statusFilter) return false;
    if (!q) return true;
    const hay = `${l.name} ${l.station_name} ${l.email} ${l.whatsapp} ${l.notes || ""}`.toLowerCase();
    return hay.includes(q);
  });

  if (!filtered.length) {
    listEl.innerHTML = `<div class="text-xs text-slate-500 py-6 text-center">Nenhum lead encontrado na fila de espera.</div>`;
    return;
  }

  const statusStyles = {
    pending: { label: "Pendente", cls: "bg-amber-100 text-amber-900 border-amber-200" },
    contacted: { label: "Contatado", cls: "bg-sky-100 text-sky-900 border-sky-200" },
    invited: { label: "Convidado", cls: "bg-emerald-100 text-emerald-900 border-emerald-200" },
    archived: { label: "Arquivado", cls: "bg-slate-200 text-slate-700 border-slate-300" },
  };

  listEl.innerHTML = filtered
    .map((l) => {
      const st = statusStyles[l.status] || statusStyles.pending;
      const waUrl = _buildWhatsappWaMeUrl(l.whatsapp, l.name, l.station_name);
      return `
      <div class="rounded-xl border ${l.status === "pending" ? "border-amber-200 bg-amber-50/30" : "border-slate-200 bg-slate-50/60"} p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3 text-xs">
        <div class="space-y-1 min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-display text-sm font-bold text-slate-900">${esc(l.name)}</span>
            <span class="text-slate-400">•</span>
            <span class="font-semibold text-teal-900">${esc(l.station_name)}</span>
            <span class="px-2 py-0.5 rounded-full border text-[10px] font-bold uppercase ${st.cls}">${esc(st.label)}</span>
          </div>
          <div class="text-slate-600 flex flex-wrap items-center gap-x-3 gap-y-1">
            <a href="mailto:${esc(l.email)}" class="text-teal-800 hover:underline font-medium">${esc(l.email)}</a>
            ${
              l.whatsapp
                ? `<span class="inline-flex items-center gap-1.5">
                    <span>${esc(l.whatsapp)}</span>
                    ${
                      waUrl
                        ? `<a href="${esc(waUrl)}" target="_blank" rel="noopener noreferrer" class="px-2 py-0.5 rounded-md bg-emerald-100 hover:bg-emerald-200 text-emerald-900 border border-emerald-300 text-[10px] font-bold">WhatsApp &rarr;</a>`
                        : ""
                    }
                  </span>`
                : `<span class="text-slate-400">Sem WhatsApp</span>`
            }
            <span class="text-[11px] text-slate-500">Registrado em ${esc(formatDateTimeBR(l.created_at))}</span>
          </div>
          ${
            l.notes
              ? `<div class="text-[11px] text-slate-700 bg-white border border-slate-200 rounded-lg px-2.5 py-1.5"><strong>Obs.:</strong> ${esc(l.notes)}</div>`
              : ""
          }
        </div>
        <div class="flex flex-wrap items-center gap-2 shrink-0">
          <select aria-label="Status do lead ${esc(l.name)}" onchange="atualizarStatusWaitlist(${l.id}, this.value)"
            class="border border-slate-300 rounded-lg px-2 py-1.5 bg-white text-slate-800 font-semibold outline-none focus:border-teal-600">
            <option value="pending" ${l.status === "pending" ? "selected" : ""}>Pendente</option>
            <option value="contacted" ${l.status === "contacted" ? "selected" : ""}>Contatado</option>
            <option value="invited" ${l.status === "invited" ? "selected" : ""}>Convidado</option>
            <option value="archived" ${l.status === "archived" ? "selected" : ""}>Arquivado</option>
          </select>
          <button type="button" onclick="abrirNotasWaitlist(${l.id})"
            class="px-2.5 py-1.5 rounded-lg bg-white hover:bg-slate-100 border border-slate-300 text-slate-700 font-semibold cursor-pointer">
            Notas
          </button>
          <button type="button" onclick="excluirLeadWaitlist(${l.id})"
            class="px-2.5 py-1.5 rounded-lg bg-red-50 hover:bg-red-100 border border-red-200 text-red-700 font-semibold cursor-pointer">
            Excluir
          </button>
        </div>
      </div>`;
    })
    .join("");
}

async function atualizarStatusWaitlist(leadId, newStatus) {
  const res = await fetch(`/api/superadmin/waitlist/${leadId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status: newStatus }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao atualizar status do lead."), "error");
    return;
  }
  await carregarSuperadminDados();
  showToast("Status do lead atualizado.", "success");
}

function abrirNotasWaitlist(leadId) {
  const leads = superadminWaitlist?.leads || [];
  const lead = leads.find((l) => l.id === leadId);
  if (!lead) return;
  openGenericModal({
    title: `Notas — ${lead.name}`,
    bodyHtml: `<div class="space-y-2 text-xs">
      <div class="text-slate-600"><strong>${esc(lead.station_name)}</strong> • ${esc(lead.email)}</div>
      <label for="saWaitlistNotesInput" class="block font-semibold text-slate-700">Observações internas</label>
      <textarea id="saWaitlistNotesInput" rows="4" maxlength="1000" placeholder="Ex.: Conversamos pelo WhatsApp, enviar convite beta na segunda-feira."
        class="w-full border border-slate-300 rounded-lg p-2.5 outline-none focus:border-teal-600">${esc(lead.notes || "")}</textarea>
    </div>`,
    footerHtml: `<button type="button" onclick="closeGenericModal()" class="px-3.5 py-2 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold cursor-pointer">Cancelar</button>
     <button type="button" onclick="salvarNotasWaitlist(${lead.id})" class="px-3.5 py-2 rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold cursor-pointer">Salvar Notas</button>`,
  });
}

async function salvarNotasWaitlist(leadId) {
  const notes = (document.getElementById("saWaitlistNotesInput")?.value || "").trim();
  const res = await fetch(`/api/superadmin/waitlist/${leadId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ notes }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao salvar notas do lead."), "error");
    return;
  }
  closeGenericModal();
  await carregarSuperadminDados();
  showToast("Notas salvas com sucesso.", "success");
}

async function excluirLeadWaitlist(leadId) {
  const res = await fetch(`/api/superadmin/waitlist/${leadId}`, { method: "DELETE" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    showToast(extractApiError(body, "Erro ao excluir lead."), "error");
    return;
  }
  await carregarSuperadminDados();
  showToast("Lead removido da fila de espera.", "success");
}

function _formatSignupQuotaText(settings) {
  const count = Number(settings?.signup_org_count ?? 0);
  const limit = Number(settings?.signup_org_limit ?? 0);
  if (limit > 0) {
    return `${count} / ${limit} organizações`;
  }
  return `${count} ${count === 1 ? "organização" : "organizações"} (sem limite)`;
}

function abrirAjusteLimiteSuperadmin() {
  switchSuperadminTab("settings");
  const el = document.getElementById("saSetSignupOrgLimit");
  if (el && typeof el.focus === "function") el.focus();
}

function renderSuperadminOrgs() {
  const kpiEl = document.getElementById("saOrgsKpiGrid");
  const listEl = document.getElementById("saOrgsList");
  if (!kpiEl || !listEl) return;

  const customerOrgs = superadminOrgs.filter((o) => !o.is_platform_org);
  const total = customerOrgs.length;
  const compCount = customerOrgs.filter((o) => o.complimentary_active).length;
  const activeCount = customerOrgs.filter((o) => o.status === "active" && !o.complimentary_active).length;
  const trialCount = customerOrgs.filter((o) => o.status === "trial").length;
  const pastDueCount = customerOrgs.filter((o) => o.status === "past_due").length;
  const suspendedCount = customerOrgs.filter((o) => o.status === "suspended").length;

  kpiEl.innerHTML = `
    <div class="bg-white rounded-xl border border-slate-200 p-4"><div class="text-[11px] font-semibold uppercase text-slate-500">Total de Contas</div><div class="font-display text-2xl font-extrabold text-slate-900 mt-1">${total}</div></div>
    <div class="bg-white rounded-xl border border-emerald-200 p-4"><div class="text-[11px] font-semibold uppercase text-emerald-700">Pagantes Ativas</div><div class="font-display text-2xl font-extrabold text-emerald-800 mt-1">${activeCount}</div></div>
    <div class="bg-white rounded-xl border border-indigo-200 p-4"><div class="text-[11px] font-semibold uppercase text-indigo-700">Cortesia Beta</div><div class="font-display text-2xl font-extrabold text-indigo-800 mt-1">${compCount}</div></div>
    <div class="bg-white rounded-xl border border-amber-200 p-4"><div class="text-[11px] font-semibold uppercase text-amber-700">Em Trial</div><div class="font-display text-2xl font-extrabold text-amber-800 mt-1">${trialCount}</div></div>
    <div class="bg-white rounded-xl border border-orange-200 p-4"><div class="text-[11px] font-semibold uppercase text-orange-700">Inadimplentes</div><div class="font-display text-2xl font-extrabold text-orange-800 mt-1">${pastDueCount}</div></div>
    <div class="bg-white rounded-xl border border-red-200 p-4"><div class="text-[11px] font-semibold uppercase text-red-700">Suspensas</div><div class="font-display text-2xl font-extrabold text-red-800 mt-1">${suspendedCount}</div></div>
  `;

  const quotaBadge = document.getElementById("saOrgsQuotaBadge");
  if (quotaBadge) {
    if (superadminSettings) {
      const limit = Number(superadminSettings.signup_org_limit ?? 0);
      const reached = !!superadminSettings.signup_limit_reached;
      const summaryText = _formatSignupQuotaText(superadminSettings);
      const cls = reached
        ? "bg-amber-50 border-amber-300 text-amber-900"
        : limit > 0
          ? "bg-teal-50 border-teal-200 text-teal-900"
          : "bg-slate-100 border-slate-200 text-slate-700";
      quotaBadge.innerHTML = `
        <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[11px] font-semibold ${cls}">
          <span>Limite cadastro público: <strong>${esc(summaryText)}</strong>${reached ? " • Lote cheio" : ""}</span>
          <button type="button" onclick="abrirAjusteLimiteSuperadmin()" class="underline font-bold cursor-pointer">Ajustar</button>
        </span>
      `;
      quotaBadge.classList.remove("hidden");
    } else {
      quotaBadge.innerHTML = "";
      quotaBadge.classList.add("hidden");
    }
  }

  const q = (document.getElementById("saOrgSearch")?.value || "").trim().toLowerCase();
  const filtered = superadminOrgs.filter((o) => {
    if (!q) return true;
    const hay = `${o.name} ${o.plan} ${o.status} ${o.promo_code} ${o.beta_coupon_code || ""} ${o.complimentary_reason || ""} ${(o.admins || []).map((a) => `${a.username} ${a.email}`).join(" ")}`.toLowerCase();
    return hay.includes(q);
  });

  const statusBadge = (st) => {
    const map = {
      active: "bg-emerald-100 text-emerald-900 border-emerald-200",
      trial: "bg-amber-100 text-amber-900 border-amber-200",
      past_due: "bg-orange-100 text-orange-900 border-orange-200",
      suspended: "bg-red-100 text-red-900 border-red-200",
    };
    return `<span class="px-2 py-0.5 rounded-full border text-[10px] font-bold uppercase ${map[st] || "bg-slate-100 text-slate-700"}">${esc(st)}</span>`;
  };

  if (!filtered.length) {
    listEl.innerHTML = `<div class="text-xs text-slate-500 py-6 text-center">Nenhuma organização encontrada.</div>`;
    return;
  }

  listEl.innerHTML = filtered
    .map((o) => {
      const adminsStr = (o.admins || []).map((a) => `${esc(a.username)}${a.email ? ` (${esc(a.email)})` : ""}`).join(", ") || "—";
      const trialInfo = o.complimentary_active
        ? `Cortesia Beta${o.complimentary_until ? ` até ${formatBR(o.complimentary_until)} (${o.complimentary_days_remaining ?? 0}d)` : " (sem prazo)"}`
        : o.trial_ends_at
          ? `Trial até ${formatBR(o.trial_ends_at)} (${o.trial_days_remaining ?? 0}d restantes)`
          : "Sem vencimento de trial";
      return `
      <div class="rounded-xl border ${o.status === "suspended" ? "border-red-300 bg-red-50/40" : o.complimentary_active ? "border-indigo-200 bg-indigo-50/30" : "border-slate-200 bg-slate-50/60"} p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3 text-xs">
        <div class="space-y-1 min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-display text-sm font-bold text-slate-900">#${o.id} • ${esc(o.name)}</span>
            ${statusBadge(o.status)}
            <span class="px-2 py-0.5 rounded bg-slate-200 text-slate-800 text-[10px] font-bold uppercase">${esc(o.plan)}</span>
            ${o.complimentary_active ? `<span class="px-2 py-0.5 rounded-full bg-indigo-600 text-white text-[10px] font-bold">Cortesia Beta</span>` : ""}
            ${o.complimentary_expired ? `<span class="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 border border-amber-200 text-[10px] font-bold">Cortesia Expirada</span>` : ""}
            ${o.billing_provider === "asaas" ? `<span class="px-2 py-0.5 rounded bg-emerald-100 text-emerald-900 text-[10px] font-bold">Assinatura (${esc(o.billing_cycle === "yearly" ? "anual" : "mensal")})</span>` : ""}
            ${o.promo_code ? `<span class="px-2 py-0.5 rounded bg-teal-100 text-teal-900 text-[10px] font-bold">Cupom: ${esc(o.promo_code)}</span>` : ""}
            ${o.is_platform_org ? `<span class="px-2 py-0.5 rounded bg-amber-600 text-white text-[10px] font-bold">Plataforma</span>` : ""}
          </div>
          <div class="text-slate-600 flex flex-wrap gap-x-3 gap-y-0.5">
            <span><strong>Postos:</strong> ${o.is_platform_org ? `${o.station_count} (ilimitado — Superadmin)` : `${o.station_count} / ${o.max_stations}`}</span>
            <span><strong>Usuários:</strong> ${o.user_count}</span>
            <span><strong>Aceite vigente:</strong> ${o.legal_accepted_count}</span>
            <span>${esc(trialInfo)}</span>
          </div>
          <div class="text-[11px] text-slate-500"><strong>Admin(s):</strong> ${adminsStr}</div>
          ${
            o.complimentary_active && o.complimentary_reason
              ? `<div class="text-[11px] text-indigo-900 font-medium">Motivo cortesia: ${esc(o.complimentary_reason)}</div>`
              : ""
          }
          ${
            o.status === "suspended"
              ? `<div class="text-[11px] text-red-800 font-semibold">Motivo suspensão: ${esc(o.suspended_reason || "—")} ${o.suspended_at ? `(${esc(formatDateTimeBR(o.suspended_at))})` : ""}</div>`
              : ""
          }
        </div>
        <div class="flex flex-wrap items-center gap-2 shrink-0">
          ${
            o.complimentary_active
              ? `<button type="button" onclick="revogarCortesiaOrgSuperadmin(${o.id})" class="px-3 py-1.5 rounded-lg bg-indigo-100 hover:bg-indigo-200 border border-indigo-300 text-indigo-950 font-semibold cursor-pointer">Revogar Cortesia</button>`
              : `<button type="button" onclick="abrirModalCortesiaOrg(${o.id})" class="px-3 py-1.5 rounded-lg bg-indigo-700 hover:bg-indigo-800 text-white font-semibold cursor-pointer">Ativar Cortesia Beta</button>`
          }
          <button type="button" onclick="abrirModalEditarOrg(${o.id})" class="px-3 py-1.5 rounded-lg bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 font-semibold cursor-pointer">Plano / Trial</button>
          ${
            !o.is_platform_org
              ? `<button type="button" onclick="abrirModalResetarCobrancaOrg(${o.id})" class="px-3 py-1.5 rounded-lg bg-amber-50 hover:bg-amber-100 border border-amber-300 text-amber-900 font-semibold cursor-pointer">Resetar cobrança</button>`
              : ""
          }
          ${
            o.status === "suspended"
              ? `<button type="button" onclick="reativarOrgSuperadmin(${o.id})" class="px-3 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white font-semibold cursor-pointer">Reativar</button>`
              : !o.is_platform_org
                ? `<button type="button" onclick="abrirModalSuspenderOrg(${o.id})" class="px-3 py-1.5 rounded-lg bg-red-600 hover:bg-red-700 text-white font-semibold cursor-pointer">Suspender</button>`
                : ""
          }
          ${
            !o.is_platform_org
              ? `<button type="button" data-action="delete-org" data-org-id="${Number(o.id)}" class="px-3 py-1.5 rounded-lg bg-white hover:bg-red-50 border border-red-300 text-red-700 font-semibold cursor-pointer">Excluir organização</button>`
              : ""
          }
        </div>
      </div>
    `;
    })
    .join("");

  if (typeof listEl.querySelectorAll === "function") {
    listEl.querySelectorAll('[data-action="delete-org"]').forEach((btn) => {
      btn.addEventListener("click", () => {
        const oid = Number(btn.getAttribute("data-org-id") || btn.dataset?.orgId || 0);
        if (Number.isInteger(oid) && oid > 0) abrirModalExcluirOrg(oid);
      });
    });
  }
}

function abrirModalCortesiaOrg(orgId) {
  const org = superadminOrgs.find((o) => o.id === orgId);
  if (!org) return;
  openGenericModal({
    title: `Ativar Cortesia Beta — ${org.name}`,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <p class="text-slate-600">
          Libera todos os postos da organização como <strong>pagantes ativos</strong> (sem gate HTTP 402 e protegidos contra rebaixamento por webhooks de cobrança) durante o período de cortesia.
        </p>
        <div class="grid grid-cols-2 gap-2.5">
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Validade até (opcional)</label>
            <input id="saCompUntil" type="date" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-indigo-600" />
          </div>
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Ou duração (dias, opc.)</label>
            <input id="saCompDays" type="number" min="1" max="730" placeholder="Ex.: 60" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-indigo-600" />
          </div>
        </div>
        <div>
          <label class="block font-semibold text-slate-700 mb-1">Motivo / Observação (opcional)</label>
          <input id="saCompReason" maxlength="400" placeholder="Ex.: Parceiro beta / piloto rede de postos"
            class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-indigo-600" />
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaConfirmComp" class="px-4 py-2 rounded-lg text-xs font-semibold bg-indigo-700 hover:bg-indigo-800 text-white cursor-pointer">Ativar Cortesia Beta</button>
    `,
  });
  document.getElementById("btnSaConfirmComp").onclick = async () => {
    const until = (document.getElementById("saCompUntil")?.value || "").trim();
    const daysRaw = (document.getElementById("saCompDays")?.value || "").trim();
    const reason = (document.getElementById("saCompReason")?.value || "").trim();
    const payload = { active: true, reason };
    if (until) payload.complimentary_until = until;
    else if (daysRaw) payload.complimentary_days = parseInt(daysRaw, 10);
    const res = await fetch(`/api/superadmin/organizations/${orgId}/complimentary`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(body, "Erro ao ativar cortesia beta."), "error");
      return;
    }
    closeGenericModal();
    await carregarSuperadminDados();
    showToast(`Cortesia Beta ativada para "${org.name}"!`, "success");
  };
}

async function revogarCortesiaOrgSuperadmin(orgId) {
  const org = superadminOrgs.find((o) => o.id === orgId);
  const res = await fetch(`/api/superadmin/organizations/${orgId}/complimentary`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ active: false }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao revogar cortesia beta."), "error");
    return;
  }
  await carregarSuperadminDados();
  showToast(`Cortesia Beta revogada para "${org ? org.name : orgId}".`, "warning");
}

function onSaBetaPlanChange() {
  const plan = document.getElementById("saBetaPlan")?.value || "posto_unico";
  const maxEl = document.getElementById("saBetaMaxStations");
  if (!maxEl) return;
  if (plan === "posto_unico") maxEl.value = "1";
  else if (plan === "rede") maxEl.value = "5";
  else if (plan === "corporativo") maxEl.value = "20";
}

function _buildFullInviteUrl(coupon) {
  const path = coupon.invite_path || `/app?convite=${encodeURIComponent(coupon.code || "")}`;
  if (coupon.invite_url && coupon.invite_url.startsWith("http")) return coupon.invite_url;
  const origin = typeof window !== "undefined" && window.location && window.location.origin ? window.location.origin : "";
  return origin ? `${origin}${path}` : path;
}

function renderSuperadminBetaCoupons() {
  const listEl = document.getElementById("saBetaCouponsList");
  if (!listEl) return;
  if (!superadminBetaCoupons.length) {
    listEl.innerHTML = `<div class="text-xs text-slate-500 py-6 text-center">Nenhum cupom de convite beta gerado ainda.</div>`;
    return;
  }
  listEl.innerHTML = superadminBetaCoupons
    .map((c) => {
      const statusCls = !c.active
        ? "bg-slate-200 text-slate-600"
        : c.expired || c.exhausted
          ? "bg-amber-100 text-amber-900"
          : "bg-indigo-100 text-indigo-900";
      const statusLbl = !c.active ? "Inativo" : c.expired ? "Expirado" : c.exhausted ? "Esgotado" : "Ativo";
      const fullUrl = _buildFullInviteUrl(c);
      return `
      <div class="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div class="space-y-1 min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-mono font-extrabold text-sm text-slate-900">${esc(c.code)}</span>
            <span class="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${statusCls}">${statusLbl}</span>
            <span class="px-2 py-0.5 rounded bg-indigo-50 border border-indigo-200 text-indigo-900 text-[10px] font-bold">${c.complimentary_days}d cortesia</span>
            <span class="px-2 py-0.5 rounded bg-slate-200 text-slate-800 text-[10px] font-bold uppercase">${esc(c.plan)} (${c.max_stations} posto(s))</span>
          </div>
          ${c.description ? `<div class="text-slate-600">${esc(c.description)}</div>` : ""}
          <div class="text-[11px] text-slate-500">
            Usos: <strong>${c.used_count} / ${c.max_uses}</strong>
            • Resgate até <strong>${esc(formatBR(c.valid_until))}</strong>
          </div>
          <div class="text-[10px] font-mono text-slate-500 break-all">${esc(fullUrl)}</div>
        </div>
        <div class="flex flex-wrap items-center gap-2 shrink-0">
          <button type="button" data-click-action="copy-text" data-copy-text="${esc(fullUrl)}" data-copy-label="Link de convite copiado!" class="px-2.5 py-1 rounded-lg bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 text-indigo-900 font-semibold cursor-pointer">Copiar Link</button>
          <button type="button" onclick="alternarCupomBetaAtivo(${c.id}, ${!c.active})" class="px-2.5 py-1 rounded-lg bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 font-semibold cursor-pointer">${c.active ? "Desativar" : "Ativar"}</button>
          <button type="button" onclick="excluirCupomBetaSuperadmin(${c.id})" class="text-red-600 hover:underline font-semibold cursor-pointer">Excluir</button>
        </div>
      </div>
    `;
    })
    .join("");
}

async function gerarCupomBetaSuperadmin() {
  const validUntil = (document.getElementById("saBetaValidUntil")?.value || "").trim();
  const redeemDaysRaw = (document.getElementById("saBetaRedeemDays")?.value || "").trim();
  const compDays = parseInt(document.getElementById("saBetaCompDays")?.value || "0", 10);
  if (!validUntil && (!redeemDaysRaw || parseInt(redeemDaysRaw, 10) < 1)) {
    showToast("Informe o prazo para resgate (dias ou data limite).", "warning");
    return;
  }
  if (!compDays || compDays < 1) {
    showToast("Informe a duração obrigatória da cortesia em dias.", "warning");
    return;
  }
  const payload = {
    prefix: (document.getElementById("saBetaPrefix")?.value || "BETA").trim().toUpperCase(),
    description: (document.getElementById("saBetaDesc")?.value || "").trim(),
    plan: document.getElementById("saBetaPlan")?.value || "posto_unico",
    max_stations: parseInt(document.getElementById("saBetaMaxStations")?.value || "1", 10),
    max_uses: parseInt(document.getElementById("saBetaMaxUses")?.value || "1", 10),
    complimentary_days: compDays,
    active: true,
  };
  if (validUntil) payload.valid_until = validUntil;
  else payload.redeem_days = parseInt(redeemDaysRaw, 10);

  const res = await fetch("/api/superadmin/beta-coupons", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao gerar cupom beta."), "error");
    return;
  }
  const fullUrl = _buildFullInviteUrl(body);
  const box = document.getElementById("saBetaLastGenerated");
  if (box) {
    box.classList.remove("hidden");
    box.innerHTML = `
      <div class="font-bold">Cupom Beta gerado com sucesso!</div>
      <div class="flex flex-wrap items-center gap-2">
        <code class="font-mono text-sm font-extrabold bg-white px-2 py-1 rounded border border-emerald-200">${esc(body.code)}</code>
        <button type="button" data-click-action="copy-text" data-copy-text="${esc(body.code)}" data-copy-label="Código copiado!" class="px-2.5 py-1 rounded bg-white border border-emerald-300 text-emerald-900 font-semibold cursor-pointer">Copiar código</button>
        <button type="button" data-click-action="copy-text" data-copy-text="${esc(fullUrl)}" data-copy-label="Link de convite copiado!" class="px-2.5 py-1 rounded bg-emerald-700 hover:bg-emerald-800 text-white font-semibold cursor-pointer">Copiar link de convite</button>
      </div>
      <div class="text-[11px] font-mono break-all text-emerald-900">${esc(fullUrl)}</div>
      <div class="text-[11px] text-emerald-900">Resgate até <strong>${esc(formatBR(body.valid_until))}</strong> • Cortesia de <strong>${body.complimentary_days} dias</strong> após cadastro • Até <strong>${body.max_uses}</strong> uso(s).</div>
    `;
  }
  document.getElementById("saBetaDesc").value = "";
  document.getElementById("saBetaValidUntil").value = "";
  await carregarSuperadminDados();
  showToast(`Cupom "${body.code}" gerado e pronto para envio!`, "success");
}

async function alternarCupomBetaAtivo(couponId, active) {
  const res = await fetch(`/api/superadmin/beta-coupons/${couponId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ active }),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    showToast(extractApiError(b, "Erro ao atualizar cupom beta."), "error");
    return;
  }
  await carregarSuperadminDados();
  showToast(active ? "Cupom beta reativado." : "Cupom beta desativado.", "success");
}

async function excluirCupomBetaSuperadmin(couponId) {
  const res = await fetch(`/api/superadmin/beta-coupons/${couponId}`, { method: "DELETE" });
  if (!res.ok) {
    showToast("Erro ao excluir cupom beta.", "error");
    return;
  }
  await carregarSuperadminDados();
  showToast("Cupom beta excluído.", "success");
}

function abrirModalEditarOrg(orgId) {
  const org = superadminOrgs.find((o) => o.id === orgId);
  if (!org) return;
  openGenericModal({
    title: `Gerenciar Conta — ${org.name}`,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <div class="grid grid-cols-2 gap-2.5">
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Plano</label>
            <select id="saEditOrgPlan" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white outline-none focus:border-teal-600">
              ${["trial", "posto_unico", "rede", "corporativo"].map((p) => `<option value="${p}" ${org.plan === p ? "selected" : ""}>${p}</option>`).join("")}
            </select>
          </div>
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Status</label>
            <select id="saEditOrgStatus" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 bg-white outline-none focus:border-teal-600">
              ${["trial", "active", "past_due", "suspended"].map((s) => `<option value="${s}" ${org.status === s ? "selected" : ""}>${s}</option>`).join("")}
            </select>
          </div>
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Limite de Postos</label>
            <input id="saEditOrgMaxStations" type="number" min="1" max="10000" value="${org.max_stations}" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
          </div>
          <div>
            <label class="block font-semibold text-slate-700 mb-1">Estender Trial (+ dias)</label>
            <input id="saEditOrgExtendDays" type="number" min="0" max="365" value="0" class="w-full border border-slate-300 rounded-lg px-2.5 py-2 outline-none focus:border-teal-600" />
          </div>
        </div>
      </div>
    `,
    footerHtml: `
      <div class="flex flex-wrap items-center justify-between gap-2 w-full">
        ${
          !org.is_platform_org
            ? `<button type="button" id="btnSaOpenResetBillingFromEdit" class="px-3.5 py-2 rounded-lg text-xs font-semibold bg-amber-50 hover:bg-amber-100 border border-amber-300 text-amber-900 cursor-pointer">Resetar cobrança</button>`
            : `<span></span>`
        }
        <div class="flex items-center gap-2">
          <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
          <button type="button" id="btnSaSaveOrg" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Salvar Alterações</button>
        </div>
      </div>
    `,
  });
  const btnOpenReset = document.getElementById("btnSaOpenResetBillingFromEdit");
  if (btnOpenReset) {
    btnOpenReset.onclick = () => abrirModalResetarCobrancaOrg(orgId);
  }
  document.getElementById("btnSaSaveOrg").onclick = async () => {
    const ext = parseInt(document.getElementById("saEditOrgExtendDays").value || "0", 10);
    const payload = {
      plan: document.getElementById("saEditOrgPlan").value,
      status: document.getElementById("saEditOrgStatus").value,
      max_stations: parseInt(document.getElementById("saEditOrgMaxStations").value || "1", 10),
    };
    if (ext > 0) payload.extend_trial_days = ext;
    const res = await fetch(`/api/superadmin/organizations/${orgId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(body, "Erro ao atualizar organização."), "error");
      return;
    }
    closeGenericModal();
    await carregarSuperadminDados();
    showToast("Organização atualizada com sucesso!", "success");
  };
}

function abrirModalResetarCobrancaOrg(orgId) {
  const org = superadminOrgs.find((o) => o.id === orgId);
  if (!org || org.is_platform_org) return;
  openGenericModal({
    title: `Resetar cobrança — ${org.name}`,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <div class="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-950 leading-relaxed">
          Esta ação limpa o vínculo de assinatura e o histórico local de cobrança desta organização (cancelando eventual assinatura ativa no gateway de pagamento em modo <em>best-effort</em>), retorna o plano e o status para <strong>Trial</strong> e redefine os postos para o estado inicial de teste — <strong>sem apagar postos, funcionários nem escalas</strong>.
        </div>
        <div class="space-y-2 pt-1">
          <label class="flex items-start gap-2 cursor-pointer text-slate-700">
            <input id="saResetRenewTrial" type="checkbox" checked class="mt-0.5 rounded border-slate-300 text-amber-600 focus:ring-amber-500" />
            <span><strong>Renovar período de trial</strong> a partir de hoje (usando o padrão configurado em Parâmetros)</span>
          </label>
          <label class="flex items-start gap-2 cursor-pointer text-slate-700">
            <input id="saResetComplimentary" type="checkbox" checked class="mt-0.5 rounded border-slate-300 text-amber-600 focus:ring-amber-500" />
            <span><strong>Desativar cortesia beta</strong> ativa desta organização, se houver</span>
          </label>
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaConfirmResetBilling" class="px-4 py-2 rounded-lg text-xs font-semibold bg-amber-600 hover:bg-amber-700 text-white cursor-pointer">Confirmar reset de cobrança</button>
    `,
  });
  document.getElementById("btnSaConfirmResetBilling").onclick = async () => {
    const btn = document.getElementById("btnSaConfirmResetBilling");
    const renewTrial = Boolean(document.getElementById("saResetRenewTrial")?.checked);
    const resetComplimentary = Boolean(document.getElementById("saResetComplimentary")?.checked);
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Resetando...";
    }
    try {
      const res = await fetch(`/api/superadmin/organizations/${orgId}/reset-billing`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          reset_complimentary: resetComplimentary,
          renew_trial: renewTrial,
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        showToast(extractApiError(body, "Erro ao resetar cobrança da organização."), "error");
        return;
      }
      closeGenericModal();
      await carregarSuperadminDados();
      const note = (body.asaas_note || "").trim();
      showToast(note ? `Cobrança resetada para Trial. ${note}` : "Cobrança resetada para Trial com sucesso!", "success");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Confirmar reset de cobrança";
      }
    }
  };
}

function abrirModalSuspenderOrg(orgId) {
  const org = superadminOrgs.find((o) => o.id === orgId);
  if (!org) return;
  openGenericModal({
    title: `Suspender Conta — ${org.name}`,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <p class="text-slate-600">A suspensão bloqueia <strong>imediatamente</strong> o acesso operacional de todos os usuários, APIs e app da equipe desta organização, exibindo o motivo informado abaixo.</p>
        <div>
          <label class="block font-semibold text-slate-700 mb-1">Motivo da suspensão (obrigatório) *</label>
          <textarea id="saSuspendReason" rows="3" maxlength="400" placeholder="Ex.: Inadimplência recorrente / Solicitação administrativa / Violação dos termos"
            class="w-full border border-slate-300 rounded-lg px-3 py-2 outline-none focus:border-red-600"></textarea>
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaConfirmSuspend" class="px-4 py-2 rounded-lg text-xs font-semibold bg-red-600 hover:bg-red-700 text-white cursor-pointer">Confirmar Suspensão</button>
    `,
  });
  document.getElementById("btnSaConfirmSuspend").onclick = async () => {
    const reason = (document.getElementById("saSuspendReason")?.value || "").trim();
    if (reason.length < 3) {
      showToast("Informe um motivo claro com pelo menos 3 caracteres.", "warning");
      return;
    }
    const res = await fetch(`/api/superadmin/organizations/${orgId}/suspend`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(extractApiError(body, "Erro ao suspender organização."), "error");
      return;
    }
    closeGenericModal();
    await carregarSuperadminDados();
    showToast(`Organização "${org.name}" suspensa imediatamente.`, "warning");
  };
}

async function reativarOrgSuperadmin(orgId) {
  const org = superadminOrgs.find((o) => o.id === orgId);
  const res = await fetch(`/api/superadmin/organizations/${orgId}/reactivate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao reativar organização."), "error");
    return;
  }
  await carregarSuperadminDados();
  showToast(`Organização "${org ? org.name : orgId}" reativada!`, "success");
}

function abrirModalExcluirOrg(orgId) {
  const numericId = Number(orgId);
  const org = superadminOrgs.find((o) => Number(o.id) === numericId);
  if (!org || org.is_platform_org) return;
  const expectedName = String(org.name || "").trim();
  openGenericModal({
    title: `Excluir organização — ${expectedName}`,
    bodyHtml: `
      <div class="space-y-3 text-xs">
        <div class="rounded-xl border border-red-300 bg-red-50 p-3 text-red-950 leading-relaxed space-y-1.5">
          <p class="font-bold text-red-900">Exclusão permanente e irreversível</p>
          <p>
            Esta ação apagará permanentemente a organização <strong>${esc(expectedName)}</strong> (#${Number(org.id)}) e
            <strong>todos os dados vinculados</strong>: usuários, postos, turnos, frentistas, escalas, histórico de versões,
            ausências, acessos/pedidos da equipe, chamados de suporte e avaliações do beta.
          </p>
          <p>
            Se houver assinatura ativa vinculada, o sistema tentará cancelá-la automaticamente no provedor de pagamento antes de remover a conta.
          </p>
          <p class="text-[11px] text-red-800">
            A vaga ocupada no limite de cadastro público será liberada imediatamente após a exclusão.
          </p>
        </div>
        <div class="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-700 flex flex-wrap gap-x-4 gap-y-1">
          <span><strong>Postos:</strong> ${Number(org.station_count || 0)}</span>
          <span><strong>Usuários:</strong> ${Number(org.user_count || 0)}</span>
          <span><strong>Plano:</strong> ${esc(org.plan || "trial")}</span>
          <span><strong>Status:</strong> ${esc(org.status || "trial")}</span>
        </div>
        <div>
          <label for="saDeleteOrgConfirmInput" class="block font-semibold text-slate-700 mb-1">
            Para confirmar, digite o nome exato da organização: <span class="font-mono text-red-700 select-all">${esc(expectedName)}</span>
          </label>
          <input id="saDeleteOrgConfirmInput" type="text" autocomplete="off" spellcheck="false"
            placeholder="Digite o nome exato da organização"
            class="w-full border border-slate-300 rounded-lg px-3 py-2 outline-none focus:border-red-600" />
          <p class="text-[11px] text-slate-500 mt-1">
            O botão de exclusão só é liberado quando o texto digitado corresponder exatamente ao nome acima.
          </p>
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" id="btnSaCancelDeleteOrg" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 hover:bg-slate-100 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaConfirmDeleteOrg" disabled
        class="px-4 py-2 rounded-lg text-xs font-semibold bg-red-600 hover:bg-red-700 text-white disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer">
        Excluir organização permanentemente
      </button>
    `,
  });

  const cancelBtn = document.getElementById("btnSaCancelDeleteOrg");
  const inputEl = document.getElementById("saDeleteOrgConfirmInput");
  const confirmBtn = document.getElementById("btnSaConfirmDeleteOrg");

  if (cancelBtn) {
    cancelBtn.addEventListener("click", () => closeGenericModal());
  }

  const syncConfirmState = () => {
    if (!confirmBtn) return;
    const typed = String(inputEl?.value || "").trim();
    const matches = Boolean(expectedName) && typed.toLocaleLowerCase() === expectedName.toLocaleLowerCase();
    confirmBtn.disabled = !matches;
  };

  if (inputEl) {
    inputEl.addEventListener("input", syncConfirmState);
    if (typeof inputEl.focus === "function") inputEl.focus();
  }
  syncConfirmState();

  if (confirmBtn) {
    confirmBtn.addEventListener("click", async () => {
      const typed = String(inputEl?.value || "").trim();
      if (!expectedName || typed.toLocaleLowerCase() !== expectedName.toLocaleLowerCase()) {
        showToast("Digite exatamente o nome da organização para confirmar a exclusão.", "warning");
        return;
      }
      confirmBtn.disabled = true;
      confirmBtn.textContent = "Excluindo...";
      try {
        const res = await fetch(`/api/superadmin/organizations/${numericId}/delete`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ confirm_name: typed }),
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
          showToast(extractApiError(body, "Erro ao excluir organização."), "error");
          return;
        }
        if (supportOrgFilterId && Number(supportOrgFilterId) === numericId) {
          supportOrgFilterId = null;
          supportOrgFilterName = "";
        }
        closeGenericModal();
        await carregarSuperadminDados();
        const cancelNote = String(body.subscription_cancel_note || "").trim();
        const extra =
          body.subscription_cancel_status &&
          body.subscription_cancel_status !== "not_applicable" &&
          cancelNote
            ? ` ${cancelNote}`
            : "";
        showToast(`Organização "${expectedName}" excluída permanentemente.${extra}`, "success");
      } finally {
        if (confirmBtn) {
          confirmBtn.textContent = "Excluir organização permanentemente";
          syncConfirmState();
        }
      }
    });
  }
}

function renderSuperadminCampaigns() {
  const listEl = document.getElementById("saCampaignsList");
  if (!listEl) return;
  if (!superadminCampaigns.length) {
    listEl.innerHTML = `<div class="text-xs text-slate-500 py-6 text-center">Nenhuma campanha ou cupom cadastrado ainda.</div>`;
    return;
  }
  listEl.innerHTML = superadminCampaigns
    .map((c) => {
      const statusCls = !c.active
        ? "bg-slate-200 text-slate-600"
        : c.expired || c.exhausted
          ? "bg-amber-100 text-amber-900"
          : "bg-emerald-100 text-emerald-900";
      const statusLbl = !c.active ? "Inativo" : c.expired ? "Expirado" : c.exhausted ? "Esgotado" : "Ativo";
      return `
      <div class="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div class="space-y-1 min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-mono font-extrabold text-sm text-slate-900">${esc(c.code)}</span>
            <span class="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${statusCls}">${statusLbl}</span>
            ${c.extra_trial_days ? `<span class="px-2 py-0.5 rounded bg-teal-100 text-teal-900 text-[10px] font-bold">+${c.extra_trial_days}d trial</span>` : ""}
            ${c.discount_percent ? `<span class="px-2 py-0.5 rounded bg-amber-100 text-amber-900 text-[10px] font-bold">${c.discount_percent}% desc.</span>` : ""}
            ${c.grant_max_stations ? `<span class="px-2 py-0.5 rounded bg-indigo-100 text-indigo-900 text-[10px] font-bold">até ${c.grant_max_stations} postos</span>` : ""}
          </div>
          ${c.description ? `<div class="text-slate-600">${esc(c.description)}</div>` : ""}
          <div class="text-[11px] text-slate-500">
            Usos: <strong>${c.uses_count}</strong>${c.max_uses ? ` / ${c.max_uses}` : " (ilimitado)"}
            ${c.valid_until ? ` • Válido até ${formatBR(c.valid_until)}` : ""}
            ${c.grant_plan ? ` • Plano: ${esc(c.grant_plan)}` : ""}
          </div>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <button type="button" onclick="alternarCampanhaAtiva(${c.id}, ${!c.active})" class="px-2.5 py-1 rounded-lg bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 font-semibold cursor-pointer">${c.active ? "Desativar" : "Ativar"}</button>
          <button type="button" onclick="excluirCampanhaSuperadmin(${c.id})" class="text-red-600 hover:underline font-semibold cursor-pointer">Excluir</button>
        </div>
      </div>
    `;
    })
    .join("");
}

async function criarCampanhaSuperadmin() {
  const maxStRaw = document.getElementById("saCampMaxStations").value.trim();
  const maxUsesRaw = document.getElementById("saCampMaxUses").value.trim();
  const validRaw = document.getElementById("saCampValidUntil").value.trim();
  const payload = {
    code: document.getElementById("saCampCode").value.trim().toUpperCase(),
    description: document.getElementById("saCampDesc").value.trim(),
    extra_trial_days: parseInt(document.getElementById("saCampExtraDays").value || "0", 10),
    grant_plan: document.getElementById("saCampGrantPlan").value,
    grant_max_stations: maxStRaw ? parseInt(maxStRaw, 10) : null,
    discount_percent: parseInt(document.getElementById("saCampDiscount").value || "0", 10),
    max_uses: maxUsesRaw ? parseInt(maxUsesRaw, 10) : null,
    valid_until: validRaw || null,
    active: true,
  };
  const res = await fetch("/api/superadmin/campaigns", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao criar campanha."), "error");
    return;
  }
  document.getElementById("saCampCode").value = "";
  document.getElementById("saCampDesc").value = "";
  document.getElementById("saCampMaxStations").value = "";
  document.getElementById("saCampMaxUses").value = "";
  document.getElementById("saCampValidUntil").value = "";
  await carregarSuperadminDados();
  showToast(`Cupom "${body.code}" criado com sucesso!`, "success");
}

async function alternarCampanhaAtiva(campaignId, active) {
  const res = await fetch(`/api/superadmin/campaigns/${campaignId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ active }),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    showToast(extractApiError(b, "Erro ao atualizar campanha."), "error");
    return;
  }
  await carregarSuperadminDados();
  showToast(active ? "Campanha reativada." : "Campanha desativada.", "success");
}

async function excluirCampanhaSuperadmin(campaignId) {
  const res = await fetch(`/api/superadmin/campaigns/${campaignId}`, { method: "DELETE" });
  if (!res.ok) {
    showToast("Erro ao excluir campanha.", "error");
    return;
  }
  await carregarSuperadminDados();
  showToast("Campanha excluída.", "success");
}

function renderSuperadminSettings() {
  if (!superadminSettings) return;
  const s = superadminSettings;
  document.getElementById("saSetTrialDays").value = s.default_trial_days;
  document.getElementById("saSetMaxStationsTrial").value = s.default_max_stations_trial;
  document.getElementById("saSetTermsVersion").value = s.active_terms_version;
  document.getElementById("saSetSupportEmail").value = s.support_email;
  document.getElementById("saSetPublicSignup").checked = !!s.public_signup_enabled;
  const limitInput = document.getElementById("saSetSignupOrgLimit");
  const limitVal = Number(s.signup_org_limit ?? 0);
  if (limitInput) limitInput.value = String(Number.isFinite(limitVal) && limitVal >= 0 ? limitVal : 0);

  const quotaBox = document.getElementById("saSignupQuotaStatusBox");
  if (quotaBox) {
    const count = Number(s.signup_org_count ?? 0);
    const reached = !!s.signup_limit_reached;
    const remaining = s.signup_org_remaining;
    const summaryText = _formatSignupQuotaText({ signup_org_count: count, signup_org_limit: limitVal });
    const sourceMap = {
      panel: "definido no painel Superadmin",
      env: "definido pela variável SIGNUP_ORG_LIMIT",
      default: "padrão (sem limite)",
    };
    const sourceLabel = sourceMap[s.signup_org_limit_source] || sourceMap.default;
    const statusBadge = reached
      ? `<span class="px-2 py-0.5 rounded-full bg-amber-100 text-amber-900 border border-amber-300 text-[10px] font-bold">Lote público cheio</span>`
      : limitVal > 0
        ? `<span class="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-900 border border-emerald-200 text-[10px] font-bold">${remaining ?? 0} vaga(s) restante(s)</span>`
        : `<span class="px-2 py-0.5 rounded-full bg-slate-200 text-slate-800 text-[10px] font-bold">Sem limite</span>`;
    quotaBox.innerHTML = `
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div><strong>Uso atual do cadastro público:</strong> <span class="font-bold text-slate-900">${esc(summaryText)}</span></div>
        ${statusBadge}
      </div>
      <div class="text-slate-500">Origem do teto atual: ${esc(sourceLabel)}. A conta técnica da plataforma não entra nessa contagem.</div>
    `;
  }

  const infra = document.getElementById("saInfraStatusBox");
  if (infra) {
    const ep = s.email_provider || {};
    const asaas = s.asaas || {};
    infra.innerHTML = `
      <div><strong>Banco de dados ativo:</strong> <code>${esc(s.db_backend || "sqlite")}</code></div>
      <div><strong>Provedor de e-mail transacional:</strong> <code>${esc(ep.provider || "log_fallback")}</code> (${ep.configured ? "configurado" : "fallback log/dev"}) • Remetente: <code>${esc(ep.mail_from || "")}</code></div>
      <div><strong>Provedor de pagamento:</strong> <code>${esc(asaas.env || "sandbox")}</code> (${asaas.configured ? "Chave de API OK" : "chave de API pendente"} • Webhook: ${asaas.webhook_configured ? "configurado" : "não configurado"} • NFS-e: ${asaas.emit_nfse ? "ativa" : "desativada"} • Métodos: <code>${esc((asaas.allowed_billing_types || ["PIX"]).join(", "))}</code>)</div>
    `;
  }
}

async function salvarParametrosGlobais() {
  const limitRaw = parseInt(document.getElementById("saSetSignupOrgLimit")?.value || "0", 10);
  const signupOrgLimit = Number.isFinite(limitRaw) && limitRaw >= 0 ? limitRaw : 0;
  const payload = {
    default_trial_days: parseInt(document.getElementById("saSetTrialDays").value || "14", 10),
    default_max_stations_trial: parseInt(document.getElementById("saSetMaxStationsTrial").value || "1", 10),
    active_terms_version: document.getElementById("saSetTermsVersion").value.trim(),
    support_email: document.getElementById("saSetSupportEmail").value.trim(),
    public_signup_enabled: !!document.getElementById("saSetPublicSignup").checked,
    signup_org_limit: signupOrgLimit,
  };
  const res = await fetch("/api/superadmin/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(extractApiError(body, "Erro ao salvar parâmetros."), "error");
    return;
  }
  superadminSettings = body;
  renderSuperadminSettings();
  renderSuperadminOrgs();
  showToast("Parâmetros globais salvos com sucesso!", "success");
}

function renderSuperadminLegalAcceptances() {
  const el = document.getElementById("saLegalAcceptancesList");
  if (!el) return;
  if (!superadminLegalLogs.length) {
    el.innerHTML = `<div class="text-xs text-slate-500 py-6 text-center">Nenhum aceite registrado ainda.</div>`;
    return;
  }
  el.innerHTML = `
    <table class="w-full text-xs border-collapse">
      <thead>
        <tr class="text-left text-slate-500 border-b border-slate-200">
          <th class="py-2 pr-2 font-semibold">Usuário</th>
          <th class="py-2 pr-2 font-semibold">Organização</th>
          <th class="py-2 pr-2 font-semibold">Versão</th>
          <th class="py-2 pr-2 font-semibold">Data/Hora</th>
          <th class="py-2 font-semibold">IP</th>
        </tr>
      </thead>
      <tbody>
        ${superadminLegalLogs
          .map(
            (r) => `
          <tr class="border-b border-slate-100">
            <td class="py-2 pr-2 font-semibold text-slate-900">${esc(r.username)}</td>
            <td class="py-2 pr-2 text-slate-700">${esc(r.organization_name)}</td>
            <td class="py-2 pr-2"><span class="px-1.5 py-0.5 rounded bg-slate-100 font-mono text-[10px] font-bold">${esc(r.terms_version)}</span></td>
            <td class="py-2 pr-2 text-slate-600">${esc(formatDateTimeBR(r.accepted_at))}</td>
            <td class="py-2 font-mono text-[11px] text-slate-500">${esc(r.ip_address || "—")}</td>
          </tr>
        `
          )
          .join("")}
      </tbody>
    </table>
  `;
}

/* Ações delegadas: valores vindos do banco (nomes, IDs, turnos, URLs) vão em data-* escapados como
   atributo HTML e nunca são interpolados dentro de JavaScript inline (onclick="fn('...')"), onde o
   navegador decodificaria &#39; de volta para aspas e executaria o conteúdo. */
const DELEGATED_CLICK_ACTIONS = {
  "external-prev-day": (el) => toggleExternalPrevDay(el.dataset.empId, Number(el.dataset.dayIdx)),
  "clear-removed-employee": (el) => limparTurnosFrentistaRemovido(el.dataset.empId),
  "cell-edit": (el, ev) => openCellEditPopover(ev, Number(el.dataset.dayIdx), el.dataset.empId),
  "coverage-assistant": (el) => abrirAssistenteCobertura(Number(el.dataset.dayIdx), el.dataset.shift),
  "employee-absences": (el) => abrirFeriasParaFrentista(el.dataset.empId),
  "remove-absence": (el) =>
    removerAusenciaPersistida(el.dataset.empId, el.dataset.start, el.dataset.end, el.dataset.type, el.dataset.empName),
  "coverage-assign": (el) => escalarCandidatoCobertura(Number(el.dataset.dayIdx), el.dataset.empId, el.dataset.shift),
  "crew-link-generate": (el) => gerarLinkAppEquipe(el.dataset.empId, el.dataset.empName),
  "crew-link-revoke": (el) => revogarLinkAppEquipe(el.dataset.empId),
  "copy-text": (el) => _copyTextWithToast(el.dataset.copyText, el.dataset.copyLabel || "Copiado!"),
  "copy-pix": (el) => copiarCodigoPix(el, el.dataset.fieldId),
  "checkout-plan": (el) => abrirCheckoutAsaas(el.dataset.planId, el.dataset.cycle),
  "toggle-roles-mode": () => toggleRolesMode(),
  "set-station-unit-type": (el) => setCurrentStationUnitType(el.dataset.unitType),
  "prefill-linked-conveniencia": () => prefillLinkedConveniencia(),
  "shift-reinf-preset": (el) => applyShiftReinforcementPreset(Number(el.dataset.shiftIdx), el.dataset.preset),
  "shift-capacity-toggle": (el) => toggleShiftCapacityPanel(Number(el.dataset.shiftIdx)),
};

const DELEGATED_CHANGE_ACTIONS = {
  "external-sun": (el) => toggleExternalSun(el.dataset.empId, Number(el.dataset.which)),
  "external-last12-shift": (el) => setExternalLast12x36(el.dataset.empId, null, el.value),
  "external-last12-day": (el) => setExternalLast12x36(el.dataset.empId, el.value, null),
  "external-last-shift": (el) => setExternalLastShift5x2(el.dataset.empId, el.value),
  "shift-role-tag": (el) => updateShiftRoleTag(Number(el.dataset.shiftIdx), el.value),
  "emp-primary-role": (el) => updateEmpPrimaryRole(Number(el.dataset.empIdx), el.value),
  "emp-allowed-roles": (el) => updateEmpAllowedRoles(Number(el.dataset.empIdx), el.value),
  "shift-weekday-min": (el) => updateShiftWeekdayMin(Number(el.dataset.shiftIdx), el.dataset.weekday, el.value),
  "shift-weekday-desired": (el) => updateShiftWeekdayDesired(Number(el.dataset.shiftIdx), el.dataset.weekday, el.value),
  "new-station-unit-type": () => syncNewStationUnitTypeUI(),
  "modal-station-unit-type": () => syncModalStationUnitTypeUI(),
};

function _dispatchDelegatedAction(ev, attr, registry) {
  const el = ev.target && typeof ev.target.closest === "function" ? ev.target.closest(`[${attr}]`) : null;
  if (!el || el.disabled) return;
  const fn = registry[el.getAttribute(attr)];
  if (typeof fn === "function") fn(el, ev);
}

// No <body> (e não no document) para que ev.stopPropagation() do popover impeça o "clique fora" abaixo.
if (typeof document !== "undefined" && document.body && typeof document.body.addEventListener === "function") {
  document.body.addEventListener("click", (ev) => _dispatchDelegatedAction(ev, "data-click-action", DELEGATED_CLICK_ACTIONS));
  document.body.addEventListener("change", (ev) => _dispatchDelegatedAction(ev, "data-change-action", DELEGATED_CHANGE_ACTIONS));
}

// Fechar modais e popover com ESC ou clique fora
document.addEventListener("click", () => {
  closeCellEditPopover();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeCellEditPopover();
    closeGenericModal();
    if (!document.getElementById("absenceModal").classList.contains("hidden")) {
      fecharModalAusencias();
    }
    const supModal = document.getElementById("supportModal");
    if (supModal && !supModal.classList.contains("hidden")) {
      fecharModalSuporteCliente();
    }
    const expModal = document.getElementById("billingExpiredModal");
    if (expModal && !expModal.classList.contains("hidden")) {
      fecharModalBillingExpirado();
    }
    const fbModal = document.getElementById("betaFeedbackModal");
    if (fbModal && !fbModal.classList.contains("hidden")) {
      fecharModalFeedbackBeta(true);
    }
  }
});

initUIDensity();
init();
