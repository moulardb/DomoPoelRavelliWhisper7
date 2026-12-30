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
const periodNames = {
  day: "Journée",
  week: "Semaine",
  month: "Mois",
  year: "Année",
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
  writes_disabled: "Les écritures vers le poêle sont désactivées.",
  unauthorized: "Authentification refusée. Rechargez la page pour vous reconnecter.",
  cross_origin_write_refused: "Écriture refusée : la requête ne vient pas de cette interface.",
  "content type must be application/json": "Le format de la requête est invalide.",
  "period must be day, week, month or year": "Période invalide.",
  "time must use HH:MM": "Les horaires doivent être au format HH:MM.",
  "end must be later than start": "L’heure de fin doit être postérieure à l’heure de début.",
  "weekdays must be a non-empty list": "Sélectionnez au moins un jour.",
  "temperature is outside allowed bounds": "La température est hors des limites autorisées.",
  "season must be an integer": "La saison doit être une année valide.",
  "season must be an integer between 2000 and 2100": "La saison doit être comprise entre 2000 et 2100.",
  thermostat_delta_required: "ON nécessite une valeur THERMOSTAT_DELTA configurée dans Docker.",
  "thermostat command already pending": "Une commande ON/OFF est déjà en attente.",
  "thermostat already enabled": "Le thermostat est déjà activé.",
  "enabled must be a boolean": "L’état ON/OFF demandé est invalide.",
};
const finalCommandStatuses = new Set(["applied", "failed", "rejected", "blocked", "unknown"]);

let currentConfig = null;
let latestState = null;
let activeAlarms = [];
let activeTab = "dashboard";
let refreshInProgress = false;
let historyInProgress = false;
let historyMeasurements = [];
let historyPeriod = "day";
let historyResizeFrame = null;
let pelletInProgress = false;
let pelletSeason = null;
let setpointTarget = null;
let setpointDirty = false;
let setpointSending = false;
let setpointCountdown = null;
let thermostatState = null;
let thermostatTarget = null;
let thermostatSending = false;
let thermostatCountdown = null;
let thermostatCountdownReady = false;
let thermostatPollId = null;
let configInProgress = false;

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

function formatNumber(value, maximumFractionDigits = 2) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("fr-FR", { maximumFractionDigits })
    : "--";
}

function formatOperatingTime(seconds) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds)) {
    return "--";
  }
  if (seconds > 0 && seconds < 3600) {
    return `${formatNumber(seconds / 60, 0)} min`;
  }
  return `${formatNumber(seconds / 3600, 1)} h`;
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

function setSetpointFeedback(text, kind = "pending") {
  const feedback = byId("setpoint-feedback");
  feedback.textContent = text;
  feedback.className = `setpoint-feedback feedback-${kind}`;
}

