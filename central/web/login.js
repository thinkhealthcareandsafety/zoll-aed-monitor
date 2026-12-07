"use strict";
$("#f").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const b = $("#f button"), m = $("#m");
  b.disabled = true; m.hidden = true;
  try { await api("POST", "/api/login", { email: $("#e").value, password: $("#p").value }); location.href = "/"; }
  catch (e) { m.textContent = e.message; m.hidden = false; b.disabled = false; $("#p").focus(); }
});
