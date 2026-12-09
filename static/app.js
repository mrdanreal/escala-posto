let currentUser = null;
let stations = [];
let adminUsers = [];
let currentStationId = null;
let shifts = [];
let employees = [];
let stationHistory = [];
let lastResult = null;
let activeScheduleId = null;
let editingAbsenceEmpIdx = null;
let currentView = "overview";
let currentWizardStep = 1;
let currentScheduleSubtab = "matrix";
let teamDirty = false;
let lastCarryoverData = null;

let selectedHolidays = new Map();
let calYear = 2026;
let calMonth = 11;

const noCache = { cache: "no-store" };

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (m) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[m]));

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

function openGenericModal({ title, bodyHtml, footerHtml }) {
  document.getElementById("genericModalTitle").textContent = title;
  document.getElementById("genericModalBody").innerHTML = bodyHtml;
  document.getElementById("genericModalFooter").innerHTML = footerHtml;
  document.getElementById("genericModal").classList.remove("hidden");
}

function closeGenericModal() {
  document.getElementById("genericModal").classList.add("hidden");
}

function openConfirmModal({ title, message, confirmLabel = "Confirmar", danger = false, onConfirm }) {
  openGenericModal({
    title,
    bodyHtml: `<p class="text-slate-600 leading-relaxed">${esc(message)}</p>`,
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
  const start = parseHHMM(s.start_hhmm);
  const end = parseHHMM(s.end_hhmm);
  const brk = Number(s.break_minutes) || 0;
  if (start === null || end === null || end <= start || brk < 0 || brk >= end - start) {
    return { valid: false, label: "Horário ou intervalo inválido" };
  }
  const mid = Math.floor((start + end) / 2);
  const bStart = mid - Math.floor(brk / 2);
  const bEnd = bStart + brk;
  let rawMin = 0;
  let nightMin = 0;
  let units = 0;
  for (let m = start; m < end; m++) {
    if (m >= bStart && m < bEnd) continue;
    rawMin += 1;
    const md = m % 1440;
    if (md >= 1320 || md < 300) {
      nightMin += 1;
      units += 8;
    } else {
      units += 7;
    }
  }
  const compMin = units / 7.0;
  const fmtH = (mins) => `${Math.floor(mins / 60)}h${String(Math.round(mins % 60)).padStart(2, "0")}`;
  const warnBreak = rawMin > 360 && brk < 60;
  return {
    valid: true,
    rawMin,
    nightMin,
    compMin,
    warnBreak,
    label: `${fmtH(rawMin)} trab.${nightMin > 0 ? ` • ${fmtH(nightMin)} noturna -> ${fmtH(compMin)} comp.` : ""}`,
  };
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

function holidaysPayloadArray() {
  return Array.from(selectedHolidays.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, name]) => ({ date, name }));
}

/* ===================== PERMISSÕES & NAVEGAÇÃO ===================== */

function canEditCurrent() {
  return currentUser && (currentUser.role === "admin" || currentUser.role === "gerente");
}

function isAdminUser() {
  return currentUser && currentUser.role === "admin";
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

function navigateTo(view) {
  if ((view === "wizard" || view === "team") && !canEditCurrent()) view = "schedule";
  if (view === "admin" && !isAdminUser()) view = "overview";
  currentView = view;
  toggleMobileSidebar(false);

  const views = ["overview", "wizard", "schedule", "team", "history", "admin"];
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
  const titles = {
    overview: ["Início & Fluxo", `Resumo operacional e próximos passos • ${stName}`],
    wizard: ["Nova Escala", `Assistente passo a passo CLT 5x2 • ${stName}`],
    schedule: ["Escala & Mural", `Visualização, auditoria legal, impressão e CSV • ${stName}`],
    team: ["Equipe & Turnos", `Cadastro de turnos, frentistas e ausências • ${stName}`],
    history: ["Histórico de Escalas", `Escalas salvas e viradas consecutivas • ${stName}`],
    admin: ["Postos & Usuários", "Administração da rede multi-posto e perfis de acesso"],
  };

  const [t, sub] = titles[view] || ["Escala Legal", ""];
  document.getElementById("pageTitle").textContent = t;
  document.getElementById("pageSubtitle").textContent = sub;

  const actionsEl = document.getElementById("topbarActions");
  if (canEditCurrent() && view !== "wizard" && view !== "admin") {
    actionsEl.innerHTML = `
      <button onclick="abrirWizardNovaEscala('auto')" class="bg-amber-600 hover:bg-amber-700 text-white text-xs font-semibold px-3.5 py-2 rounded-xl shadow-xs transition cursor-pointer">
        ${stationHistory.length ? "+ Próximo Período" : "+ Nova Escala"}
      </button>
    `;
  } else {
    actionsEl.innerHTML = "";
  }

  if (view === "overview") renderOverview();
  if (view === "history") renderHistoryTable();
  if (view === "team") {
    renderShifts();
    renderEmployees();
  }
  if (view === "admin") carregarAdminDados();
}

/* ===================== AUTENTICAÇÃO ===================== */

async function init() {
  const res = await fetch("/api/me", noCache);
  if (!res.ok) {
    currentUser = null;
    document.getElementById("loginView").classList.remove("hidden");
    document.getElementById("appShell").classList.add("hidden");
    return;
  }

  currentUser = await res.json();
  document.getElementById("loginView").classList.add("hidden");
  document.getElementById("appShell").classList.remove("hidden");

  document.getElementById("lblUser").textContent = currentUser.username;
  document.getElementById("lblRole").textContent = currentUser.role;
  document.getElementById("userAvatar").textContent = (currentUser.username || "U").slice(0, 1).toUpperCase();
  document.getElementById("defaultPwBanner").classList.toggle("hidden", !currentUser.must_change_password);

  const canEdit = canEditCurrent();
  const isAdmin = isAdminUser();
  document.getElementById("nav-wizard").classList.toggle("hidden", !canEdit);
  document.getElementById("nav-team").classList.toggle("hidden", !canEdit);
  document.getElementById("navAdminSection").classList.toggle("hidden", !isAdmin);
  document.getElementById("btnNextFromSchedule").classList.toggle("hidden", !canEdit);
  document.getElementById("btnNewFromHistory").classList.toggle("hidden", !canEdit);

  await carregarPostos();
  if (isAdmin) await carregarAdminDados();
  navigateTo(canEdit ? "overview" : "schedule");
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
      err.textContent = body.detail || `Falha no login (HTTP ${res.status}).`;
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
  await fetch("/api/logout", { method: "POST" });
  location.reload();
}

function abrirModalTrocarSenha() {
  openGenericModal({
    title: "Alterar Minha Senha",
    bodyHtml: `
      <div class="space-y-3">
        <div>
          <label class="block text-xs font-semibold text-slate-700 mb-1">Senha atual</label>
          <input id="modCurPw" type="password" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
        </div>
        <div>
          <label class="block text-xs font-semibold text-slate-700 mb-1">Nova senha (mínimo 6 caracteres)</label>
          <input id="modNewPw" type="password" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSavePw" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Salvar Senha</button>
    `,
  });
  document.getElementById("btnSavePw").onclick = async () => {
    const cur = document.getElementById("modCurPw").value;
    const nw = document.getElementById("modNewPw").value;
    if (!cur || nw.length < 6) {
      showToast("Informe a senha atual e uma nova senha com ao menos 6 caracteres.", "warning");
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
    } else {
      const body = await res.json().catch(() => ({}));
      showToast(body.detail || "Não foi possível alterar a senha.", "error");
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
  sel.innerHTML = stations.map((s) => `<option value="${s.id}" class="text-slate-900">${esc(s.name)}</option>`).join("");
  if (prev && stations.some((s) => String(s.id) === prev)) sel.value = prev;
  if (stations.length) {
    currentStationId = +sel.value;
    await trocarPosto();
  }
}

async function trocarPosto() {
  currentStationId = +document.getElementById("stationSelect").value;
  const res = await fetch(`/api/stations/${currentStationId}/config`, noCache);
  if (!res.ok) {
    showToast("Erro ao carregar configurações do posto.", "error");
    return;
  }
  const data = await res.json();

  shifts = data.shifts || [];
  employees = (data.employees || []).map((e) => ({ ...e, absences: e.absences || [] }));
  stationHistory = data.history || [];
  teamDirty = false;
  updateTeamDirtyUI();

  document.getElementById("navHistoryCount").textContent = stationHistory.length;

  if (data.default_start_date) document.getElementById("startDate").value = data.default_start_date;
  if (data.default_num_days) document.getElementById("numDays").value = data.default_num_days;

  selectedHolidays = new Map();
  for (const item of data.holidays || []) {
    if (typeof item === "string") selectedHolidays.set(item, "");
    else if (item && item.date) selectedHolidays.set(item.date, item.name || "");
  }

  await onPeriodChange(false);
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
    renderScheduleEmptyCta();
  }

  renderOverview();
  renderHistoryTable();
  const stObj = stations.find((s) => s.id === currentStationId);
  if (stObj && currentView) {
    navigateTo(currentView);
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

function renderOverview() {
  const stObj = stations.find((s) => s.id === currentStationId);
  if (!stObj) return;

  const latest = getLatestScheduleMeta();
  const menCount = employees.filter((e) => e.gender === "M").length;
  const womenCount = employees.filter((e) => e.gender === "F").length;
  const totalAbsences = employees.reduce((acc, e) => acc + (e.absences?.length || 0), 0);

  document.getElementById("ovStationCode").textContent = stObj.code ? `Posto ${stObj.code}` : "Posto Ativo";
  document.getElementById("ovStationName").textContent = stObj.name;
  document.getElementById("ovStatusText").textContent = latest
    ? `Última escala cobre ${formatBR(latest.start_date)} a ${formatBR(latest.end_date)} (${latest.num_days} dias). Pronto para virada automática a partir de ${formatBR(latest.next_start_date)}.`
    : "Este posto ainda não possui escala gerada. Siga o passo a passo abaixo para revisar turnos, equipe e gerar a primeira escala 5x2.";

  const heroActions = document.getElementById("ovHeroActions");
  if (canEditCurrent()) {
    heroActions.innerHTML = latest
      ? `
        <button onclick="abrirWizardNovaEscala('continue')" class="bg-amber-500 hover:bg-amber-400 text-slate-950 font-bold text-sm px-5 py-2.5 rounded-xl shadow-sm transition cursor-pointer">
          Gerar Próximo Período (${formatBR(latest.next_start_date)})
        </button>
        <button onclick="navigateTo('schedule')" class="bg-white/10 hover:bg-white/15 border border-white/20 text-white font-semibold text-sm px-4 py-2.5 rounded-xl transition cursor-pointer">
          Ver Mural Atual
        </button>
      `
      : `
        <button onclick="abrirWizardNovaEscala('fresh')" class="bg-amber-500 hover:bg-amber-400 text-slate-950 font-bold text-sm px-5 py-2.5 rounded-xl shadow-sm transition cursor-pointer">
          Criar Primeira Escala
        </button>
        <button onclick="navigateTo('team')" class="bg-white/10 hover:bg-white/15 border border-white/20 text-white font-semibold text-sm px-4 py-2.5 rounded-xl transition cursor-pointer">
          Revisar Turnos &amp; Equipe
        </button>
      `;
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
      <div class="text-xs text-slate-500 mt-1">${menCount}H (dom. 2x1) • ${womenCount}M (dom. 1x1)</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Turnos Ativos</div>
      <div class="font-display text-2xl font-extrabold text-slate-900 mt-1">${shifts.length} <span class="text-xs font-medium text-slate-500">turnos/dia</span></div>
      <div class="text-xs text-slate-500 mt-1">Mínimo diário total: ${shifts.reduce((a, s) => a + (+s.min_staff || 0), 0)} posições</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Feriados &amp; Ausências</div>
      <div class="font-display text-2xl font-extrabold text-slate-900 mt-1">${selectedHolidays.size} <span class="text-xs font-medium text-slate-500">feriados</span></div>
      <div class="text-xs text-slate-500 mt-1">${totalAbsences} ausência(s) registrada(s) na equipe</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Histórico do Posto</div>
      <div class="font-display text-2xl font-extrabold text-teal-700 mt-1">${stationHistory.length} <span class="text-xs font-medium text-slate-500">escala(s)</span></div>
      <div class="text-xs text-slate-500 mt-1">${latest ? `Última até ${formatBR(latest.end_date)}` : "Nenhuma escala salva"}</div>
    </div>
  `;

  // Checklist guiado de setup + operação contínua
  const hasManager = adminUsers.some((u) => u.role === "gerente" && (u.station_id === currentStationId || u.station_id === null));
  const steps = [
    {
      done: true,
      title: "1. Posto cadastrado",
      desc: `${stObj.name}${stObj.code ? ` (${stObj.code})` : ""} configurado no sistema.`,
      actionLabel: isAdminUser() ? "Gerenciar postos" : null,
      action: () => navigateTo("admin"),
    },
    {
      done: shifts.length > 0 && shifts.every((s) => computeShiftPreview(s).valid),
      title: "2. Turnos de trabalho definidos",
      desc: shifts.length ? `${shifts.length} turno(s) ativo(s): ${shifts.map((s) => `${s.name} (${s.start_hhmm}-${s.end_hhmm})`).join(", ")}.` : "Cadastre ao menos 1 turno com horários e mínimo de frentistas.",
      actionLabel: canEditCurrent() ? "Ajustar turnos" : null,
      action: () => navigateTo("team"),
    },
    {
      done: employees.length >= Math.max(2, shifts.reduce((a, s) => a + (+s.min_staff || 0), 0)),
      title: "3. Equipe de frentistas pronta",
      desc: `${employees.length} frentista(s) cadastrado(s) (${menCount}H / ${womenCount}M).`,
      actionLabel: canEditCurrent() ? "Gerenciar equipe" : null,
      action: () => navigateTo("team"),
    },
  ];

  if (isAdminUser()) {
    steps.push({
      done: hasManager,
      title: "4. Acesso de gerente / equipe (opcional)",
      desc: hasManager ? "Já existe gerente vinculado para operar este posto." : "Crie um usuário Gerente para delegar a geração mensal de escalas deste posto.",
      actionLabel: "Postos & Usuários",
      action: () => navigateTo("admin"),
    });
  }

  steps.push({
    done: stationHistory.length > 0,
    title: `${steps.length + 1}. Gerar e publicar a escala no mural`,
    desc: latest ? `Escala vigente salva até ${formatBR(latest.end_date)}. Pronta para impressão e CSV.` : "Use o assistente de 4 etapas para gerar sua primeira escala legal 5x2.",
    actionLabel: canEditCurrent() ? (latest ? "Gerar próximo mês" : "Iniciar assistente") : "Ver mural",
    action: () => (canEditCurrent() ? abrirWizardNovaEscala(latest ? "continue" : "fresh") : navigateTo("schedule")),
  });

  const doneCount = steps.filter((s) => s.done).length;
  document.getElementById("ovProgressBadge").textContent = `${doneCount}/${steps.length} concluídas`;

  const checklistEl = document.getElementById("ovChecklist");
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

  // Card de Virada Consecutiva
  const nextCard = document.getElementById("ovNextCycleCard");
  if (latest) {
    nextCard.innerHTML = `
      <div class="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-amber-700">
        <span class="w-2 h-2 rounded-full bg-amber-500"></span>
        Criação Consecutiva (Virada de Mês)
      </div>
      <h3 class="font-display text-base font-bold text-slate-900">Próximo período começa em ${formatBR(latest.next_start_date)}</h3>
      <p class="text-xs text-slate-600 leading-relaxed">
        Ao iniciar o próximo período, o sistema puxa automaticamente os dias seguidos e a sequência de domingos da escala encerrada em <strong>${formatBR(latest.end_date)}</strong>.
      </p>
      ${canEditCurrent() ? `<button onclick="abrirWizardNovaEscala('continue')" class="w-full bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold py-2.5 rounded-xl transition cursor-pointer">Iniciar Virada para ${formatBR(latest.next_start_date)} &rarr;</button>` : ""}
    `;
  } else {
    nextCard.innerHTML = `
      <div class="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-teal-700">
        <span class="w-2 h-2 rounded-full bg-teal-500"></span>
        Primeiro Ciclo do Posto
      </div>
      <h3 class="font-display text-base font-bold text-slate-900">Configure e gere sua 1ª escala</h3>
      <p class="text-xs text-slate-600 leading-relaxed">
        Após salvar a primeira escala, todas as escalas seguintes terão virada automática de domingos e dias consecutivos em 1 clique.
      </p>
      ${canEditCurrent() ? `<button onclick="abrirWizardNovaEscala('fresh')" class="w-full bg-amber-600 hover:bg-amber-700 text-white text-xs font-semibold py-2.5 rounded-xl transition cursor-pointer">Abrir Assistente de Nova Escala &rarr;</button>` : ""}
    `;
  }

  // Resumo de Turnos
  const shiftsSummaryEl = document.getElementById("ovShiftsSummary");
  shiftsSummaryEl.innerHTML = !shifts.length
    ? `<p class="text-slate-400">Nenhum turno cadastrado.</p>`
    : shifts
        .map((s) => {
          const prev = computeShiftPreview(s);
          const countFixed = employees.filter((e) => e.fixed_shift === s.name).length;
          return `
            <div class="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-slate-50 border border-slate-200/80">
              <div>
                <div class="font-bold text-slate-900">${esc(s.name)} <span class="font-normal text-slate-500">(${esc(s.start_hhmm)} – ${esc(s.end_hhmm)})</span></div>
                <div class="text-[11px] text-slate-500">${esc(prev.label)} • Mín. ${s.min_staff}/dia</div>
              </div>
              <span class="px-2 py-1 rounded-lg bg-white border border-slate-200 font-semibold text-slate-700">${countFixed} fixo(s)</span>
            </div>
          `;
        })
        .join("");
}

/* ===================== WIZARD NOVA ESCALA (4 ETAPAS) ===================== */

async function abrirWizardNovaEscala(mode = "auto", customStartISO = null) {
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

  // Em virada consecutiva, sugere feriados nacionais se não houver nenhum marcado dentro da janela
  if ((mode === "continue" || customStartISO) && countHolidaysInCurrentPeriod() === 0) {
    await sugerirFeriadosPeriodo(false);
  }

  syncRuleCardStyles();
  goWizardStep(1);
}

async function usarDataConsecutiva() {
  const latest = getLatestScheduleMeta();
  if (!latest) return;
  document.getElementById("startDate").value = latest.next_start_date;
  document.getElementById("numDays").value = latest.num_days || 35;
  await onPeriodChange(true);
  if (countHolidaysInCurrentPeriod() === 0) {
    await sugerirFeriadosPeriodo(true);
  }
  showToast(`Período ajustado para iniciar em ${formatBR(latest.next_start_date)}.`, "success");
}

function setDurationPreset(days) {
  document.getElementById("numDays").value = days;
  onPeriodChange(true);
}

function goWizardStep(step) {
  currentWizardStep = step;
  for (let s = 1; s <= 4; s++) {
    document.getElementById(`wizardStep-${s}`).classList.toggle("hidden", s !== step);
    const pill = document.getElementById(`stepBtn-${s}`);
    pill.classList.remove("active", "completed");
    if (s === step) pill.classList.add("active");
    else if (s < step) pill.classList.add("completed");
  }
  if (step === 2) {
    renderCalendar();
    renderWizardAbsences();
  }
  if (step === 4) {
    renderWizardReview();
  }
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
    ["ignoreFixedShift", "card-ignoreFixedShift"],
    ["prevent24hOvertime", "card-prevent24hOvertime"],
    ["preferLunchBackup", "card-preferLunchBackup"],
    ["compensateHolidays", "card-compensateHolidays"],
    ["allow30Break", "card-allow30Break"],
    ["allow8hRevezamento", "card-allow8hRevezamento"],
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

async function onPeriodChange(savePeriod = false) {
  const { startIso, numDays, endIso } = getCurrentPeriodBounds();
  if (startIso) {
    const dt = parseISODateLocal(startIso);
    calYear = dt.getFullYear();
    calMonth = dt.getMonth();

    const cap = legalWeeklyHoursForISO(startIso);
    document.getElementById("wizLegalCapBadge").innerHTML = `
      <span class="w-2 h-2 rounded-full bg-teal-600"></span>
      Teto semanal EC 141: <strong>${cap}h/sem</strong>
    `;
    document.getElementById("wizPeriodRangePreview").innerHTML =
      `Cobertura: <strong>${formatBR(startIso)}</strong> até <strong>${formatBR(endIso)}</strong> (${numDays} dias)`;
  }

  renderCalendar();
  renderWizardAbsences();
  if (savePeriod) {
    await salvarFeriadosPosto(true);
    await aplicarViradaAutomatica(false);
  }
}

async function aplicarViradaAutomatica(showFeedback = false) {
  const statusBox = document.getElementById("carryoverStatusBox");
  const listEl = document.getElementById("carryoverDetailsList");
  if (!currentStationId || !canEditCurrent()) return;

  const { startIso } = getCurrentPeriodBounds();
  if (!startIso) return;

  const res = await fetch(`/api/stations/${currentStationId}/carryover?start_date=${startIso}`, noCache);
  if (!res.ok) return;
  const data = await res.json();
  lastCarryoverData = data;

  if (!data.found) {
    statusBox.innerHTML = `<div class="p-2.5 rounded-lg bg-slate-100 text-slate-600">Nenhuma escala salva encerra no dia imediatamente anterior (${formatBR(addDaysISO(startIso, -1))}). Os contadores manuais da equipe serão mantidos.</div>`;
    listEl.innerHTML = "";
    if (showFeedback) showToast("Não há escala salva imediatamente anterior à data informada.", "info");
    return;
  }

  let updated = 0;
  const highlighted = [];
  for (const emp of employees) {
    const c = data.carryover[emp.id];
    if (c) {
      emp.prev_sundays_streak = c.prev_sundays_streak;
      emp.prev_consecutive_days = c.prev_consecutive_days;
      updated++;
      if (c.prev_sundays_streak > 0 || c.prev_consecutive_days >= 4) {
        highlighted.push({ emp, ...c });
      }
    }
  }
  renderEmployees();

  statusBox.innerHTML = `
    <div class="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-900 font-medium">
      Virada automática aplicada da escala encerrada em <strong>${formatBR(data.source_end_date)}</strong> (${updated} frentista(s) sincronizado(s)).
    </div>
  `;

  listEl.innerHTML = !highlighted.length
    ? `<div class="col-span-full text-[11px] text-slate-500 pt-1">Nenhum frentista em alerta de domingo consecutivo ou sequência longa na virada.</div>`
    : highlighted
        .map(
          ({ emp, prev_sundays_streak, prev_consecutive_days }) => `
          <div class="bg-white border border-slate-200 rounded-lg px-2.5 py-2 text-[11px]">
            <div class="font-bold text-slate-800">${esc(emp.name)} <span class="font-normal text-slate-400">(${emp.gender})</span></div>
            <div class="text-slate-600 mt-0.5">
              ${prev_sundays_streak > 0 ? `<span class="text-amber-700 font-semibold">${prev_sundays_streak} dom. seg.</span>` : ""}
              ${prev_sundays_streak > 0 && prev_consecutive_days > 0 ? " • " : ""}
              ${prev_consecutive_days > 0 ? `<span>${prev_consecutive_days} dias seguidos</span>` : ""}
            </div>
          </div>
        `
        )
        .join("");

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
    showToast(b.detail || "Erro ao salvar feriados do posto.", "error");
  }
}

async function sugerirFeriadosPeriodo(saveAfter = false) {
  const { startIso, endIso } = getCurrentPeriodBounds();
  if (!startIso) return;
  const start = parseISODateLocal(startIso);
  const end = parseISODateLocal(endIso);
  const known = getAllKnownHolidaysMap([start.getFullYear(), end.getFullYear()]);
  let added = 0;
  for (const [iso, label] of known) {
    if (iso >= startIso && iso <= endIso && !selectedHolidays.has(iso)) {
      selectedHolidays.set(iso, label);
      added++;
    }
  }
  renderCalendar();
  if (saveAfter) {
    await salvarFeriadosPosto(true);
    showToast(added > 0 ? `${added} feriado(s) nacional(is) adicionado(s) ao período.` : "Nenhum novo feriado nacional encontrado neste período.", "info");
  }
}

async function limparFeriados() {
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

function abrirModalNomeFeriado(iso, initialName = "") {
  openGenericModal({
    title: `Feriado em ${formatBR(iso)}`,
    bodyHtml: `
      <div class="space-y-2">
        <label class="block text-xs font-semibold text-slate-700">Nome do feriado (opcional)</label>
        <input id="modHolidayName" type="text" value="${esc(initialName)}" placeholder="Ex: Aniversário da Cidade / Padroeiro"
          class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
      </div>
    `,
    footerHtml: `
      <button type="button" onclick="closeGenericModal()" class="px-4 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 cursor-pointer">Cancelar</button>
      <button type="button" id="btnSaveHolidayName" class="px-4 py-2 rounded-lg text-xs font-semibold bg-teal-700 hover:bg-teal-800 text-white cursor-pointer">Salvar Feriado</button>
    `,
  });
  const inp = document.getElementById("modHolidayName");
  inp.focus();
  const commit = async () => {
    selectedHolidays.set(iso, inp.value.trim());
    closeGenericModal();
    renderCalendar();
    await salvarFeriadosPosto(false);
  };
  document.getElementById("btnSaveHolidayName").onclick = commit;
  inp.onkeydown = (e) => {
    if (e.key === "Enter") commit();
  };
}

async function toggleHoliday(iso) {
  if (selectedHolidays.has(iso)) {
    selectedHolidays.delete(iso);
    renderCalendar();
    await salvarFeriadosPosto(false);
  } else {
    const known = getKnownHolidaysForYear(+iso.slice(0, 4));
    if (known.has(iso)) {
      selectedHolidays.set(iso, known.get(iso));
      renderCalendar();
      await salvarFeriadosPosto(false);
    } else {
      abrirModalNomeFeriado(iso, "");
    }
  }
}

function renderCalendar() {
  const meses = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"];
  document.getElementById("calMonthTitle").textContent = `${meses[calMonth]} ${calYear}`;
  const stObj = stations.find((s) => s.id === currentStationId);
  document.getElementById("calStationName").textContent = stObj ? stObj.name : "";
  document.getElementById("calHolidayCount").textContent = `(${selectedHolidays.size} marcado(s))`;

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
    const isSel = selectedHolidays.has(iso);
    const isKnown = known.has(iso);
    const inPeriod = startIso && iso >= startIso && iso <= endIso;
    const isSun = dt.getDay() === 0;

    let cls = "py-1.5 rounded-lg border text-center cursor-pointer transition relative ";
    if (isSel) cls += "bg-violet-600 text-white border-violet-700 font-bold shadow-xs";
    else if (inPeriod) cls += isSun ? "bg-amber-50 border-teal-200 text-amber-800 hover:bg-violet-100 font-semibold" : "bg-teal-50/70 border-teal-200 text-slate-800 hover:bg-violet-100";
    else cls += "bg-white border-slate-100 text-slate-400 hover:bg-slate-100";

    const customName = selectedHolidays.get(iso);
    const title = isSel ? customName || "Feriado marcado" : isKnown ? known.get(iso) : "Clique para marcar e nomear feriado";
    const dot = isKnown && !isSel ? `<span class="block w-1 h-1 rounded-full bg-violet-500 mx-auto mt-0.5"></span>` : "";
    html += `<button type="button" onclick="toggleHoliday('${iso}')" title="${esc(title)}" class="${cls}">${d}${dot}</button>`;
  }
  document.getElementById("calDaysGrid").innerHTML = html;

  const sorted = Array.from(selectedHolidays.entries()).sort(([a], [b]) => a.localeCompare(b));
  const tagsEl = document.getElementById("selectedHolidaysTags");
  tagsEl.innerHTML = !sorted.length
    ? `<span class="text-slate-400">Nenhum feriado marcado para este posto.</span>`
    : sorted
        .map(([iso, nome]) => {
          const label = nome ? ` — ${esc(nome)}` : ` — <em class="text-violet-700/70">(sem nome)</em>`;
          return `<span class="inline-flex items-center gap-1.5 bg-violet-100 text-violet-900 px-2.5 py-1 rounded-full border border-violet-200">
            <strong>${formatBR(iso)}</strong>${label}
            <button type="button" onclick="abrirModalNomeFeriado('${iso}', '${esc(nome)}')" class="text-teal-800 hover:underline font-semibold cursor-pointer ml-1">Editar</button>
            <button type="button" onclick="toggleHoliday('${iso}')" class="hover:text-red-700 font-bold cursor-pointer">&times;</button>
          </span>`;
        })
        .join("");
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
    ? `<div class="p-4 rounded-xl bg-slate-50 border border-dashed border-slate-200 text-center text-slate-500">Nenhuma ausência cadastrada neste período.<br/>Use "+ Lançar" se algum frentista tiver férias, atestado ou folga.</div>`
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
    showToast("Cadastre frentistas em Equipe & Turnos primeiro.", "warning");
    return;
  }
  openGenericModal({
    title: "Lançar Ausência",
    bodyHtml: `
      <div class="space-y-3">
        <label class="block text-xs font-semibold text-slate-700">Selecione o frentista</label>
        <select id="quickAbsEmp" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600">
          ${employees.map((e, idx) => `<option value="${idx}">${esc(e.name)} (${e.gender} • ${esc(e.fixed_shift || "Rodízio")})</option>`).join("")}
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

function renderWizardReview() {
  const { startIso, numDays, endIso } = getCurrentPeriodBounds();
  const cap = legalWeeklyHoursForISO(startIso);
  const holInPeriod = countHolidaysInCurrentPeriod();
  const absItems = getAbsencesOverlappingPeriod();
  const men = employees.filter((e) => e.gender === "M").length;
  const women = employees.filter((e) => e.gender === "F").length;

  document.getElementById("wizReviewSummary").innerHTML = `
    <div class="rounded-xl border border-slate-200 p-4 bg-slate-50/70 space-y-1">
      <div class="text-[11px] font-bold uppercase text-slate-500">Período e Teto Legal</div>
      <div class="font-display text-base font-bold text-slate-900">${formatBR(startIso)} a ${formatBR(endIso)}</div>
      <div class="text-xs text-slate-600">${numDays} dias • Teto EC 141: <strong>${cap}h/sem</strong></div>
      <div class="text-xs ${lastCarryoverData?.found ? "text-emerald-700 font-semibold" : "text-slate-500"}">
        ${lastCarryoverData?.found ? `Virada automática aplicada (${formatBR(lastCarryoverData.source_end_date)})` : "Sem virada automática anterior"}
      </div>
    </div>
    <div class="rounded-xl border border-slate-200 p-4 bg-slate-50/70 space-y-1">
      <div class="text-[11px] font-bold uppercase text-slate-500">Turnos e Equipe</div>
      <div class="font-display text-base font-bold text-slate-900">${shifts.length} turno(s) • ${employees.length} frentistas</div>
      <div class="text-xs text-slate-600">${men}H (2x1) • ${women}M (1x1)</div>
      <div class="text-xs text-slate-600">Modo: <strong>${document.getElementById("ignoreFixedShift").checked ? "Rodízio livre" : "Respeitando turno fixo"}</strong></div>
    </div>
    <div class="rounded-xl border border-slate-200 p-4 bg-slate-50/70 space-y-1">
      <div class="text-[11px] font-bold uppercase text-slate-500">Feriados e Ausências</div>
      <div class="font-display text-base font-bold text-slate-900">${holInPeriod} feriado(s) • ${absItems.length} ausência(s)</div>
      <div class="text-xs text-slate-600">Almoço &ge; 3: <strong>${document.getElementById("preferLunchBackup").checked ? "Priorizado" : "Desligado"}</strong></div>
      <div class="text-xs text-slate-600">Feriado: <strong>${document.getElementById("compensateHolidays").checked ? "Folga compensatória" : "Apurar p/ dobro"}</strong></div>
    </div>
  `;

  const alerts = [];
  if (!shifts.length || !employees.length) {
    alerts.push({ level: "error", text: "Cadastre ao menos 1 turno e 1 frentista em Equipe & Turnos antes de gerar." });
  }
  const invalidShifts = shifts.filter((s) => !computeShiftPreview(s).valid);
  if (invalidShifts.length) {
    alerts.push({ level: "error", text: `Há turno(s) com horário ou intervalo inválido: ${invalidShifts.map((s) => s.name).join(", ")}.` });
  }
  const minRequired = shifts.reduce((acc, s) => acc + (+s.min_staff || 0), 0);
  if (employees.length < Math.ceil((minRequired * 7) / 5)) {
    alerts.push({
      level: "warning",
      text: `Atenção à capacidade: o mínimo diário soma ${minRequired} posições; na escala 5x2 geralmente são necessários pelo menos ${Math.ceil((minRequired * 7) / 5)} frentistas disponíveis.`,
    });
  }

  document.getElementById("wizReadinessAlerts").innerHTML = alerts
    .map((a) =>
      a.level === "error"
        ? `<div class="p-3 rounded-xl bg-red-50 border border-red-200 text-red-800 text-xs font-medium">${esc(a.text)}</div>`
        : `<div class="p-3 rounded-xl bg-amber-50 border border-amber-200 text-amber-900 text-xs font-medium">${esc(a.text)}</div>`
    )
    .join("");
}

async function gerarEscala() {
  clearWizardError();
  const btn = document.getElementById("btnGenerate");
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span><span>Otimizando escala (CP-SAT)...</span>`;

  try {
    const { startIso, numDays } = getCurrentPeriodBounds();
    const res = await fetch(`/api/stations/${currentStationId}/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        start_date: startIso,
        num_days: numDays,
        holidays: holidaysPayloadArray(),
        shifts,
        employees,
        ignore_fixed_shift: document.getElementById("ignoreFixedShift").checked,
        prevent_24h_window_overtime: document.getElementById("prevent24hOvertime").checked,
        allow_30min_break_cct: document.getElementById("allow30Break").checked,
        allow_8h_revezamento_cct: document.getElementById("allow8hRevezamento").checked,
        compensate_holidays_in_scale: document.getElementById("compensateHolidays").checked,
        prefer_lunch_backup: document.getElementById("preferLunchBackup").checked,
        save_to_history: true,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showWizardError(data.detail || "Não foi possível gerar a escala com os parâmetros atuais.");
      return;
    }

    lastResult = data;
    teamDirty = false;
    updateTeamDirtyUI();

    const cfg = await (await fetch(`/api/stations/${currentStationId}/config`, noCache)).json();
    stationHistory = cfg.history || [];
    document.getElementById("navHistoryCount").textContent = stationHistory.length;
    activeScheduleId = stationHistory[0]?.id || null;
    renderSchedulePicker();
    renderResult(data);
    renderOverview();
    renderHistoryTable();
    if (isAdminUser()) await carregarAdminDados();

    showToast("Escala gerada e salva no histórico com sucesso!", "success");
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
      return `<option value="${h.id}" ${h.id === activeScheduleId ? "selected" : ""}>${formatBR(h.start_date)} a ${formatBR(endISO)} (${h.num_days}d) • ${esc(h.created_by)}</option>`;
    })
    .join("");
}

async function abrirEscalaSalva(id, switchToView = false) {
  if (!id) return;
  const res = await fetch(`/api/schedules/${id}`, noCache);
  if (!res.ok) {
    showToast("Não foi possível carregar a escala selecionada.", "error");
    return;
  }
  activeScheduleId = id;
  lastResult = await res.json();
  renderSchedulePicker();
  renderResult(lastResult);
  if (switchToView) navigateTo("schedule");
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

function renderResult(data) {
  document.getElementById("scheduleEmptyState").classList.add("hidden");
  document.getElementById("resultSection").classList.remove("hidden");
  document.getElementById("btnExport").disabled = false;
  document.getElementById("btnPrint").disabled = false;

  const stObj = stations.find((s) => s.id === currentStationId);
  const firstDay = data.days[0]?.date_br || "";
  const lastDay = data.days[data.days.length - 1]?.date_br || "";
  document.getElementById("muralTitle").textContent = `ESCALA DE TRABALHO — ${stObj ? stObj.name : "Posto"}${stObj?.code ? ` (${stObj.code})` : ""}`;
  document.getElementById("muralSubtitle").textContent = `Período: ${firstDay} a ${lastDay} (${data.num_days} dias) • Teto semanal EC 141: ${data.legal_weekly_cap}h`;

  document.getElementById("kpiRow").innerHTML = `
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Período</div>
      <div class="font-display text-xl font-extrabold text-slate-900 mt-1">${data.num_days} dias</div>
      <div class="text-[11px] text-slate-500 mt-0.5">${firstDay} a ${lastDay}</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Teto Semanal (EC 141)</div>
      <div class="font-display text-xl font-extrabold text-teal-700 mt-1">${data.legal_weekly_cap}h/sem</div>
      <div class="text-[11px] text-slate-500 mt-0.5">100% dentro do limite legal</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Dias c/ Almoço Apertado</div>
      <div class="font-display text-xl font-extrabold mt-1 ${data.lunch_alert_days > 0 ? "text-amber-600" : "text-emerald-600"}">${data.lunch_alert_days} dias</div>
      <div class="text-[11px] text-slate-500 mt-0.5">Turnos com menos de 3 pessoas</div>
    </div>
    <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
      <div class="text-xs font-semibold text-slate-500 uppercase">Trocas de Turno</div>
      <div class="font-display text-xl font-extrabold text-slate-900 mt-1">${data.shift_switches_total}</div>
      <div class="text-[11px] text-slate-500 mt-0.5">Alternâncias no período</div>
    </div>
  `;

  // Popular filtro de frentistas
  const filterSel = document.getElementById("employeeFilter");
  const prevFilter = filterSel.value;
  filterSel.innerHTML =
    `<option value="">Todos os frentistas (${data.employee_summary.length})</option>` +
    data.employee_summary.map((e) => `<option value="${esc(e.id)}">${esc(e.name)} (${e.gender})</option>`).join("");
  if (prevFilter && data.employee_summary.some((e) => e.id === prevFilter)) filterSel.value = prevFilter;

  renderScheduleMatrix();
  renderAuditTable(data);
}

function getShiftBadgeClass(val, shiftNames) {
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
  if (!lastResult) return;
  const data = lastResult;
  const selectedEmpId = document.getElementById("employeeFilter").value;
  const empCols = selectedEmpId ? data.employee_summary.filter((e) => e.id === selectedEmpId) : data.employee_summary;
  const shiftCols = Object.keys(data.days[0]?.shift_counts || {});

  let html = `<thead><tr class="bg-slate-100 text-left border-b border-slate-200 text-slate-700">
    <th class="p-2.5 whitespace-nowrap sticky-col bg-slate-100 font-bold">Data</th>
    <th class="p-2.5 whitespace-nowrap font-bold">Dia</th>
    ${empCols.map((e) => `<th class="p-2.5 whitespace-nowrap font-bold">${esc(e.name)}</th>`).join("")}
    ${shiftCols.map((s) => `<th class="p-2.5 whitespace-nowrap text-center no-print font-bold">Qtd ${esc(s)}</th>`).join("")}
  </tr></thead><tbody>`;

  for (const day of data.days) {
    const bg = day.is_holiday ? "bg-violet-50/80" : day.is_sunday ? "bg-amber-50/70" : "bg-white hover:bg-slate-50/80";
    const stickyBg = day.is_holiday ? "bg-violet-50" : day.is_sunday ? "bg-amber-50" : "bg-white";
    const holBadge = day.is_holiday
      ? `<span title="${esc(day.holiday_name || "Feriado")}" class="ml-1.5 px-1.5 py-0.5 bg-violet-200 text-violet-950 rounded text-[10px] font-bold">${esc(day.holiday_name || "FER")}</span>`
      : "";
    html += `<tr class="border-b border-slate-100 ${bg}">
      <td class="p-2 font-semibold whitespace-nowrap sticky-col ${stickyBg} text-slate-900">${day.date_br}${holBadge}</td>
      <td class="p-2 font-medium ${day.is_sunday ? "text-amber-800 font-bold" : "text-slate-600"}">${day.weekday}</td>`;
    for (const emp of empCols) {
      const val = day.assignments[emp.id];
      const badge = getShiftBadgeClass(val, shiftCols);
      html += `<td class="p-1.5"><span class="inline-block px-2 py-0.5 rounded-md font-semibold text-[11px] whitespace-nowrap ${badge}">${esc(val)}</span></td>`;
    }
    for (const s of shiftCols) {
      const cnt = day.shift_counts[s];
      html += `<td class="p-2 text-center no-print ${cnt < 3 ? "text-amber-700 font-bold" : "text-slate-600"}">${cnt}</td>`;
    }
    html += `</tr>`;
  }
  document.getElementById("scheduleTable").innerHTML = html + `</tbody>`;
}

function renderAuditTable(data) {
  let sumHtml = `<thead><tr class="bg-slate-100 text-left border-b border-slate-200 text-slate-700">
    <th class="p-2.5 font-bold">Frentista</th><th class="p-2.5 font-bold">Gênero</th><th class="p-2.5 font-bold">Modo</th>
    <th class="p-2.5 font-bold">Trab.</th><th class="p-2.5 font-bold">Folgas</th><th class="p-2.5 font-bold">Ausências</th><th class="p-2.5 font-bold">Dom.</th>
    <th class="p-2.5 font-bold">Máx Seg.</th><th class="p-2.5 font-bold">Máx h/sem</th><th class="p-2.5 font-bold">Noturnas</th>
    <th class="p-2.5 font-bold">Trocas</th><th class="p-2.5 font-bold">Feriados</th>
  </tr></thead><tbody>`;
  for (const s of data.employee_summary) {
    sumHtml += `<tr class="border-b border-slate-100 hover:bg-slate-50">
      <td class="p-2.5 font-semibold text-slate-900">${esc(s.name)}</td>
      <td class="p-2.5">${s.gender}</td>
      <td class="p-2.5 text-slate-600">${esc(s.fixed_shift)}</td>
      <td class="p-2.5 font-medium">${s.days_worked}</td>
      <td class="p-2.5 text-emerald-700 font-medium">${s.days_off}</td>
      <td class="p-2.5">${s.absence_days ?? 0}</td>
      <td class="p-2.5 font-medium">${s.sundays_worked}</td>
      <td class="p-2.5">${s.max_consecutive_days}</td>
      <td class="p-2.5 font-semibold text-teal-800">${s.max_weekly_hours}h</td>
      <td class="p-2.5">${s.night_hours}h</td>
      <td class="p-2.5">${s.shift_switches}</td>
      <td class="p-2.5 font-bold ${s.holidays_worked > 0 ? "text-violet-700" : "text-slate-500"}">${s.holidays_worked}</td>
    </tr>`;
  }
  document.getElementById("summaryTable").innerHTML = sumHtml + `</tbody>`;
}

function imprimirMural() {
  if (!lastResult) return;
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
  if (!lastResult) return;
  const sep = ";";
  const empCols = lastResult.employee_summary;
  const shiftCols = Object.keys(lastResult.days[0]?.shift_counts || {});
  const header = ["Data", "Dia", "Feriado", ...empCols.map((e) => `${e.name} (${e.gender})`), ...shiftCols.map((s) => `Qtd ${s}`)];
  const rows = [header.join(sep)];
  for (const d of lastResult.days) {
    const ferTxt = d.is_holiday ? d.holiday_name || "SIM" : "";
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
  const badge = document.getElementById("teamDirtyBadge");
  if (badge) badge.classList.toggle("hidden", !teamDirty);
  const men = employees.filter((e) => e.gender === "M").length;
  const women = employees.filter((e) => e.gender === "F").length;
  const stats = document.getElementById("teamStatsLine");
  if (stats) stats.textContent = `${shifts.length} turno(s) • ${employees.length} frentista(s) (${men}H / ${women}M)`;
}

function renderShifts() {
  updateTeamDirtyUI();
  const el = document.getElementById("shiftsContainer");
  if (!shifts.length) {
    el.innerHTML = `<div class="p-4 rounded-xl border border-dashed border-slate-300 text-center text-xs text-slate-500">Nenhum turno cadastrado. Clique em "+ Turno".</div>`;
    return;
  }
  el.innerHTML = shifts
    .map((s, idx) => {
      const prev = computeShiftPreview(s);
      return `
        <div class="bg-slate-50 p-3.5 rounded-xl border border-slate-200 space-y-2.5">
          <div class="grid grid-cols-12 gap-2 items-center text-xs">
            <div class="col-span-4">
              <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Nome</label>
              <input class="w-full border border-slate-300 rounded-lg px-2 py-1.5 bg-white font-semibold" value="${esc(s.name)}" onchange="shifts[${idx}].name=this.value; markTeamDirty(); renderEmployees(); renderShifts();" />
            </div>
            <div class="col-span-2">
              <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Início</label>
              <input class="w-full border border-slate-300 rounded-lg px-1.5 py-1.5 bg-white text-center" value="${esc(s.start_hhmm)}" onchange="shifts[${idx}].start_hhmm=this.value; markTeamDirty(); renderShifts();" />
            </div>
            <div class="col-span-2">
              <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Fim</label>
              <input class="w-full border border-slate-300 rounded-lg px-1.5 py-1.5 bg-white text-center" value="${esc(s.end_hhmm)}" onchange="shifts[${idx}].end_hhmm=this.value; markTeamDirty(); renderShifts();" />
            </div>
            <div class="col-span-2">
              <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Int.(m)</label>
              <input type="number" min="0" class="w-full border border-slate-300 rounded-lg px-1.5 py-1.5 bg-white text-center" value="${s.break_minutes}" onchange="shifts[${idx}].break_minutes=+this.value; markTeamDirty(); renderShifts();" />
            </div>
            <div class="col-span-2">
              <label class="block text-[10px] font-semibold text-slate-500 uppercase mb-0.5">Mín.</label>
              <input type="number" min="1" class="w-full border border-slate-300 rounded-lg px-1.5 py-1.5 bg-white text-center" value="${s.min_staff}" onchange="shifts[${idx}].min_staff=+this.value; markTeamDirty(); renderShifts();" />
            </div>
          </div>
          <div class="flex items-center justify-between text-[11px]">
            <span class="${!prev.valid ? "text-red-600 font-semibold" : prev.warnBreak ? "text-amber-700 font-medium" : "text-slate-600"}">
              ${esc(prev.label)}${prev.warnBreak ? " (int. < 60m requer CCT)" : ""}
            </span>
            <button type="button" onclick="shifts.splice(${idx},1); markTeamDirty(); renderShifts(); renderEmployees();" class="text-red-600 hover:underline font-semibold cursor-pointer">Remover</button>
          </div>
        </div>
      `;
    })
    .join("");
}

function renderEmployees() {
  document.getElementById("empCount").textContent = employees.length;
  updateTeamDirtyUI();
  const term = (document.getElementById("empSearch")?.value || "").trim().toLowerCase();
  const tbody = document.getElementById("employeesBody");
  const rows = employees
    .map((e, idx) => ({ e, idx }))
    .filter(({ e }) => !term || e.name.toLowerCase().includes(term));

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="py-6 text-center text-slate-400">Nenhum frentista encontrado.</td></tr>`;
    return;
  }

  tbody.innerHTML = rows
    .map(({ e, idx }) => {
      const absCount = (e.absences || []).length;
      return `<tr class="border-b border-slate-100 hover:bg-slate-50/70">
        <td class="py-1.5 pr-2"><input class="w-full border border-slate-300 rounded-lg px-2 py-1 bg-white font-medium" value="${esc(e.name)}" onchange="employees[${idx}].name=this.value; markTeamDirty();" /></td>
        <td class="py-1.5 pr-2">
          <select class="border border-slate-300 rounded-lg px-1.5 py-1 bg-white" onchange="employees[${idx}].gender=this.value; markTeamDirty();">
            <option value="M" ${e.gender === "M" ? "selected" : ""}>M</option>
            <option value="F" ${e.gender === "F" ? "selected" : ""}>F</option>
          </select>
        </td>
        <td class="py-1.5 pr-2">
          <select class="border border-slate-300 rounded-lg px-1.5 py-1 bg-white" onchange="employees[${idx}].fixed_shift = this.value || null; markTeamDirty();">
            <option value="" ${!e.fixed_shift ? "selected" : ""}>Rodízio</option>
            ${shifts.map((s) => `<option value="${esc(s.name)}" ${e.fixed_shift === s.name ? "selected" : ""}>${esc(s.name)}</option>`).join("")}
          </select>
        </td>
        <td class="py-1.5 pr-2">
          <select class="border border-slate-300 rounded-lg px-1.5 py-1 bg-white" onchange="employees[${idx}].prev_sundays_streak=+this.value; markTeamDirty();">
            <option value="0" ${e.prev_sundays_streak === 0 ? "selected" : ""}>0</option>
            <option value="1" ${e.prev_sundays_streak === 1 ? "selected" : ""}>1</option>
            <option value="2" ${e.prev_sundays_streak === 2 ? "selected" : ""}>2</option>
          </select>
        </td>
        <td class="py-1.5 pr-2"><input type="number" min="0" max="6" class="w-12 border border-slate-300 rounded-lg px-1.5 py-1 bg-white text-center" value="${e.prev_consecutive_days}" onchange="employees[${idx}].prev_consecutive_days=+this.value; markTeamDirty();" /></td>
        <td class="py-1.5 pr-2">
          <button type="button" onclick="abrirModalAusencias(${idx})" class="px-2.5 py-1 rounded-lg border text-[11px] cursor-pointer ${absCount > 0 ? "bg-amber-100 border-amber-300 text-amber-900 font-semibold" : "bg-slate-50 border-slate-200 text-slate-600 hover:bg-slate-100"}">
            Ausências (${absCount})
          </button>
        </td>
        <td class="py-1.5 text-right"><button type="button" onclick="employees.splice(${idx},1); markTeamDirty(); renderEmployees();" class="text-red-500 hover:text-red-700 font-bold text-base leading-none cursor-pointer">&times;</button></td>
      </tr>`;
    })
    .join("");
}

function addShift() {
  shifts.push({ name: `Turno ${shifts.length + 1}`, start_hhmm: "22:00", end_hhmm: "30:00", break_minutes: 60, min_staff: 2 });
  markTeamDirty();
  renderShifts();
  renderEmployees();
}

function addEmployee() {
  const n = employees.length + 1;
  employees.push({
    id: `E${Date.now()}_${n}`,
    name: `Frentista ${n}`,
    gender: "M",
    fixed_shift: shifts[0]?.name || null,
    prev_sundays_streak: 0,
    prev_consecutive_days: 0,
    absences: [],
  });
  markTeamDirty();
  renderEmployees();
}

async function salvarCadastroPosto() {
  const res = await fetch(`/api/stations/${currentStationId}/config`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shifts, employees }),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    showToast(b.detail || "Erro ao salvar cadastro.", "error");
    return;
  }
  teamDirty = false;
  updateTeamDirtyUI();
  renderOverview();
  if (isAdminUser()) await carregarAdminDados();
  showToast("Turnos, equipe e ausências salvos com sucesso!", "success");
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

function adicionarAusencia() {
  const start = document.getElementById("absStart").value;
  const end = document.getElementById("absEnd").value || start;
  if (!start) {
    showToast("Informe a data inicial da ausência.", "warning");
    return;
  }
  if (end < start) {
    showToast("A data final deve ser maior ou igual à inicial.", "warning");
    return;
  }
  const emp = employees[editingAbsenceEmpIdx];
  emp.absences = emp.absences || [];
  emp.absences.push({
    start,
    end,
    type: document.getElementById("absType").value,
    note: document.getElementById("absNote").value.trim(),
  });
  markTeamDirty();
  renderModalAusencias();
  showToast("Ausência adicionada. Lembre-se de salvar a equipe ou gerar a escala.", "info");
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
            return `
              <tr class="border-b border-slate-100 hover:bg-slate-50">
                <td class="py-3 px-3 font-bold text-slate-900 whitespace-nowrap">
                  ${formatBR(h.start_date)} a ${formatBR(endISO)}
                  ${isActive ? `<span class="ml-1.5 px-2 py-0.5 rounded-full bg-teal-100 text-teal-800 text-[10px] font-bold">Aberta</span>` : ""}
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
        showToast(b.detail || "Erro ao excluir escala.", "error");
        return;
      }
      const cfg = await (await fetch(`/api/stations/${currentStationId}/config`, noCache)).json();
      stationHistory = cfg.history || [];
      document.getElementById("navHistoryCount").textContent = stationHistory.length;
      if (activeScheduleId === id) {
        activeScheduleId = stationHistory[0]?.id || null;
        if (activeScheduleId) await abrirEscalaSalva(activeScheduleId, false);
        else {
          lastResult = null;
          document.getElementById("resultSection").classList.add("hidden");
          document.getElementById("scheduleEmptyState").classList.remove("hidden");
          document.getElementById("btnExport").disabled = true;
          document.getElementById("btnPrint").disabled = true;
          renderScheduleEmptyCta();
        }
      }
      renderSchedulePicker();
      renderHistoryTable();
      renderOverview();
      showToast("Escala removida do histórico.", "success");
    },
  });
}

/* ===================== VIEW: ADMINISTRAÇÃO ===================== */

function onNewUserRoleChange() {
  const role = document.getElementById("newUserRole").value;
  const stSel = document.getElementById("newUserStation");
  stSel.disabled = role === "admin";
  if (role === "admin") stSel.value = "";
}

async function carregarAdminDados() {
  if (!isAdminUser()) return;
  const [stRes, uRes] = await Promise.all([fetch("/api/stations", noCache), fetch("/api/users", noCache)]);
  if (stRes.ok) stations = await stRes.json();
  if (uRes.ok) adminUsers = await uRes.json();

  document.getElementById("adminStationsList").innerHTML = stations
    .map(
      (s) => `
      <div class="flex items-center justify-between gap-2 bg-slate-50 px-3.5 py-3 rounded-xl border border-slate-200">
        <div>
          <div class="text-sm font-bold text-slate-900">${esc(s.name)} ${s.code ? `<span class="text-xs font-medium text-slate-500">(${esc(s.code)})</span>` : ""}</div>
          <div class="text-[11px] text-slate-500 mt-0.5">${s.emp_count ?? 0} frentista(s) • ${s.schedule_count ?? 0} escala(s) salva(s)</div>
        </div>
        <div class="flex items-center gap-2 shrink-0 text-xs">
          <button onclick="abrirModalEditarPosto(${s.id})" class="text-teal-700 hover:underline font-semibold cursor-pointer">Editar</button>
          <button onclick="confirmarExcluirPosto(${s.id})" class="text-red-600 hover:underline font-semibold cursor-pointer">Excluir</button>
        </div>
      </div>
    `
    )
    .join("");

  document.getElementById("newUserStation").innerHTML =
    `<option value="">Todos os postos</option>` + stations.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
  onNewUserRoleChange();

  const roleBadge = {
    admin: "bg-slate-900 text-white",
    gerente: "bg-teal-100 text-teal-900",
    usuario: "bg-slate-200 text-slate-700",
  };

  document.getElementById("adminUsersList").innerHTML = adminUsers
    .map(
      (u) => `
      <div class="flex items-center justify-between gap-2 bg-slate-50 px-3.5 py-2.5 rounded-xl border border-slate-200 text-xs">
        <div class="min-w-0">
          <span class="font-bold text-slate-900">${esc(u.username)}</span>
          <span class="ml-1.5 px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${roleBadge[u.role] || roleBadge.usuario}">${u.role}</span>
          <div class="text-[11px] text-slate-500 mt-0.5">${esc(u.station_name || "Acesso a todos os postos")}</div>
        </div>
        <div class="flex items-center gap-2.5 shrink-0">
          <button onclick="abrirModalResetSenha(${u.id}, '${esc(u.username)}')" class="text-teal-700 hover:underline font-semibold cursor-pointer">Resetar Senha</button>
          ${u.id !== currentUser.id ? `<button onclick="confirmarExcluirUsuario(${u.id}, '${esc(u.username)}')" class="text-red-600 hover:underline font-semibold cursor-pointer">Excluir</button>` : ""}
        </div>
      </div>
    `
    )
    .join("");
}

async function criarPosto() {
  const name = document.getElementById("newStationName").value.trim();
  const code = document.getElementById("newStationCode").value.trim();
  if (name.length < 2) return;
  const res = await fetch("/api/stations", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, code }),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    showToast(b.detail || "Erro ao criar posto.", "error");
    return;
  }
  document.getElementById("newStationName").value = "";
  document.getElementById("newStationCode").value = "";
  await carregarPostos();
  await carregarAdminDados();
  showToast(`Posto "${name}" criado com turnos padrão Manhã e Tarde!`, "success");
}