function renderStatusIcon(state, alarmMessages) {
  const icon = byId("status-icon");
  const use = byId("status-icon-use");
  if (alarmMessages.length > 0) {
    icon.removeAttribute("hidden");
    icon.setAttribute("class", "status-icon status-icon-alarm");
    use.setAttribute("href", "#icon-alarm");
    return;
  }
  const running = state && state.status && state.status !== "off" && state.status !== "unknown";
  if (running) {
    icon.removeAttribute("hidden");
    icon.setAttribute("class", "status-icon status-icon-flame");
    use.setAttribute("href", "#icon-flame");
    return;
  }
  icon.setAttribute("hidden", "");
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

function updateSetpointControls() {
  const hasMeasurement = latestState && Number.isFinite(latestState.setpoint);
  if (!setpointDirty && hasMeasurement) {
    setpointTarget = latestState.setpoint;
  }
  const minimum = currentConfig ? currentConfig.setpoint_min : 5;
  const maximum = currentConfig ? currentConfig.setpoint_max : 28;
  if (currentConfig && Number.isFinite(setpointTarget)) {
    setpointTarget = Math.max(minimum, Math.min(maximum, setpointTarget));
  }
  byId("setpoint-target").textContent = formatTemperature(setpointTarget);

  const writesEnabled = currentConfig && currentConfig.allow_writes;
  const alarmActive = activeAlarms.length > 0;
  const ready = Boolean(writesEnabled && !alarmActive && hasMeasurement && !setpointSending);
  let note = "Utilisez + ou − puis validez la demande.";
  if (!currentConfig) {
    note = "Chargement des sécurités…";
  } else if (!writesEnabled) {
    note = "Commandes live désactivées : ALLOW_WRITES=false.";
  } else if (alarmActive) {
    note = "Commande bloquée tant qu’une alarme est active.";
  } else if (!hasMeasurement) {
    note = "Commande disponible après la première mesure valide.";
  } else if (setpointSending) {
    note = "Suivi de la commande en cours…";
  }
  byId("setpoint-lock-note").textContent = note;
  byId("setpoint-minus").disabled = !ready || !Number.isFinite(setpointTarget) || setpointTarget <= minimum;
  byId("setpoint-plus").disabled = !ready || !Number.isFinite(setpointTarget) || setpointTarget >= maximum;
  byId("setpoint-review").disabled = !ready || !setpointDirty || setpointTarget === latestState.setpoint;
}

function changeSetpoint(delta) {
  if (!latestState || !Number.isFinite(latestState.setpoint) || setpointSending) {
    return;
  }
  if (!setpointDirty) {
    setpointTarget = latestState.setpoint;
    setpointDirty = true;
  }
  const minimum = currentConfig.setpoint_min;
  const maximum = currentConfig.setpoint_max;
  setpointTarget = Math.max(minimum, Math.min(maximum, setpointTarget + delta));
  setSetpointFeedback("");
  updateSetpointControls();
}

function stopSetpointCountdown() {
  if (setpointCountdown !== null) {
    window.clearInterval(setpointCountdown);
    setpointCountdown = null;
  }
}

function startSetpointCountdown() {
  stopSetpointCountdown();
  let remaining = 3;
  const confirm = byId("setpoint-confirm");
  confirm.disabled = true;
  confirm.textContent = `Confirmer (${remaining} s)`;
  setpointCountdown = window.setInterval(() => {
    remaining -= 1;
    if (remaining <= 0) {
      stopSetpointCountdown();
      confirm.disabled = false;
      confirm.textContent = "Confirmer l’envoi";
      return;
    }
    confirm.textContent = `Confirmer (${remaining} s)`;
  }, 1000);
}

function openSetpointDialog() {
  if (byId("setpoint-review").disabled) {
    return;
  }
  byId("setpoint-dialog-text").textContent = `Passer de ${formatTemperature(latestState.setpoint)} à ${formatTemperature(setpointTarget)} ?`;
  byId("setpoint-cancel").disabled = false;
  byId("setpoint-dialog").showModal();
  startSetpointCountdown();
}

function hideSetpointDialog() {
  stopSetpointCountdown();
  const dialog = byId("setpoint-dialog");
  if (dialog.open) {
    dialog.close();
  }
  byId("setpoint-confirm").disabled = true;
  byId("setpoint-cancel").disabled = false;
}

function cancelSetpoint() {
  if (setpointSending) {
    return;
  }
  hideSetpointDialog();
  setpointDirty = false;
  setpointTarget = latestState && Number.isFinite(latestState.setpoint) ? latestState.setpoint : null;
  setSetpointFeedback("");
  updateSetpointControls();
}

async function confirmSetpoint() {
  if (byId("setpoint-confirm").disabled || setpointSending) {
    return;
  }
  const safetyValid = currentConfig
    && currentConfig.allow_writes
    && activeAlarms.length === 0
    && latestState
    && Number.isFinite(latestState.setpoint);
  if (!safetyValid) {
    hideSetpointDialog();
    setpointDirty = false;
    setSetpointFeedback("Demande annulée : les conditions de sécurité ne sont plus remplies.", "error");
    updateSetpointControls();
    return;
  }
  const target = setpointTarget;
  setpointSending = true;
  stopSetpointCountdown();
  byId("setpoint-confirm").disabled = true;
  byId("setpoint-confirm").textContent = "Enregistrement…";
  byId("setpoint-cancel").disabled = true;
  updateSetpointControls();
  try {
    const result = await api("/api/v1/setpoint", {
      method: "POST",
      body: JSON.stringify({ temperature: target }),
    });
    hideSetpointDialog();
    setSetpointFeedback(`Demande #${result.command_id} enregistrée pour ${formatTemperature(target)}. En attente du collecteur : elle n’est pas encore envoyée au poêle.`);
    pollCommand(result.command_id, target);
  } catch (error) {
    hideSetpointDialog();
    setpointSending = false;
    setSetpointFeedback(error.message, "error");
    updateSetpointControls();
  }
}

async function pollCommand(commandId, target, attempt = 0) {
  try {
    const payload = await api("/api/v1/commands?limit=100");
    const command = payload.commands.find((item) => item.id === commandId);
    if (!command) {
      throw new Error("Commande introuvable dans l’historique.");
    }
    if (command.status === "pending") {
      setSetpointFeedback(`Commande #${commandId} en attente du prochain passage du collecteur.`);
    } else if (command.status === "sending") {
      setSetpointFeedback(`Commande #${commandId} : envoi au poêle en cours…`);
    }
    if (finalCommandStatuses.has(command.status)) {
      setpointSending = false;
      setpointDirty = false;
      if (command.status === "applied") {
        setSetpointFeedback(`Consigne ${formatTemperature(target)} appliquée par le poêle.`, "success");
        updateSetpointControls();
        await refreshDashboard();
      } else {
        const messages = {
          failed: "La commande a échoué. Aucune répétition automatique n’a été effectuée.",
          rejected: "La commande a été refusée par les sécurités du collecteur.",
          blocked: "La commande est bloquée car l’écriture est désactivée.",
          unknown: "Résultat incertain : vérifiez le poêle physiquement. Aucune répétition automatique n’a été effectuée.",
        };
        setSetpointFeedback(`Commande #${commandId} : ${messages[command.status]}`, "error");
        setpointTarget = latestState && Number.isFinite(latestState.setpoint) ? latestState.setpoint : target;
        updateSetpointControls();
      }
      return;
    }
  } catch (error) {
    setSetpointFeedback(`Suivi de la commande #${commandId} interrompu : ${error.message}`, "error");
  }
  if (attempt >= 30) {
    setpointSending = false;
    setpointDirty = false;
    setSetpointFeedback(`Statut de la commande #${commandId} toujours indisponible. Vérifiez l’historique des commandes et le poêle.`, "error");
    updateSetpointControls();
    return;
  }
  window.setTimeout(() => pollCommand(commandId, target, attempt + 1), 2000);
}

function setThermostatFeedback(text, kind = "pending") {
  const feedback = byId("thermostat-feedback");
  feedback.textContent = text;
  feedback.className = `thermostat-feedback feedback-${kind}`;
}

function thermostatBusy() {
  const status = thermostatState && thermostatState.latest_command
    ? thermostatState.latest_command.status
    : null;
  return thermostatSending || thermostatPollId !== null || status === "pending" || status === "sending";
}

function thermostatSetpointOutOfBounds(state) {
  if (!state || !Number.isFinite(state.setpoint)) {
    return false;
  }
  const minimum = currentConfig ? currentConfig.setpoint_min : 5;
  const maximum = currentConfig ? currentConfig.setpoint_max : 28;
  return state.setpoint < minimum || state.setpoint > maximum;
}

function updateThermostatControls() {
  const state = thermostatState;
  const busy = thermostatBusy();
  const writesEnabled = Boolean(state && state.allow_writes);
  const deltaMissing = !state || state.delta === null || state.delta === undefined;
  const thresholdMissing = !state || state.threshold === null || state.threshold === undefined;
  const alarmActive = activeAlarms.length > 0;
  const latestCommand = state && state.latest_command;
  const offPending = Boolean(
    latestCommand
    && latestCommand.payload
    && latestCommand.payload.enabled === false
    && ["pending", "sending"].includes(latestCommand.status)
  );
  byId("thermostat-on").disabled = !writesEnabled || deltaMissing || thresholdMissing || thermostatSetpointOutOfBounds(state) || alarmActive || state.enabled || busy;
  byId("thermostat-off").disabled = !writesEnabled || thermostatSending || offPending;
}

function renderThermostat() {
  if (!thermostatState) {
    updateThermostatControls();
    return;
  }
  const state = thermostatState;
  byId("thermostat-state").textContent = `Activation : ${state.enabled ? "ON armé" : "OFF"}`;
  if (state.delta === null || state.delta === undefined) {
    byId("thermostat-threshold").textContent = "ON indisponible : THERMOSTAT_DELTA non configuré. OFF reste possible si les écritures sont autorisées.";
  } else if (thermostatSetpointOutOfBounds(state)) {
    byId("thermostat-threshold").textContent = "ON indisponible : la consigne lue est hors de la plage de sécurité 5–28 °C. OFF reste possible.";
  } else if (state.threshold === null || state.threshold === undefined) {
    byId("thermostat-threshold").textContent = `Delta logique : ${formatNumber(state.delta, 1)} °C · température ou consigne indisponible.`;
  } else {
    const condition = state.below_threshold === null || state.below_threshold === undefined
      ? "condition indéterminée"
      : state.below_threshold
        ? "seuil franchi"
        : "seuil non franchi";
    byId("thermostat-threshold").textContent = `Seuil : ${formatNumber(state.threshold, 1)} °C · température ${formatTemperature(state.ambient_temperature)} · consigne ${formatTemperature(state.setpoint)} · delta ${formatNumber(state.delta, 1)} °C · ${condition}.`;
  }
  updateThermostatControls();
  const command = state.latest_command;
  if (command && ["pending", "sending"].includes(command.status) && thermostatPollId !== command.id) {
    pollThermostatCommand(command.id, command.payload.enabled);
  }
}

async function refreshThermostat() {
  try {
    thermostatState = await api("/api/v1/thermostat");
    renderThermostat();
  } catch (error) {
    thermostatState = null;
    setThermostatFeedback(error.message, "error");
    updateThermostatControls();
  }
}

function updateThermostatConfirm() {
  const safety = thermostatTarget ? byId("thermostat-safety").checked : true;
  byId("thermostat-confirm").disabled = !thermostatCountdownReady || !safety || thermostatSending;
}

function stopThermostatCountdown() {
  if (thermostatCountdown !== null) {
    window.clearInterval(thermostatCountdown);
    thermostatCountdown = null;
  }
}

function startThermostatCountdown() {
  stopThermostatCountdown();
  thermostatCountdownReady = false;
  let remaining = 3;
  const confirm = byId("thermostat-confirm");
  confirm.disabled = true;
  confirm.textContent = `Confirmer (${remaining} s)`;
  thermostatCountdown = window.setInterval(() => {
    remaining -= 1;
    if (remaining <= 0) {
      stopThermostatCountdown();
      thermostatCountdownReady = true;
      confirm.textContent = "Confirmer la commande";
      updateThermostatConfirm();
      return;
    }
    confirm.textContent = `Confirmer (${remaining} s)`;
  }, 1000);
}

function openThermostatDialog(enabled) {
  const button = byId(enabled ? "thermostat-on" : "thermostat-off");
  if (button.disabled) {
    return;
  }
  thermostatTarget = enabled;
  byId("thermostat-dialog-title").textContent = enabled ? "Activer le thermostat (ON)" : "Désactiver le thermostat (OFF)";
  byId("thermostat-dialog-text").textContent = enabled
    ? "ON arme l’automatisme. Un démarrage physique pourra être demandé uniquement si la température est strictement inférieure à la consigne moins le delta."
    : "OFF désactive l’automatisme et demande l’arrêt physique dès le prochain passage du collecteur, même si la température est sous le seuil.";
  byId("thermostat-safety-row").hidden = !enabled;
  byId("thermostat-safety").checked = false;
  byId("thermostat-cancel").disabled = false;
  byId("thermostat-dialog").showModal();
  startThermostatCountdown();
}

function hideThermostatDialog() {
  stopThermostatCountdown();
  thermostatCountdownReady = false;
  const dialog = byId("thermostat-dialog");
  if (dialog.open) {
    dialog.close();
  }
  byId("thermostat-confirm").disabled = true;
  byId("thermostat-cancel").disabled = false;
  byId("thermostat-safety").checked = false;
}

function cancelThermostat() {
  if (thermostatSending) {
    return;
  }
  hideThermostatDialog();
  thermostatTarget = null;
}

async function confirmThermostat() {
  if (byId("thermostat-confirm").disabled || thermostatSending || thermostatTarget === null) {
    return;
  }
  const target = thermostatTarget;
  if (target && !byId("thermostat-safety").checked) {
    return;
  }
  const targetUnsafe = thermostatState && target && (
    thermostatState.delta === null
    || thermostatState.delta === undefined
    || thermostatState.threshold === null
    || thermostatState.threshold === undefined
    || thermostatSetpointOutOfBounds(thermostatState)
    || activeAlarms.length > 0
  );
  if (!thermostatState || !thermostatState.allow_writes || targetUnsafe) {
    hideThermostatDialog();
    setThermostatFeedback("La commande est annulée : les conditions de sécurité ne sont plus remplies.", "error");
    return;
  }
  thermostatSending = true;
  byId("thermostat-confirm").disabled = true;
  byId("thermostat-cancel").disabled = true;
  updateThermostatControls();
  try {
    const result = await api("/api/v1/thermostat", {
      method: "POST",
      body: JSON.stringify({ enabled: target }),
    });
    hideThermostatDialog();
    thermostatPollId = result.command_id;
    setThermostatFeedback(`Demande ${target ? "ON" : "OFF"} #${result.command_id} enregistrée. Elle n’est pas encore appliquée par le collecteur.`);
    await refreshThermostat();
    pollThermostatCommand(result.command_id, target);
  } catch (error) {
    hideThermostatDialog();
    setThermostatFeedback(error.message, "error");
  } finally {
    thermostatSending = false;
    thermostatTarget = null;
    updateThermostatControls();
  }
}

async function pollThermostatCommand(commandId, target, attempt = 0) {
  thermostatPollId = commandId;
  try {
    const state = await api("/api/v1/thermostat");
    if (thermostatPollId !== commandId) {
      return;
    }
    thermostatState = state;
    const command = state.latest_command;
    if (!command || command.id !== commandId) {
      throw new Error("Commande ON/OFF introuvable dans l’historique.");
    }
    if (finalCommandStatuses.has(command.status)) {
      thermostatPollId = null;
      renderThermostat();
      if (command.status === "applied") {
        let detail = {};
        try {
          detail = JSON.parse(command.response || "{}");
        } catch {
          detail = {};
        }
        if (target && detail.started === true) {
          setThermostatFeedback("ON appliqué : automatisme armé et démarrage demandé. La confirmation du module ne prouve pas à elle seule la présence de flamme.", "success");
        } else if (target) {
          setThermostatFeedback("ON appliqué : automatisme armé, sans démarrage immédiat (seuil non franchi ou poêle déjà actif).", "success");
        } else if (detail.stopped === false) {
          setThermostatFeedback("OFF appliqué : automatisme désactivé et poêle déjà arrêté.", "success");
        } else {
          setThermostatFeedback("OFF appliqué : automatisme désactivé et arrêt demandé.", "success");
        }
      } else {
        setThermostatFeedback(`Commande ON/OFF #${commandId} : ${command.status}. Vérifiez le poêle physiquement ; aucune répétition automatique n’a été faite.`, "error");
      }
      await refreshDashboard();
      return;
    }
    renderThermostat();
  } catch (error) {
    if (thermostatPollId !== commandId) {
      return;
    }
    setThermostatFeedback(`Suivi de la commande #${commandId} interrompu : ${error.message}`, "error");
  }
  if (thermostatPollId !== commandId) {
    return;
  }
  if (attempt >= 30) {
    thermostatPollId = null;
    setThermostatFeedback(`Statut de la commande #${commandId} toujours indisponible. Vérifiez le poêle physiquement.`, "error");
    updateThermostatControls();
    return;
  }
  window.setTimeout(() => {
    if (thermostatPollId === commandId) {
      pollThermostatCommand(commandId, target, attempt + 1);
    }
  }, 2000);
}

async function refreshDashboard() {
  if (refreshInProgress) {
    return;
  }
  refreshInProgress = true;
  const refreshButton = byId("refresh");
  refreshButton.disabled = true;
  setConnectionStatus("pending", "Connexion…");
  try {
    const [stateResult, alarmsResult] = await Promise.allSettled([
      api("/api/v1/state"),
      api("/api/v1/alarms?active=true"),
    ]);
    const state = stateResult.status === "fulfilled" ? stateResult.value : null;
    const alarms = alarmsResult.status === "fulfilled" ? alarmsResult.value.alarms : [];
    latestState = state;
    activeAlarms = renderAlarms(state, alarms);
    renderStatusIcon(state, activeAlarms);
    const healthy = stateResult.status === "fulfilled"
      && alarmsResult.status === "fulfilled"
      && activeAlarms.length === 0;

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
    updateSetpointControls();
  } finally {
    refreshButton.disabled = false;
    refreshInProgress = false;
  }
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
  updateSetpointControls();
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

function chartTime(value, range) {
  const date = new Date(value);
  if (range > 86400000) {
    return date.toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }
  return date.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
}

function drawHistoryChart(points) {
  const canvas = byId("history-chart");
  const context = canvas.getContext("2d");
  if (!context) {
    return;
  }
  const width = Math.max(1, canvas.parentElement.clientWidth);
  const height = 320;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);

  const margin = { top: 20, right: 16, bottom: 44, left: width < 480 ? 38 : 48 };
  const plotWidth = Math.max(1, width - margin.left - margin.right);
  const plotHeight = height - margin.top - margin.bottom;
  const values = points.flatMap((point) => [point.ambient_temperature, point.setpoint])
    .filter((value) => typeof value === "number" && Number.isFinite(value));
  if (values.length === 0) {
    return;
  }
  let minimum = Math.min(...values);
  let maximum = Math.max(...values);
  const padding = Math.max(1, (maximum - minimum) * 0.15);
  minimum -= padding;
  maximum += padding;
  const times = points.map((point) => Date.parse(point.captured_at));
  const firstTime = Math.min(...times);
  const lastTime = Math.max(...times);
  const range = Math.max(1, lastTime - firstTime);
  const x = (time) => margin.left + ((time - firstTime) / range) * plotWidth;
  const y = (value) => margin.top + ((maximum - value) / (maximum - minimum)) * plotHeight;

  context.font = "11px system-ui";
  context.lineWidth = 1;
  for (let index = 0; index <= 4; index += 1) {
    const value = maximum - (index / 4) * (maximum - minimum);
    const lineY = margin.top + (index / 4) * plotHeight;
    context.beginPath();
    context.strokeStyle = "#dfe5e8";
    context.moveTo(margin.left, lineY);
    context.lineTo(width - margin.right, lineY);
    context.stroke();
    context.fillStyle = "#5b6870";
    context.textAlign = "right";
    context.textBaseline = "middle";
    context.fillText(`${value.toFixed(1)}°`, margin.left - 7, lineY);
  }

  const tickCount = width < 480 ? 2 : 4;
  context.fillStyle = "#5b6870";
  context.textBaseline = "top";
  for (let index = 0; index < tickCount; index += 1) {
    const ratioX = index / (tickCount - 1);
    const time = firstTime + ratioX * range;
    context.textAlign = index === 0 ? "left" : index === tickCount - 1 ? "right" : "center";
    context.fillText(chartTime(time, range), margin.left + ratioX * plotWidth, height - margin.bottom + 12);
  }

  const drawSeries = (key, color) => {
    context.beginPath();
    context.strokeStyle = color;
    context.lineWidth = 2.2;
    context.lineJoin = "round";
    context.lineCap = "round";
    let started = false;
    let lastPoint = null;
    for (const point of points) {
      const value = point[key];
      if (typeof value !== "number" || !Number.isFinite(value)) {
        started = false;
        lastPoint = null;
        continue;
      }
      const pointX = x(Date.parse(point.captured_at));
      const pointY = y(value);
      if (!started) {
        context.moveTo(pointX, pointY);
        started = true;
      } else {
        context.lineTo(pointX, pointY);
      }
      lastPoint = { x: pointX, y: pointY };
    }
    context.stroke();
    if (points.length === 1 && lastPoint) {
      context.beginPath();
      context.fillStyle = color;
      context.arc(lastPoint.x, lastPoint.y, 4, 0, Math.PI * 2);
      context.fill();
    }
  };
  drawSeries("ambient_temperature", "#2478a5");
  drawSeries("setpoint", "#b94f1d");
}

function renderHistory() {
  if (activeTab !== "history") {
    return;
  }
  const points = historyMeasurements.filter((point) => {
    const time = Date.parse(point.captured_at);
    return Number.isFinite(time) && (
      Number.isFinite(point.ambient_temperature) || Number.isFinite(point.setpoint)
    );
  });
  const canvas = byId("history-chart");
  const empty = byId("history-empty");
  const periodName = periodNames[historyPeriod] || historyPeriod;
  if (points.length === 0) {
    canvas.hidden = true;
    empty.hidden = false;
    byId("history-summary").textContent = `${periodName} · aucune mesure sur cette période.`;
    return;
  }
  canvas.hidden = false;
  empty.hidden = true;
  const summary = `${periodName} · ${points.length} mesures · du ${formatDate(points[0].captured_at)} au ${formatDate(points[points.length - 1].captured_at)}`;
  byId("history-summary").textContent = summary;
  canvas.setAttribute("aria-label", `Graphique des températures. ${summary}`);
  drawHistoryChart(points);
}

async function loadHistory() {
  if (historyInProgress) {
    return;
  }
  historyInProgress = true;
  const button = byId("refresh-history");
  const selector = byId("history-period");
  const error = byId("history-error");
  const period = selector.value;
  const periodName = periodNames[period] || period;
  const periodChanged = period !== historyPeriod;
  historyPeriod = period;
  button.disabled = true;
  selector.disabled = true;
  error.hidden = true;
  if (periodChanged) {
    historyMeasurements = [];
    byId("history-chart").hidden = true;
    byId("history-empty").hidden = true;
  }
  byId("history-summary").textContent = `${periodName} · chargement…`;
  try {
    const payload = await api(`/api/v1/measurements?period=${encodeURIComponent(period)}`);
    historyMeasurements = payload.measurements.slice().reverse();
    historyPeriod = payload.period;
    renderHistory();
  } catch (requestError) {
    error.textContent = requestError.message;
    error.hidden = false;
    byId("history-summary").textContent = `${periodName} · chargement impossible.`;
  } finally {
    button.disabled = false;
    selector.disabled = false;
    historyInProgress = false;
  }
}

function renderPelletSeasonOptions(availableSeasons, selectedSeason) {
  const selector = byId("pellet-season");
  const values = availableSeasons.map(String);
  const currentValues = [...selector.options].map((option) => option.value);
  if (currentValues.join(",") !== values.join(",")) {
    selector.replaceChildren();
    for (const year of values) {
      const option = document.createElement("option");
      option.value = year;
      option.textContent = `Saison ${year}-${Number(year) + 1}`;
      selector.appendChild(option);
    }
  }
  selector.value = String(selectedSeason);
}

function renderPelletUsage(payload) {
  pelletSeason = payload.season;
  renderPelletSeasonOptions(payload.available_seasons, payload.season);
  byId("pellet-season-summary").textContent = `Saison ${payload.season_label} · 1er septembre → 31 août`;
  const rates = Object.values(payload.power_rates_kg_h).map(Number);
  byId("pellet-assumptions").textContent = `Sacs de ${formatNumber(payload.sack_kg, 1)} kg · consommation interpolée de ${formatNumber(Math.min(...rates), 2)} à ${formatNumber(Math.max(...rates), 2)} kg/h sur les niveaux 1 à 5 · saison du 1er septembre au 31 août.`;

  const body = byId("pellet-usage-body");
  body.replaceChildren();
  for (const month of payload.months) {
    const row = document.createElement("tr");
    const label = document.createElement("th");
    label.setAttribute("scope", "row");
    label.textContent = month.label;
    row.appendChild(label);
    for (const value of [
      formatOperatingTime(month.operating_seconds),
      formatNumber(month.estimated_kg, 3),
      formatNumber(month.theoretical_sacks, 3),
    ]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    }
    body.appendChild(row);
  }

  byId("pellet-total-label").textContent = `Total ${payload.season_label}`;
  byId("pellet-total-time").textContent = formatOperatingTime(payload.total.operating_seconds);
  byId("pellet-total-kg").textContent = formatNumber(payload.total.estimated_kg, 3);
  byId("pellet-total-sacks").textContent = formatNumber(payload.total.theoretical_sacks, 3);
  byId("pellet-empty").hidden = payload.total.operating_seconds > 0;

  const warning = byId("pellet-data-warning");
  if (payload.total.unestimated_seconds > 0) {
    warning.textContent = `Temps non estimé : ${formatOperatingTime(payload.total.unestimated_seconds)} (puissance absente ou invalide, ou interruption au-delà de ${formatNumber(payload.max_gap_seconds / 60, 1)} min). Ce temps n’est pas inclus dans les totaux.`;
    warning.hidden = false;
  } else {
    warning.textContent = "";
    warning.hidden = true;
  }
}

async function loadPelletUsage() {
  if (pelletInProgress) {
    return;
  }
  pelletInProgress = true;
  const button = byId("refresh-pellets");
  const selector = byId("pellet-season");
  const error = byId("pellet-error");
  const requested = selector.value || (pelletSeason === null ? "" : String(pelletSeason));
  const seasonChanged = requested !== "" && Number(requested) !== pelletSeason;
  button.disabled = true;
  selector.disabled = true;
  error.hidden = true;
  byId("pellet-season-summary").textContent = "Chargement de la saison…";
  if (seasonChanged) {
    byId("pellet-usage-body").replaceChildren();
    byId("pellet-empty").hidden = true;
    byId("pellet-data-warning").hidden = true;
    for (const id of ["pellet-total-time", "pellet-total-kg", "pellet-total-sacks"]) {
      byId(id).textContent = "--";
    }
  }
  try {
    const query = requested === "" ? "" : `?season=${encodeURIComponent(requested)}`;
    const payload = await api(`/api/v1/pellet-usage${query}`);
    renderPelletUsage(payload);
  } catch (requestError) {
    error.textContent = requestError.message;
    error.hidden = false;
    byId("pellet-season-summary").textContent = "Chargement impossible.";
  } finally {
    button.disabled = false;
    selector.disabled = false;
    pelletInProgress = false;
  }
}

function renderStoveConfig(payload) {
  const container = byId("config-sections");
  container.replaceChildren();
  for (const section of payload.sections) {
    const article = document.createElement("article");
    article.className = "card config-section";
    const title = document.createElement("h3");
    title.textContent = section.title;
    article.appendChild(title);
    const updated = document.createElement("p");
    updated.className = "muted config-updated";
    updated.textContent = section.updated_at
      ? `Dernière lecture : ${formatDate(section.updated_at)}`
      : "Aucune lecture enregistrée.";
    article.appendChild(updated);
    if (section.rows.length === 0) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "Aucune donnée collectée dans cette catégorie.";
      article.appendChild(empty);
    } else {
      const list = document.createElement("dl");
      list.className = "config-list";
      for (const row of section.rows) {
        const item = document.createElement("div");
        item.className = "config-item";
        const label = document.createElement("dt");
        label.textContent = row.label;
        const register = document.createElement("span");
        register.className = "config-register";
        register.textContent = row.register === "env" ? "Variable Docker" : `Registre ${row.register}`;
        label.appendChild(register);
        const value = document.createElement("dd");
        value.textContent = row.value;
        if (row.note) {
          const note = document.createElement("span");
          note.className = "config-note";
          note.textContent = row.note;
          value.appendChild(note);
        }
        item.append(label, value);
        list.appendChild(item);
      }
      article.appendChild(list);
    }
    container.appendChild(article);
  }

  const unavailable = byId("config-unavailable");
  unavailable.replaceChildren();
  for (const item of payload.unavailable) {
    const article = document.createElement("article");
    article.className = "config-unavailable-item";
    const label = document.createElement("strong");
    label.textContent = item.label;
    const reason = document.createElement("p");
    reason.textContent = item.reason;
    article.append(label, reason);
    unavailable.appendChild(article);
  }
  const collected = payload.sections.some((section) => section.updated_at);
  byId("config-summary").textContent = collected
    ? `${payload.sections.length} sections · consultation seule`
    : "Aucune configuration du poêle collectée pour le moment.";
}

