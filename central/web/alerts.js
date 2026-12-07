"use strict";
// Alerts: active list and history; acknowledge and resolve.
let STATE = "active";
const TABS = [["active", "Active"], ["open", "Open (not yet seen)"], ["acknowledged", "Acknowledged"], ["resolved", "History"]];

async function render() {
  const data = await api("GET", "/api/alerts?state=" + STATE), msg = h("div", { role: "status" });
  const tabs = h("div", { class: "tabs", role: "group", "aria-label": "Alert state" }, TABS.map(([v, t]) =>
    h("button", { "aria-pressed": String(v === STATE), onclick: () => { STATE = v; render(); } }, t)));
  const row = (a) => {
    const act = [];
    if (can("operator") && a.state === "open") act.push(h("button", { onclick: guard(msg, async () => { await api("POST", "/api/alerts/" + a.id + "/acknowledge", { note: prompt("Note (optional)") || "" }); await render(); }) }, "Acknowledge"));
    if (can("operator") && a.state !== "resolved") act.push(h("button", { onclick: guard(msg, async () => { await api("POST", "/api/alerts/" + a.id + "/resolve", { note: prompt("How was it fixed? (optional)") || "" }); await render(); }) }, "Resolve"));
    const who = a.state === "acknowledged" ? "Acknowledged by " + a.ack_by + (a.ack_note ? ": " + a.ack_note : "") :
      a.state === "resolved" ? (a.resolved_how === "auto" ? "Cleared by itself " : "Resolved by " + a.resolved_by_email + " ") + fmtTime(a.resolved_at) + (a.ack_note ? ": " + a.ack_note : "") : "";
    return h("tr", {}, h("td", {}, badge(SEV(a.severity), a.severity)),
      h("td", {}, h("strong", {}, a.title), h("div", { class: "small mut" }, a.detail), who ? h("div", { class: "small" }, who) : null),
      h("td", {}, h("a", { href: "/cabinet?id=" + a.cabinet_id }, a.cabinet), h("div", { class: "small mut" }, a.site)),
      h("td", {}, a.state), h("td", {}, fmtTime(a.opened_at)), h("td", {}, act));
  };
  clear($("#main")).append(h("h1", {}, "Alerts"), h("p", { class: "sub" }, "Problems found by the platform: a cabinet missing its report, a reading outside its range, an AED that needs attention, pads or battery near expiry."),
    tabs, msg, h("div", { class: "card" }, data.alerts.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Level", "Alert", "Cabinet", "State", "Opened", ""].map((t) => h("th", {}, t)))),
      h("tbody", {}, data.alerts.map(row))) : h("div", { class: "empty" }, STATE === "active" ? "No active alerts. All cabinets are within their limits." : "Nothing here.")),
    h("p", { class: "small mut" }, "Acknowledge = “I have seen it, I am on it” (the alert stays until the cause ends). Resolve = close it now; if the cause is still there a new alert opens at the next check."));
}
(async () => { await boot("alerts"); await render(); setInterval(() => { if (!document.hidden) render().catch(() => {}); }, 60000); })();
