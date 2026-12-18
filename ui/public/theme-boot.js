(function () {
  var stored = null;
  try { stored = localStorage.getItem("theme"); } catch (e) { stored = null; }
  var dark = stored ? stored === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  var root = document.documentElement;
  root.classList.toggle("dark", dark);
  root.classList.add("rv-pending");
  setTimeout(function () { root.classList.remove("rv-pending"); }, 4000);
})();