async function loadStoveConfig() {
  if (configInProgress) {
    return;
  }
  configInProgress = true;
  const button = byId("refresh-config");
  const error = byId("config-error");
  button.disabled = true;
  error.hidden = true;
  byId("config-summary").textContent = "Chargement de la configuration…";
  try {
    const payload = await api("/api/v1/stove-config");
    renderStoveConfig(payload);
  } catch (requestError) {
    error.textContent = requestError.message;
    error.hidden = false;
    byId("config-summary").textContent = "Chargement impossible.";
  } finally {
    button.disabled = false;
    configInProgress = false;
  }
}

function selectTab(name, focus = false) {
  activeTab = name;
  for (const tab of document.querySelectorAll("[data-tab]")) {
    const selected = tab.dataset.tab === name;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    if (selected && focus) {
      tab.focus();
    }
  }
  for (const panel of ["dashboard", "history", "pellets", "config", "schedules"]) {
    byId(panel).hidden = panel !== name;
  }
  if (name === "schedules") {
    loadSchedules();
  } else if (name === "history") {
    renderHistory();
    loadHistory();
  } else if (name === "pellets") {
    loadPelletUsage();
  } else if (name === "config") {
    loadStoveConfig();
  }
}

const tabs = [...document.querySelectorAll("[data-tab]")];
for (const [index, tab] of tabs.entries()) {
  tab.addEventListener("click", () => selectTab(tab.dataset.tab));
  tab.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") {
      return;
    }
    event.preventDefault();
    const direction = event.key === "ArrowRight" ? 1 : -1;
    const next = tabs[(index + direction + tabs.length) % tabs.length];
    selectTab(next.dataset.tab, true);
  });
}

