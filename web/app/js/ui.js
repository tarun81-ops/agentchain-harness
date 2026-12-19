export function h(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k === "for") n.htmlFor = v;
    else if (k === "dataset") Object.assign(n.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") n.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k in n && k !== "list" && k !== "form") {
      try { n[k] = v; } catch { n.setAttribute(k, v === true ? "" : v); }
    } else n.setAttribute(k, v === true ? "" : v);
  }
  appendKids(n, kids);
  return n;
}

function appendKids(n, kids) {
  for (const k of kids) {
    if (k == null || k === false) continue;
    if (Array.isArray(k)) appendKids(n, k);
    else n.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}

export function icon(name, size = 16) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

export function clear(node) { node.replaceChildren(); return node; }

export function toast(message, kind = "") {
  const box = document.getElementById("toasts");
  if (!box) return;
  const t = h("div", { class: "toast " + kind, text: message, role: "status" });
  box.append(t);
  setTimeout(() => t.remove(), 3800);
}

export function trimNum(x) {
  return (Math.round(x * 10) / 10).toString().replace(/\.0$/, "");
}

export function fmtInrCompact(n) {
  if (n == null) return "–";
  const a = Math.abs(n);
  if (a >= 1e7) return "₹" + trimNum(n / 1e7) + "Cr";
  if (a >= 1e5) return "₹" + trimNum(n / 1e5) + "L";
  if (a >= 1e3) return "₹" + trimNum(n / 1e3) + "k";
  return "₹" + Math.round(n);
}

export function fmtMoney(n) {
  if (n == null) return "–";
  return "₹" + Number(n).toLocaleString("en-IN");
}

export function fmtTokens(n) {
  if (n == null) return "–";
  return n >= 1000 ? trimNum(n / 1000) + "k" : String(Math.round(n));
}

export function fmtNum(n) {
  return n == null ? "–" : Number(n).toLocaleString();
}

export function fmtWhen(ts) {
  if (!ts) return "–";
  return new Date(ts * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function truncate(s, n = 60) {
  s = String(s || "");
  return s.length <= n ? s : s.slice(0, n - 1).trimEnd() + "…";
}

export function pct(v) {
  return v == null ? "–" : Math.round(v * 100) + "%";
}

export function offlineBanner() {
  return h("div", { class: "banner warn" },
    icon("alert", 14),
    h("div", {}, "Backend not connected. Start it with ", h("code", { text: "python -m web.server" }),
      " and open ", h("code", { text: "http://127.0.0.1:8000" }),
      ", or add ", h("code", { text: "?api=<backend-url>&token=<access-token>" }), " to this page's address."));
}

export function modal(title, body, foot) {
  const close = () => backdrop.remove();
  const backdrop = h("div", { class: "modal-backdrop", onclick: e => { if (e.target === backdrop) close(); } },
    h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title },
      h("div", { class: "modal-head" }, h("h2", { text: title }),
        h("button", { class: "icon-btn", type: "button", "aria-label": "Close", onclick: close }, icon("x", 16))),
      h("div", { class: "modal-body" }, body),
      foot ? h("div", { class: "modal-foot" }, foot) : null));
  document.body.append(backdrop);
  const onKey = e => { if (e.key === "Escape") { close(); document.removeEventListener("keydown", onKey); } };
  document.addEventListener("keydown", onKey);
  return { close, backdrop };
}
