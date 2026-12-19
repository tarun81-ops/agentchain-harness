import { state, loadSelection, refreshAll, refreshRecent } from "./state.js";
import { h, icon, truncate } from "./ui.js";
import { renderHome } from "./pages/home.js";
import { renderKeys } from "./pages/keys.js";
import { renderTask } from "./pages/task.js";
import { renderResults } from "./pages/results.js";

const view = document.getElementById("view");
const recentList = document.getElementById("recent-list");
let cleanup = null;

function parseRoute() {
  const hash = location.hash.replace(/^#/, "") || "/";
  if (hash === "/keys") return { name: "keys" };
  if (hash === "/results") return { name: "results" };
  const m = hash.match(/^\/task\/([0-9a-z-]+)$/);
  if (m) return { name: "task", id: m[1] };
  return { name: "home" };
}

function recentDot(r) {
  if (r.status === "running" || r.status === "queued") return "running";
  if (r.status === "error") return "error";
  if (r.status === "cancelled") return "cancelled";
  const res = r.result || {};
  if (res.success === false) return "error";
  if (res.success === true || res.claimed_success) return "done";
  return "";
}

function renderSidebar(route = parseRoute()) {
  const items = (state.recent || []).slice(0, 14).map(r => {
    const active = route.name === "task" && route.id === r.id;
    const title = r.spec?.label || r.spec?.instruction || "Task";
    return h("button", {
      class: "recent-item" + (active ? " active" : ""), type: "button", title,
      "aria-current": active ? "page" : null,
      onclick: () => { location.hash = "#/task/" + r.id; },
    }, h("span", { class: "recent-dot " + recentDot(r) }), h("span", { class: "recent-title", text: truncate(title, 26) }));
  });
  recentList.replaceChildren(...(items.length ? items : [h("div", { class: "recent-empty", text: "No tasks yet." })]));
  document.querySelectorAll(".side-link").forEach(a => {
    a.classList.toggle("active", a.dataset.nav === route.name);
  });
}

function render() {
  const route = parseRoute();
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  renderSidebar(route);
  window.scrollTo(0, 0);
  const ctx = {
    rerender: () => render(),
    renderSidebar: () => renderSidebar(parseRoute()),
    refreshRecent: async () => { await refreshRecent(); renderSidebar(parseRoute()); },
  };
  if (route.name === "keys") renderKeys(view, ctx);
  else if (route.name === "results") renderResults(view, ctx);
  else if (route.name === "task") {
    cleanup = renderTask(view, ctx, route.id);
    refreshRecent().then(() => renderSidebar(parseRoute())).catch(() => {});
  } else renderHome(view, ctx);
}

document.getElementById("new-task").onclick = () => {
  if (location.hash === "#/" || !location.hash) render();
  else location.hash = "#/";
};

window.addEventListener("hashchange", render);

(async () => {
  loadSelection();
  await refreshAll();
  render();
})();
