const TOKEN_KEY = "escala_crew_token";
let crewToken = "";
let crewData = null;
let crewNotices = [];
let crewRequests = [];
let crewTab = "schedule";

const esc = (s) =>
  String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");

function formatBR(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}/${y}`;
}

function formatDateTimeBR(iso) {
  if (!iso) return "";
  const dt = new Date(iso);
  return dt.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", timeZone: "America/Sao_Paulo" });
}

function showToast(msg, type = "info") {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  const cls = { success: "bg-emerald-700", error: "bg-red-700", warning: "bg-amber-600", info: "bg-slate-900" }[type] || "bg-slate-900";
  el.className = `${cls} text-white text-sm font-medium px-4 py-3 rounded-xl shadow-lg pointer-events-auto`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

function readToken() {
  const hash = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const fromHash = hash.get("t");
  if (fromHash) {
    localStorage.setItem(TOKEN_KEY, fromHash);
    // Remove o token da barra de endereço para não vazar em print/compartilhamento de tela.
    history.replaceState(null, "", window.location.pathname);
    return fromHash;
  }
  return localStorage.getItem(TOKEN_KEY) || "";
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Crew-Token": crewToken, ...(opts.headers || {}) },
  });
  const body = await res.json().catch(() => ({}));
  if (res.status === 401) {
    localStorage.removeItem(TOKEN_KEY);
    lockApp(body.detail || "Seu link expirou. Peça um novo ao gerente.");
    throw new Error("unauthorized");
  }
  if (!res.ok) {
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
    throw new Error(detail || "Não foi possível concluir. Tente novamente.");
  }
  return body;
}

function lockApp(msg) {
  document.getElementById("crewApp").classList.add("hidden");
  document.getElementById("crewLocked").classList.remove("hidden");
  if (msg) document.getElementById("crewLockedMsg").textContent = msg;
}

function switchTab(tab) {
  crewTab = tab;
  document.querySelectorAll(".crew-tab").forEach((b) => {
    const on = b.dataset.tab === tab;
    b.className = `crew-tab py-2 rounded-lg cursor-pointer ${on ? "bg-teal-700 text-white" : "text-slate-600"}`;
  });
  ["schedule", "notices", "requests"].forEach((t) => document.getElementById(`tab-${t}`).classList.toggle("hidden", t !== tab));
  if (tab === "notices") loadNotices();
  if (tab === "requests") loadRequests();
}

function closedUnitLabel() {
  const ut = crewData?.station?.unit_type || "posto_pista";
  if (ut === "conveniencia") return "Loja fechada";
  if (ut === "comercio") return "Fechado";
  return "Posto fechado";
}

function normalizeCrewRoleKey(raw) {
  return String(raw || "").trim().replace(/\s+/g, " ").toLowerCase();
}

function isCrewEligibleForShift(shiftObj) {
  const req = normalizeCrewRoleKey(shiftObj?.role_tag);
  if (!req) return true;
  const emp = crewData?.employee || {};
  if (normalizeCrewRoleKey(emp.primary_role) === req) return true;
  const allowed = Array.isArray(emp.allowed_roles) ? emp.allowed_roles : [];
  return allowed.some((r) => normalizeCrewRoleKey(r) === req);
}

function dayBadge(day) {
  if (!day.is_work) {
    if (day.value === "FECHADO" || (day.is_closed && day.value === "FOLGA")) {
      return `<span class="px-2 py-1 rounded-lg text-xs font-extrabold bg-rose-100 text-rose-900 border border-rose-300">${esc(closedUnitLabel())}</span>`;
    }
    const absence = ["FÉRIAS", "ATESTADO", "FOLGA SOLIC."].includes(day.value);
    return `<span class="px-2 py-1 rounded-lg text-xs font-bold ${absence ? "bg-amber-100 text-amber-900" : "bg-emerald-100 text-emerald-900"}">${esc(day.value === "FOLGA" ? "Folga" : day.value)}</span>`;
  }
  return `<span class="px-2 py-1 rounded-lg text-xs font-bold bg-teal-100 text-teal-950">${esc(day.value)}${day.start_hhmm ? ` • ${esc(day.start_hhmm)}–${esc(day.end_hhmm)}` : ""}</span>`;
}

function renderHeader() {
  const d = crewData;
  document.getElementById("crewStation").textContent = d.station.name;
  document.getElementById("crewName").textContent = d.employee.name;
  const regimeLbl = (d.employee.work_regime || "5x2") === "12x36" ? "Regime 12x36" : "Regime 5x2";
  document.getElementById("crewMeta").textContent = [regimeLbl, d.employee.fixed_shift ? `Turno: ${d.employee.fixed_shift}` : "Turno variável", d.employee.cpf_masked ? `CPF ${d.employee.cpf_masked}` : ""].filter(Boolean).join(" • ");
  const allDays = d.schedules.flatMap((s) => s.days);
  const nowHHMM = new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "America/Sao_Paulo" });
  const next = allDays.find((x) => x.is_work && (x.date > d.today || (x.date === d.today && x.start_hhmm > nowHHMM)));
  const todayDay = allDays.find((x) => x.date === d.today);
  document.getElementById("crewNext").innerHTML = `
    <div class="grid grid-cols-2 gap-2">
      <div class="bg-white/10 rounded-xl p-2.5">
        <div class="text-[10px] uppercase text-teal-200 font-semibold">Hoje</div>
        <div class="text-sm font-bold">${todayDay ? esc(todayDay.is_work ? `${todayDay.value} ${todayDay.start_hhmm}–${todayDay.end_hhmm}` : todayDay.value === "FECHADO" || (todayDay.is_closed && todayDay.value === "FOLGA") ? closedUnitLabel() : todayDay.value === "FOLGA" ? "Folga" : todayDay.value) : "—"}</div>
      </div>
      <div class="bg-white/10 rounded-xl p-2.5">
        <div class="text-[10px] uppercase text-teal-200 font-semibold">Próximo turno</div>
        <div class="text-sm font-bold">${next ? `${esc(next.weekday)} ${esc(next.date_br.slice(0, 5))} • ${esc(next.start_hhmm)}` : "—"}</div>
      </div>
    </div>`;
  const badge = document.getElementById("crewNoticeBadge");
  badge.textContent = d.pending_acknowledgements;
  badge.classList.toggle("hidden", !d.pending_acknowledgements);
}

function renderSchedule() {
  const d = crewData;
  const el = document.getElementById("tab-schedule");
  if (!d.schedules.length) {
    el.innerHTML = `<div class="bg-white rounded-2xl border border-slate-200 p-5 text-sm text-slate-600 text-center">Ainda não há escala publicada para você. Quando o gerente publicar, ela aparece aqui e você recebe um aviso.</div>`;
    return;
  }
  const pendingBanner = d.pending_acknowledgements
    ? `<button type="button" data-crew-click="switch-tab" data-tab="notices" class="w-full text-left bg-amber-50 border border-amber-300 rounded-2xl p-3 text-sm text-amber-950 cursor-pointer"><strong>${d.pending_acknowledgements} aviso(s)</strong> aguardando sua confirmação de ciência &rarr;</button>`
    : "";
  el.innerHTML =
    pendingBanner +
    d.schedules
      .map(
        (s) => `
      <div class="bg-white rounded-2xl border border-slate-200 overflow-hidden">
        <div class="px-3.5 py-2.5 border-b border-slate-100 flex items-center justify-between gap-2">
          <div>
            <div class="text-sm font-bold">${esc(formatBR(s.start_date))} a ${esc(formatBR(s.end_date))}</div>
            <div class="text-[11px] text-slate-500">Versão ${s.version}${s.effective_from && s.version > 1 ? ` • alterada a partir de ${esc(formatBR(s.effective_from))}` : ""}</div>
          </div>
          <span class="text-[10px] font-bold px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-900">Oficial</span>
        </div>
        <div class="divide-y divide-slate-100">
          ${s.days
            .filter((day) => day.date >= addDays(d.today, -2))
            .map(
              (day) => `
            <div class="px-3.5 py-2 flex items-center justify-between ${day.date === d.today ? "bg-teal-50" : day.date < d.today ? "opacity-50" : ""}">
              <div class="text-sm">
                <span class="font-semibold ${day.is_sunday ? "text-amber-700" : ""}">${esc(day.weekday)}</span>
                <span class="text-slate-500">${esc(day.date_br.slice(0, 5))}</span>
                ${day.is_closed ? `<span class="ml-1 text-[10px] px-1.5 py-0.5 rounded bg-rose-600 text-white font-extrabold">FECHADO</span>` : ""}
                ${day.is_holiday ? `<span class="ml-1 text-[10px] px-1.5 py-0.5 rounded bg-violet-100 text-violet-900 font-semibold">${esc(day.holiday_name || "Feriado")}</span>` : ""}
                ${day.date === d.today ? `<span class="ml-1 text-[10px] font-bold text-teal-700">HOJE</span>` : ""}
              </div>
              ${dayBadge(day)}
            </div>`
            )
            .join("")}
        </div>
      </div>`
      )
      .join("");
}

function addDays(iso, delta) {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d + delta);
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
}

async function loadNotices() {
  try {
    crewNotices = await api("/api/crew/notifications");
  } catch (e) {
    if (e.message !== "unauthorized") showToast(e.message, "error");
    return;
  }
  const el = document.getElementById("tab-notices");
  if (!crewNotices.length) {
    el.innerHTML = `<div class="bg-white rounded-2xl border border-slate-200 p-5 text-sm text-slate-600 text-center">Nenhum aviso por enquanto.</div>`;
    return;
  }
  el.innerHTML = crewNotices
    .map(
      (n) => `
    <div class="bg-white rounded-2xl border ${!n.acknowledged_at ? (n.urgent ? "border-red-300" : "border-amber-300") : "border-slate-200"} p-3.5 space-y-2">
      <div class="flex items-start justify-between gap-2">
        <div class="text-sm font-bold">${esc(n.title)}</div>
        ${n.urgent && !n.acknowledged_at ? `<span class="shrink-0 text-[10px] font-bold px-2 py-0.5 rounded-full bg-red-600 text-white">URGENTE</span>` : ""}
      </div>
      <div class="text-sm text-slate-700 whitespace-pre-line">${esc(n.message)}</div>
      <div class="flex items-center justify-between gap-2">
        <span class="text-[11px] text-slate-400">${esc(formatDateTimeBR(n.created_at))}</span>
        ${
          n.acknowledged_at
            ? `<span class="text-[11px] font-semibold text-emerald-700">Ciente em ${esc(formatDateTimeBR(n.acknowledged_at))}</span>`
            : `<button type="button" data-crew-click="ack-notice" data-id="${Number(n.id)}" class="min-h-[44px] px-4 py-2 rounded-xl text-sm font-bold bg-teal-700 text-white cursor-pointer">Estou ciente</button>`
        }
      </div>
    </div>`
    )
    .join("");
}

async function ackNotice(id) {
  try {
    await api(`/api/crew/notifications/${id}/ack`, { method: "POST" });
  } catch (e) {
    if (e.message !== "unauthorized") showToast(e.message, "error");
    return;
  }
  showToast("Ciência registrada. Obrigado!", "success");
  crewData.pending_acknowledgements = Math.max(0, crewData.pending_acknowledgements - 1);
  renderHeader();
  renderSchedule();
  loadNotices();
}

async function loadRequests() {
  try {
    crewRequests = await api("/api/crew/requests");
  } catch (e) {
    if (e.message !== "unauthorized") showToast(e.message, "error");
    return;
  }
  renderRequests();
}

function renderRequests() {
  const d = crewData;
  const types = d.request_types || {};
  const myRegime = d.employee.work_regime || "5x2";
  const compatibleShifts = (d.shifts || []).filter((s) => (s.regime || "5x2") === myRegime && isCrewEligibleForShift(s));
  const shiftOpts = compatibleShifts.length
    ? compatibleShifts.map((s) => `<option value="${esc(s.name)}">${esc(s.name)} (${esc(s.start_hhmm)}–${esc(s.end_hhmm)} • ${esc(s.regime || "5x2")})</option>`).join("")
    : `<option value="">Nenhum outro turno compatível no regime ${esc(myRegime)}</option>`;
  const statusLbl = {
    pending: ["Aguardando gerente", "bg-amber-100 text-amber-900"],
    approved: ["Aprovada", "bg-emerald-100 text-emerald-900"],
    rejected: ["Recusada", "bg-red-100 text-red-800"],
    cancelled: ["Cancelada", "bg-slate-100 text-slate-600"],
  };
  document.getElementById("tab-requests").innerHTML = `
    <div class="bg-white rounded-2xl border border-slate-200 p-4 space-y-3">
      <div>
        <div class="text-sm font-bold">Nova solicitação</div>
        <p class="text-xs text-slate-500">Toda folga, troca ou férias é pedida por aqui e fica registrada. O gerente responde no sistema e você recebe o aviso.</p>
      </div>
      <label class="block text-xs font-semibold text-slate-700">Tipo
        <select id="reqType" data-crew-change="req-type" class="mt-1 w-full border border-slate-300 rounded-xl px-3 py-2.5 text-base bg-white">
          ${Object.entries(types).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join("")}
        </select>
      </label>
      <div class="grid grid-cols-2 gap-2">
        <label class="block text-xs font-semibold text-slate-700">De
          <input id="reqStart" type="date" min="${esc(d.today)}" data-crew-change="req-start" class="mt-1 w-full border border-slate-300 rounded-xl px-3 py-2 text-base" />
        </label>
        <label class="block text-xs font-semibold text-slate-700">Até
          <input id="reqEnd" type="date" min="${esc(d.today)}" class="mt-1 w-full border border-slate-300 rounded-xl px-3 py-2 text-base" />
        </label>
      </div>
      <label id="reqShiftWrap" class="hidden block text-xs font-semibold text-slate-700">Turno desejado
        <select id="reqShift" class="mt-1 w-full border border-slate-300 rounded-xl px-3 py-2.5 text-base bg-white">${shiftOpts}</select>
      </label>
      <label class="block text-xs font-semibold text-slate-700">Observação
        <textarea id="reqNote" rows="2" maxlength="500" class="mt-1 w-full border border-slate-300 rounded-xl px-3 py-2 text-base" placeholder="Ex.: consulta médica, combinei troca com o João..."></textarea>
      </label>
      <p id="reqHint" class="text-xs text-slate-500"></p>
      <button type="button" id="btnSendRequest" data-crew-click="send-request" class="w-full min-h-[48px] py-3 rounded-xl text-base font-bold bg-teal-700 text-white cursor-pointer">Enviar solicitação</button>
    </div>
    <div class="space-y-2">
      <div class="text-xs font-semibold text-slate-500 uppercase px-1">Minhas solicitações</div>
      ${
        crewRequests.length
          ? crewRequests
              .map((r) => {
                const [lbl, cls] = statusLbl[r.status] || [r.status, "bg-slate-100"];
                const period = r.start_date === r.end_date ? formatBR(r.start_date) : `${formatBR(r.start_date)} a ${formatBR(r.end_date)}`;
                return `
              <div class="bg-white rounded-2xl border border-slate-200 p-3 space-y-1">
                <div class="flex items-center justify-between gap-2">
                  <div class="text-sm font-bold">${esc(r.type_label)}</div>
                  <span class="text-[10px] font-bold px-2 py-0.5 rounded-full ${cls}">${lbl}</span>
                </div>
                <div class="text-sm text-slate-700">${esc(period)}${r.desired_shift ? ` • ${esc(r.desired_shift)}` : ""}</div>
                ${r.response_note ? `<div class="text-xs text-slate-600">Gerente: ${esc(r.response_note)}</div>` : ""}
                ${r.status === "pending" ? `<button type="button" data-crew-click="cancel-request" data-id="${Number(r.id)}" class="min-h-[44px] px-3 -ml-3 text-sm font-semibold text-red-700 underline cursor-pointer">Cancelar pedido</button>` : ""}
              </div>`;
              })
              .join("")
          : `<div class="bg-white rounded-2xl border border-slate-200 p-4 text-sm text-slate-500 text-center">Nenhuma solicitação enviada.</div>`
      }
    </div>`;
  onReqTypeChange();
}

function onReqTypeChange() {
  const type = document.getElementById("reqType")?.value;
  if (!type) return;
  document.getElementById("reqShiftWrap").classList.toggle("hidden", type !== "troca_turno");
  const start = document.getElementById("reqStart");
  const end = document.getElementById("reqEnd");
  const minIso = type === "atestado" ? addDays(crewData.today, -30) : crewData.today;
  start.min = minIso;
  end.min = minIso;
  const hints = {
    folga: "Folga avulsa: o gerente avalia a cobertura antes de aprovar.",
    ferias: "Férias: mínimo de 5 dias corridos por parcela (CLT Art. 134).",
    troca_turno: "Troca de turno: escolha o turno desejado. Se já combinou com um colega, diga na observação.",
    atestado: "Atestado: informe as datas e entregue o documento original ao gerente.",
    outro: "Outro assunto relacionado à sua escala.",
  };
  document.getElementById("reqHint").textContent = hints[type] || "";
}

function onReqStartChange() {
  const start = document.getElementById("reqStart");
  const end = document.getElementById("reqEnd");
  if (start.value && (!end.value || end.value < start.value)) end.value = start.value;
}

async function sendRequest() {
  const btn = document.getElementById("btnSendRequest");
  const payload = {
    type: document.getElementById("reqType").value,
    start: document.getElementById("reqStart").value,
    end: document.getElementById("reqEnd").value || document.getElementById("reqStart").value,
    desired_shift: document.getElementById("reqShift")?.value || "",
    note: document.getElementById("reqNote").value.trim(),
  };
  if (payload.type !== "troca_turno") payload.desired_shift = "";
  if (!payload.start) {
    showToast("Escolha a data em “De”.", "error");
    document.getElementById("reqStart").focus();
    return;
  }
  btn.disabled = true;
  try {
    await api("/api/crew/requests", { method: "POST", body: JSON.stringify(payload) });
    showToast("Solicitação enviada ao gerente.", "success");
    await loadRequests();
  } catch (e) {
    if (e.message !== "unauthorized") showToast(e.message, "error");
  } finally {
    btn.disabled = false;
  }
}

async function cancelRequest(id) {
  try {
    await api(`/api/crew/requests/${id}/cancel`, { method: "POST" });
    showToast("Pedido cancelado.", "info");
    await loadRequests();
  } catch (e) {
    if (e.message !== "unauthorized") showToast(e.message, "error");
  }
}

async function initCrew() {
  crewToken = readToken();
  if (!crewToken) {
    lockApp();
    return;
  }
  try {
    crewData = await api("/api/crew/me");
  } catch (e) {
    if (e.message !== "unauthorized") lockApp(e.message);
    return;
  }
  document.getElementById("crewLocked").classList.add("hidden");
  document.getElementById("crewApp").classList.remove("hidden");
  document.querySelectorAll(".crew-tab").forEach((b) => (b.onclick = () => switchTab(b.dataset.tab)));
  renderHeader();
  renderSchedule();
  switchTab(crewData.pending_acknowledgements ? "notices" : "schedule");
}

const CREW_CLICK_ACTIONS = {
  "switch-tab": (el) => switchTab(el.dataset.tab),
  "ack-notice": (el) => ackNotice(Number(el.dataset.id)),
  "send-request": () => sendRequest(),
  "cancel-request": (el) => cancelRequest(Number(el.dataset.id)),
};
const CREW_CHANGE_ACTIONS = {
  "req-type": () => onReqTypeChange(),
  "req-start": () => onReqStartChange(),
};

document.addEventListener("click", (ev) => {
  const el = ev.target.closest("[data-crew-click]");
  const fn = el && CREW_CLICK_ACTIONS[el.dataset.crewClick];
  if (fn) fn(el, ev);
});
document.addEventListener("change", (ev) => {
  const el = ev.target.closest("[data-crew-change]");
  const fn = el && CREW_CHANGE_ACTIONS[el.dataset.crewChange];
  if (fn) fn(el, ev);
});

initCrew();
