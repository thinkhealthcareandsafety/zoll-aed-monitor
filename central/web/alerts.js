"use strict";
// Alerts: active, open, acknowledged and history; acknowledge, resolve and mark false alarms in place.
let TABS = null;
const STATE_WORD = { open: "Open", acknowledged: "Acknowledged", resolved: "Resolved" };

function who(a) {
  if (a.state === "acknowledged") return "Acknowledged by " + a.ack_by + (a.ack_note ? ": " + a.ack_note : "");
  if (a.state === "resolved") return (a.resolved_how === "auto" ? "Cleared by itself " : "Resolved by " + (a.resolved_by_email || "–") + " ") + fmtTime(a.resolved_at) + (a.ack_note ? ": " + a.ack_note : "");
  return "";
}
function actions(a) {
  if (!can("operator") || a.state === "resolved") return "";
  return h("div", { class: "rowact" },
    a.state === "open" ? h("button", { class: "sm", type: "button", onclick: guard(null, async () => {
      const n = await promptDlg("Acknowledge alert", "Note (optional)", { ok: "Acknowledge", hint: "Acknowledge means “I have seen it and I am on it”. The alert stays until the cause ends." }); if (n === null) return;
      await api("POST", "/api/alerts/" + a.id + "/acknowledge", { note: n }); toast("Alert acknowledged."); await show(); }) }, "Acknowledge") : null,
    h("button", { class: "sm", type: "button", onclick: guard(null, async () => {
      const n = await promptDlg("Resolve alert", "How was it fixed? (optional)", { ok: "Resolve", hint: "If the cause is still there, a new alert opens at the next check." }); if (n === null) return;
      await api("POST", "/api/alerts/" + a.id + "/resolve", { note: n }); toast("Alert resolved."); await show(); }) }, "Resolve"),
    dropdown(h("button", { class: "sm ghost", type: "button", "aria-label": "More for this alert" }, icon("more")),
      [{ label: "Mark as a false alarm", onClick: guard(null, async () => { await api("POST", "/api/alerts/" + a.id + "/false-alarm", { value: true }); toast("Marked as a false alarm."); }) }]));
}
async function show() {
  const k = TABS.current(), p = clear($("#panel"));
  try {
    const data = await api("GET", "/api/alerts?state=" + k);
    p.append(data.alerts.length ? table(["Severity", "Alert", "Cabinet", "State", "Opened", ""], data.alerts.map((a) => [badge(SEV(a.severity), LEVEL_WORD[SEV(a.severity)]),
      h("div", {}, h("strong", {}, a.title), h("div", { class: "small mut" }, a.detail), who(a) ? h("div", { class: "small" }, who(a)) : null),
      h("div", {}, h("a", { href: "/cabinet?id=" + a.cabinet_id }, a.cabinet), h("div", { class: "small mut" }, a.site)),
      badge(a.state === "open" ? "warning" : a.state === "acknowledged" ? "info" : "ok", STATE_WORD[a.state]), fmtTime(a.opened_at), actions(a)]))
      : h("div", { class: "card" }, h("div", { class: "empty" }, k === "active" ? "No active alerts. Every cabinet is within its limits." : "Nothing here.")));
  } catch (e) { if (e.message !== "login") p.append(h("div", { class: "msg err", role: "alert" }, e.message)); }
}
(async () => {
  await boot("alerts");
  TABS = tabbar([["active", "Active"], ["open", "Open"], ["acknowledged", "Acknowledged"], ["resolved", "History"]], show, { label: "Alert state" });
  clear($("#main")).append(pageHead("Alerts", { sub: "A cabinet missing its report, a reading out of range, an AED that needs attention, pads or battery near expiry." }), TABS.el, tabpanel("x"));
  await show();
  setInterval(() => { if (!document.hidden && !document.querySelector("dialog[open]")) show(); }, 60000);
})().catch((e) => { if (e.message !== "login") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
