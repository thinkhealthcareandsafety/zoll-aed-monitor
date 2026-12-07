// Applies the saved light/dark choice before the page paints (loaded in <head>; strict CSP allows no inline script).
(function () {
  try { var t = localStorage.getItem("aedc.theme"); if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t); } catch (e) { /* storage blocked: follow the system */ }
})();
