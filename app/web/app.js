"use strict";

const byId = (id) => document.getElementById(id);
const shortDayNames = {
  1: "Lun",
  2: "Mar",
  3: "Mer",
  4: "Jeu",
  5: "Ven",
  6: "Sam",
  7: "Dim",
};
const stateNames = {
  off: "Arrêté",
  waiting_start: "Attente de démarrage",
  ignition: "Allumage",
  flame_present: "Flamme présente",
  working: "En fonctionnement",
  final_cleaning: "Nettoyage final",
  eco_stop: "Arrêt éco",
  unknown: "Inconnu",
};
const errorNames = {
  no_measurement: "Aucune mesure n’a encore été collectée.",
  writes_disabled: "L’écriture des consignes est désactivée.",
  unauthorized: "Authentification refusée. Rechargez la page pour vous reconnecter.",
  "time must use HH:MM": "Les horaires doivent être au format HH:MM.",
  "end must be later than start": "L’heure de fin doit être postérieure à l’heure de début.",
  "weekdays must be a non-empty list": "Sélectionnez au moins un jour.",
  "temperature is outside configured bounds": "La température est hors des limites autorisées.",
};

let currentConfig = null;
let refreshInProgress = false;

async function api(path, options = {}) {
  const headers = { Accept: "application/json", ...(options.headers || {}) };
  if (options.body) {
    headers["Content-Type"] = "application/json";
  }
  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin",
  });
  if (response.status === 204) {
    return null;
  }
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const code = payload && payload.error ? payload.error : `HTTP ${response.status}`;
    throw new Error(errorNames[code] || code);
  }
  return payload;
}

function setConnectionStatus(kind, text) {
  const status = byId("connection-status");
  status.className = `status status-${kind}`;
  byId("status-text").textContent = text;
}

function formatTemperature(value) {
  return typeof value === "number" && Number.isFinite(value) ? `${value} °C` : "-- °C";
}

function formatDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Non disponible" : date.toLocaleString("fr-FR");
}

function showMessage(text, kind = "error") {
  const message = byId("message");
  message.textContent = text;
  message.className = `message message-${kind}`;
  message.hidden = false;
}

function clearMessage() {
  byId("message").hidden = true;
  byId("message").textContent = "";
}

function renderAlarms(state, alarms) {
  const messages = alarms.map((alarm) => alarm.message).filter(Boolean);
  if (state) {
    if (state.alarm_text) {
      messages.push(state.alarm_text);
    } else if (state.alarm_code) {
      messages.push(`Code alarme ${state.alarm_code}`);
    }
  }
  const uniqueMessages = [...new Set(messages)];
  const panel = byId("alarm-panel");
  const list = byId("alarm-list");
  list.replaceChildren();
  for (const text of uniqueMessages) {
    const item = document.createElement("li");
    item.textContent = text;
    list.appendChild(item);
  }
  panel.hidden = uniqueMessages.length === 0;
  return uniqueMessages;
}

async function refreshDashboard() {
  if (refreshInProgress) {
    return;
  }
  refreshInProgress = true;
  const refreshButton = byId("refresh");
  refreshButton.disabled = true;
  setConnectionStatus("pending", "Connexion…");
  const [stateResult, alarmsResult] = await Promise.allSettled([
    api("/api/v1/state"),
    api("/api/v1/alarms?active=true"),
  ]);
  const state = stateResult.status === "fulfilled" ? stateResult.value : null;
  const alarms = alarmsResult.status === "fulfilled" ? alarmsResult.value.alarms : [];
  const alarmMessages = renderAlarms(state, alarms);
  const healthy = stateResult.status === "fulfilled"
    && alarmsResult.status === "fulfilled"
    && alarmMessages.length === 0;

  if (state) {
    byId("ambient-temperature").textContent = formatTemperature(state.ambient_temperature);
    byId("setpoint").textContent = formatTemperature(state.setpoint);
    byId("stove-state").textContent = stateNames[state.status] || state.status || "Inconnu";
    byId("measured-at").textContent = formatDate(state.captured_at);
    byId("last-update").textContent = `Dernière mesure : ${formatDate(state.captured_at)}`;
  } else {
    byId("ambient-temperature").textContent = "-- °C";
    byId("setpoint").textContent = "-- °C";
    byId("stove-state").textContent = "Inconnu";
    byId("measured-at").textContent = "Non disponible";
    byId("last-update").textContent = "Dernière mesure indisponible";
  }

  const errors = [stateResult, alarmsResult]
    .filter((result) => result.status === "rejected")
    .map((result) => result.reason.message);
  const dashboardError = byId("dashboard-error");
  dashboardError.textContent = errors.join(" ");
  dashboardError.hidden = errors.length === 0;
  setConnectionStatus(healthy ? "ok" : "ko", healthy ? "OK" : "KO");
  refreshButton.disabled = false;
  refreshInProgress = false;
}

