/* 显示页 <-> 自动化桥：把桥发来的命令交给页面自己的 syncApply。
 *
 *   <script src="http://127.0.0.1:8787/bridge-link.js"></script>
 *
 * 页面加载完之后再挂，保证 syncApply 已经定义好。
 */
(function () {
  var src = (document.currentScript && document.currentScript.src) || "http://127.0.0.1:8787/bridge-link.js";
  var m = src.match(/^https?:\/\/[^\/]+/);
  var BASE = m ? m[0] : "http://127.0.0.1:8787";

  var HANDLED = ["draw", "judge", "abandon", "intermission", "close",
                 "mode", "count", "toggle", "tier", "mbToggle", "mbTest", "updatePersonas", "vote"];

  function deliver(cmd) {
    if (!cmd || !cmd.type) return false;
    if (HANDLED.indexOf(cmd.type) < 0) return false;
    if (typeof window.syncApply !== "function") return false;
    try {
      window.syncApply(cmd);
      return true;
    } catch (e) {
      return false;
    }
  }

  function connect() {
    var es;
    try { es = new EventSource(BASE + "/events"); } catch (e) { return; }
    es.onmessage = function (ev) {
      var item;
      try { item = JSON.parse(ev.data); } catch (e) { return; }
      if (item.kind === "cmd" && item.data) {
        var ok = deliver(item.data);
        try { console.log("[bridge-link] cmd", item.data.type, ok ? "ok" : "skipped"); } catch (e) {}
      }
    };
    es.onerror = function () {
      try { console.log("[bridge-link] bridge disconnected"); } catch (e) {}
    };
  }


  try {
    fetch(BASE + "/hello", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page: "lottery" })
    }).catch(function () {});
  } catch (e) {}
  var _hb = setInterval(function () {
    try {
      fetch(BASE + "/hello", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ page: "lottery" }) }).catch(function () {});
    } catch (e) {}
  }, 30000);

  function boot() {
    if (typeof window.syncApply === "function") { connect(); return; }
    var tries = 0;
    var t = setInterval(function () {
      tries++;
      if (typeof window.syncApply === "function") { clearInterval(t); connect(); }
      else if (tries > 40) { clearInterval(t); }
    }, 250);
  }

  if (document.readyState === "complete") boot();
  else window.addEventListener("load", boot);

  window.LimbusBridgeLink = { deliver: deliver, base: BASE };
})();