function abrirModalEditarPosto(id) {
  const st = stations.find((s) => s.id === id);
  if (!st) return;
  openGenericModal({
    title: "Editar Posto",
    bodyHtml: `
      <div class="space-y-3">
        <div>
          <label class="block text-xs font-semibold text-slate-700 mb-1">Nome do Posto</label>
          <input id="modStName" value="${esc(st.name)}" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
        </div>
        <div>
          <label class="block text-xs font-semibold text-slate-700 mb-1">Sigla (opcional)</label>
          <input id="modStCode" value="${esc(st.code || "")}" class="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm outline-none focus:border-teal-600" />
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
    if (newName.length < 2) {
      showToast("Informe um nome válido.", "warning");
      return;
    }
    const res = await fetch(`/api/stations/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: newName, code: newCode }),
    });
    if (!res.ok) {
      const b = await res.json().catch(() => ({}));
      showToast(b.detail || "Erro ao editar posto.", "error");
      return;
    }
    closeGenericModal();
    await carregarPostos();
    await carregarAdminDados();
    showToast("Posto atualizado!", "success");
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
        showToast(b.detail || "Não foi possível excluir o posto.", "error");
        return;
      }
      await carregarPostos();
      await carregarAdminDados();
      showToast("Posto excluído.", "success");
    },
  });
}

