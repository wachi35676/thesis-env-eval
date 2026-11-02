// UFA init script for BALLPOINT BREACH, injected BEFORE the page's own scripts
// (Page.addScriptToEvaluateOnNewDocument). It makes the browser game steppable
// and seedable without editing game code:
//   * Math.random      -> a seedable mulberry32 stream (window.__ufaSeed(n));
//   * performance.now  -> a virtual clock advanced only by the adapter;
//   * requestAnimationFrame -> queued, never auto-run, so the game advances only
//                         when the adapter steps it (lockstep).
(() => {
  let s = 1 >>> 0;
  function rnd() {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }
  Math.random = rnd;
  window.__ufaSeed = (v) => { s = (v >>> 0); };
  let vt = 0;
  performance.now = () => vt;
  window.__ufaClock = { get: () => vt, set: (v) => { vt = v; }, adv: (d) => { vt += d; } };
  const q = [];
  window.requestAnimationFrame = (cb) => { q.push(cb); return q.length; };
  window.cancelAnimationFrame = () => {};
  window.__ufaRafQueue = q;
})();
