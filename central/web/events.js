"use strict";
// Events: every event of every cabinet, searchable, filterable by severity, site and time, sortable by time or severity.
(async () => {
  await boot("events");
  const sites = (await api("GET", "/api/sites")).sites;
  clear($("#main")).append(pageHead("Events", { sub: "What the cabinets reported. Select an event to see its details and picture." }), eventsBrowser({ sites, since: 7 }));
})().catch((e) => { if (e.message !== "login") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
