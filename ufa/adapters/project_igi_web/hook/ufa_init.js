// UFA init for project_igi_web. Runs first in <head>.
// - seeds Math.random from ?seed=N (mulberry32), so box and enemy placement reproduce
// - holds requestAnimationFrame so the shipped render loop never ticks on its own
//   (the hook ticks the scene in lockstep, 8 frames per control step)
// - blocks the enemy model fetch to models.babylonjs.com so the game takes its own
//   offline fallback (a box enemy) every time, instead of depending on the internet
(function () {
  var q = new URLSearchParams(location.search);
  var s = (parseInt(q.get("seed") || "1", 10) >>> 0) || 1;
  Math.random = function () {
    s |= 0; s = (s + 0x6D2B79F5) | 0;
    var t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  window.__ufa_errs = [];
  window.addEventListener("error", function (e) { window.__ufa_errs.push("error:" + e.message + " @" + (e.filename||"") + " T:" + (e.target && (e.target.src || e.target.href))); }, true);
  window.addEventListener("unhandledrejection", function (e) { window.__ufa_errs.push("rejection:" + String(e.reason)); });
  var ce = console.error; console.error = function () { window.__ufa_errs.push("console:" + Array.prototype.join.call(arguments, " ").slice(0, 300)); return ce.apply(console, arguments); };
  window.__ufa_raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = function () { return 0; };
  var open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (m, u) {
    if (typeof u === "string" && u.indexOf("models.babylonjs.com") >= 0) {
      window.__ufa_blocked = (window.__ufa_blocked || 0) + 1;
      arguments[1] = "/__ufa_blocked__";
    }
    return open.apply(this, arguments);
  };
  var f = window.fetch;
  window.fetch = function (u) {
    if (typeof u === "string" && u.indexOf("models.babylonjs.com") >= 0) {
      window.__ufa_blocked = (window.__ufa_blocked || 0) + 1;
      return Promise.reject(new Error("blocked by ufa"));
    }
    return f.apply(this, arguments);
  };
})();
