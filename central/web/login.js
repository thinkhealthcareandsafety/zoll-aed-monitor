"use strict";
$("#f").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try { await api("POST", "/api/login", { email: $("#e").value, password: $("#p").value }); location.href = "/"; }
  catch (e) { flash($("#m"), e.message, "err"); }
});