byId("refresh").addEventListener("click", refreshDashboard);
byId("refresh-history").addEventListener("click", loadHistory);
byId("history-period").addEventListener("change", loadHistory);
byId("refresh-pellets").addEventListener("click", loadPelletUsage);
byId("pellet-season").addEventListener("change", loadPelletUsage);
byId("refresh-config").addEventListener("click", loadStoveConfig);
byId("thermostat-on").addEventListener("click", () => openThermostatDialog(true));
byId("thermostat-off").addEventListener("click", () => openThermostatDialog(false));
byId("thermostat-cancel").addEventListener("click", cancelThermostat);
byId("thermostat-confirm").addEventListener("click", confirmThermostat);
byId("thermostat-safety").addEventListener("change", updateThermostatConfirm);
byId("thermostat-dialog").addEventListener("cancel", (event) => {
  event.preventDefault();
  cancelThermostat();
});
byId("schedule-form").addEventListener("submit", createSchedule);
byId("schedule-list").addEventListener("click", deleteSchedule);
byId("setpoint-minus").addEventListener("click", () => changeSetpoint(-1));
byId("setpoint-plus").addEventListener("click", () => changeSetpoint(1));
byId("setpoint-review").addEventListener("click", openSetpointDialog);
byId("setpoint-cancel").addEventListener("click", cancelSetpoint);
byId("setpoint-confirm").addEventListener("click", confirmSetpoint);
byId("setpoint-dialog").addEventListener("cancel", (event) => {
  event.preventDefault();
  cancelSetpoint();
});
byId("logout").addEventListener("click", async () => {
  const button = byId("logout");
  button.disabled = true;
  try {
    await api("/logout", { method: "POST" });
    window.location.replace("/logged-out");
  } catch (error) {
    button.disabled = false;
    showMessage(error.message);
  }
});
window.addEventListener("resize", () => {
  if (activeTab !== "history") {
    return;
  }
  if (historyResizeFrame !== null) {
    window.cancelAnimationFrame(historyResizeFrame);
  }
  historyResizeFrame = window.requestAnimationFrame(() => {
    historyResizeFrame = null;
    renderHistory();
  });
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    refreshDashboard();
    loadConfig();
    refreshThermostat();
    if (activeTab === "history") {
      loadHistory();
    }
    if (activeTab === "pellets") {
      loadPelletUsage();
    }
    if (activeTab === "config") {
      loadStoveConfig();
    }
  }
});

refreshDashboard();
loadConfig();
refreshThermostat();
window.setInterval(() => {
  refreshDashboard();
  loadConfig();
  refreshThermostat();
  if (activeTab === "history") {
    loadHistory();
  }
  if (activeTab === "pellets") {
    loadPelletUsage();
  }
  if (activeTab === "config") {
    loadStoveConfig();
  }
}, 30000);
