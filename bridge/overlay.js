/* LIMBUS 叠层显隐：由自动化桥驱动。
 *
 *   <script src="http://127.0.0.1:8787/overlay.js"></script>
 *
 * 常规状态下页面照常显示；进入战斗（loading 淡出）时整页淡到全透明，
 * 胜负判定后再淡回来。手动的 show / hide 也走同一套。
 */
(function () {
  var src = (document.currentScript && document.currentScript.src) || "http://127.0.0.1:8787/overlay.js";
  var m = src.match(/^https?:\/\/[^\/]+/);
  var BASE = m ? m[0] : "http://127.0.0.1:8787";

  var FADE = 850;

  var css = document.createElement("style");
  css.setAttribute("data-lb-overlay", "1");
  css.textContent =
    "html.lb-ov,html.lb-ov body{transition:opacity " + FADE + "ms ease,-webkit-backdrop-filter " + FADE + "ms ease}" +
    "html.lb-ov.lb-hidden,html.lb-ov.lb-hidden body{opacity:0 !important;pointer-events:none !important}" +
    "html.lb-ov.lb-shown,html.lb-ov.lb-shown body{opacity:1 !important;pointer-events:auto}";
  (document.head || document.documentElement).appendChild(css);

  var root = document.documentElement;
  root.classList.add("lb-ov");
  root.classList.add("lb-shown");

  var LAST = "";

  function apply(mode, why) {
    if (mode === LAST) return;
    LAST = mode;
    if (mode === "hide") {
      root.classList.remove("lb-shown");
      root.classList.add("lb-hidden");
    } else if (mode === "show") {
      root.classList.remove("lb-hidden");
      root.classList.add("lb-shown");
    }
    try {
      window.dispatchEvent(new CustomEvent("lb-overlay", {
        detail: { mode: mode, why: why || "" }
      }));
    } catch (e) {}
  }


  try {
    fetch(BASE + "/hello", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page: "overlay" })
    }).catch(function () {});
  } catch (e) {}
  var _hb = setInterval(function () {
    try {
      fetch(BASE + "/hello", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ page: "overlay" }) }).catch(function () {});
    } catch (e) {}
  }, 30000);

  function connect() {
    var es;
    try { es = new EventSource(BASE + "/events"); } catch (e) { return; }
    es.onmessage = function (ev) {
      var item;
      try { item = JSON.parse(ev.data); } catch (e) { return; }
      if (item.kind === "overlay" && item.data) apply(item.data.mode, item.data.why);
    };
  }

  /* 首屏同步一次当前状态，避免刷新后卡在错误的一侧 */
  try {
    fetch(BASE + "/state", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        var ov = j && j.state && j.state.overlay;
        if (ov) apply(ov, "init");
      })
      .catch(function () {});
  } catch (e) {}

  connect();

  window.LimbusOverlay = { show: function (w) { apply("show", w); }, hide: function (w) { apply("hide", w); } };
})();