async function criarUsuario() {
  const st = document.getElementById("newUserStation").value;
  const role = document.getElementById("newUserRole").value;
  const res = await fetch("/api/users", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username: document.getElementById("newUsername").value.trim(),
      password: document.getElementById("newUserPass").value,
      role,
      station_id: role === "admin" ? null : st ? +st : null,
    }),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    showToast(b.detail || "Erro ao criar usuário.", "error");
    return;
  }
  document.getElementById("newUsername").value = "";
  document.getElementById("newUserPass").value = "";
  await carregarAdminDados();
  renderOverview();
  showToast("Usuário criado com sucesso!", "success");
}

function abrirModalResetSenha(id, username) {
  openGenericModal({
    title: `Resetar Senha — ${username}`,
    bodyHtml: `
      <div class="space-y-2">
        <label class="block text-xs font-semibold text-slate-700">Nova senha (mínimo 6 caracteres)</label>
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
    if (nw.length < 6) {
      showToast("A senha deve ter no mínimo 6 caracteres.", "warning");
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
      showToast(b.detail || "Erro ao resetar senha.", "error");
    }
  };
}

function confirmarExcluirUsuario(id, username) {
  openConfirmModal({
    title: "Excluir Usuário",
    message: `Deseja remover o acesso do usuário "${username}"?`,
    confirmLabel: "Excluir Usuário",
    danger: true,
    onConfirm: async () => {
      const res = await fetch(`/api/users/${id}`, { method: "DELETE" });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        showToast(b.detail || "Erro ao excluir usuário.", "error");
        return;
      }
      await carregarAdminDados();
      showToast(`Usuário "${username}" removido.`, "success");
    },
  });
}

// Fechar modais com ESC
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeGenericModal();
    if (!document.getElementById("absenceModal").classList.contains("hidden")) {
      fecharModalAusencias();
    }
  }
});

init();