function updateSchedulerNotice() {
  const notice = byId("scheduler-notice");
  if (!currentConfig) {
    notice.hidden = true;
    return;
  }
  const active = currentConfig.allow_writes && currentConfig.scheduler_enabled;
  notice.textContent = active
    ? "Les planifications sont actives. Vérifiez toujours que la pièce et l’installation sont sûres."
    : "Les planifications peuvent être enregistrées, mais leur application est désactivée (ALLOW_WRITES et SCHEDULER_ENABLED requis).";
  notice.hidden = false;
}

async function loadConfig() {
  try {
    currentConfig = await api("/api/v1/config");
    const temperature = byId("schedule-form").elements.namedItem("temperature");
    temperature.min = String(currentConfig.setpoint_min);
    temperature.max = String(currentConfig.setpoint_max);
    updateSchedulerNotice();
  } catch (error) {
    showMessage(error.message);
  }
}

function scheduleDays(weekdays) {
  return weekdays.map((day) => shortDayNames[day] || day).join(", ");
}

function renderSchedules(schedules) {
  const list = byId("schedule-list");
  list.replaceChildren();
  byId("schedule-count").textContent = String(schedules.length);
  byId("empty-schedules").hidden = schedules.length > 0;

  for (const schedule of schedules) {
    const article = document.createElement("article");
    article.className = "card schedule-item";

    const content = document.createElement("div");
    const title = document.createElement("h3");
    title.textContent = schedule.name;
    const time = document.createElement("p");
    time.textContent = `${scheduleDays(schedule.weekdays)} · ${schedule.start}–${schedule.end}`;
    const temperature = document.createElement("p");
    temperature.className = "schedule-temperature";
    temperature.textContent = formatTemperature(schedule.temperature);
    const meta = document.createElement("p");
    meta.className = "schedule-meta";
    meta.textContent = `Priorité ${schedule.priority} · ${schedule.enabled ? "Active" : "Inactive"}`;
    content.append(title, time, temperature, meta);

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "button button-danger";
    remove.dataset.deleteId = String(schedule.id);
    remove.dataset.scheduleName = schedule.name;
    remove.textContent = "Supprimer";
    remove.setAttribute("aria-label", `Supprimer la planification ${schedule.name}`);

    article.append(content, remove);
    list.appendChild(article);
  }
}

async function loadSchedules() {
  try {
    const payload = await api("/api/v1/schedules");
    renderSchedules(payload.schedules);
  } catch (error) {
    showMessage(error.message);
  }
}

async function createSchedule(event) {
  event.preventDefault();
  clearMessage();
  const form = event.currentTarget;
  const data = new FormData(form);
  const weekdays = data.getAll("weekdays").map(Number);
  if (weekdays.length === 0) {
    showMessage("Sélectionnez au moins un jour.");
    return;
  }
  const payload = {
    name: String(data.get("name") || ""),
    weekdays,
    start: String(data.get("start") || ""),
    end: String(data.get("end") || ""),
    temperature: Number(data.get("temperature")),
    priority: Number(data.get("priority")),
  };
  const button = byId("create-schedule");
  button.disabled = true;
  try {
    await api("/api/v1/schedules", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    form.reset();
    await loadSchedules();
    showMessage("Planification ajoutée.", "success");
  } catch (error) {
    showMessage(error.message);
  } finally {
    button.disabled = false;
  }
}

async function deleteSchedule(event) {
  const button = event.target.closest("button[data-delete-id]");
  if (!button) {
    return;
  }
  clearMessage();
  if (!window.confirm(`Supprimer la planification « ${button.dataset.scheduleName} » ?`)) {
    return;
  }
  button.disabled = true;
  try {
    await api(`/api/v1/schedules/${encodeURIComponent(button.dataset.deleteId)}`, {
      method: "DELETE",
    });
    await loadSchedules();
    showMessage("Planification supprimée.", "success");
  } catch (error) {
    showMessage(error.message);
    button.disabled = false;
  }
}

function selectTab(name, focus = false) {
  for (const tab of document.querySelectorAll("[data-tab]")) {
    const selected = tab.dataset.tab === name;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    if (selected && focus) {
      tab.focus();
    }
  }
  byId("dashboard").hidden = name !== "dashboard";
  byId("schedules").hidden = name !== "schedules";
  if (name === "schedules") {
    loadSchedules();
  }
}

for (const tab of document.querySelectorAll("[data-tab]")) {
  tab.addEventListener("click", () => selectTab(tab.dataset.tab));
  tab.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") {
      return;
    }
    event.preventDefault();
    selectTab(tab.dataset.tab === "dashboard" ? "schedules" : "dashboard", true);
  });
}

byId("refresh").addEventListener("click", refreshDashboard);
byId("schedule-form").addEventListener("submit", createSchedule);
byId("schedule-list").addEventListener("click", deleteSchedule);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    refreshDashboard();
  }
});

refreshDashboard();
loadConfig();
loadSchedules();
window.setInterval(refreshDashboard, 30000);
