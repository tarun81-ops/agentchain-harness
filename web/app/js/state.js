import { api } from "./api.js";

export const state = {
  meta: null,
  keys: null,
  tasks: [],
  recent: [],
  selected: null,
  backendError: null,
};

export function loadSelection() {
  try {
    const raw = JSON.parse(localStorage.getItem("harness.selection") || "null");
    if (raw && raw.provider && raw.model) state.selected = raw;
  } catch { state.selected = null; }
}

export function saveSelection(sel) {
  state.selected = sel;
  localStorage.setItem("harness.selection", JSON.stringify(sel));
}

export function connectedProviders() {
  return (state.keys?.providers || []).filter(p => p.connected);
}

export function connectedModels() {
  const out = [];
  for (const p of connectedProviders()) {
    const models = [...new Set([p.default_model, ...(p.models || [])].filter(Boolean))];
    for (const m of models) out.push({ provider: p.id, providerName: p.name, model: m, builtIn: !!p.built_in });
  }
  return out;
}

export function ensureSelection() {
  const models = connectedModels();
  if (!models.length) { state.selected = null; return null; }
  const cur = state.selected;
  if (cur && models.some(m => m.provider === cur.provider && m.model === cur.model)) return cur;
  // Prefer a saved provider key; fall back to the server's built-in model.
  const saved = models.find(m => !m.builtIn) || models[0];
  saveSelection({ provider: saved.provider, model: saved.model });
  return state.selected;
}

export function selectedProvider() {
  if (!state.selected) return null;
  return (state.keys?.providers || []).find(p => p.id === state.selected.provider) || null;
}

export function defaultTaskTools() {
  const t = state.tasks.find(x => x.id === "hall_booking") || state.tasks[0];
  return t?.tools || [];
}

export async function refreshKeys() {
  state.keys = await api("/api/keys");
  ensureSelection();
  return state.keys;
}

export async function refreshRecent() {
  state.recent = await api("/api/tasks/recent");
  return state.recent;
}

export async function refreshMeta() {
  const [meta, tasks] = await Promise.all([api("/api/meta"), api("/api/tasks")]);
  state.meta = meta;
  state.tasks = tasks;
  return meta;
}

export async function refreshAll() {
  try {
    await Promise.all([refreshMeta(), refreshKeys(), refreshRecent()]);
    state.backendError = null;
  } catch (e) {
    state.backendError = e.message || "Backend not reachable";
  }
}
