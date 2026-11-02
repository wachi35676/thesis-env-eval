/* UFA init for Greywatch (uid R40000). Runs first in <head> of the WORKING COPY.
 * 1. Math.random is replaced by a seeded mulberry32 stream (?seed=N). The hook
 *    re-seeds it at the moment lockstep starts, so frames that ran on the real
 *    clock before the round (menu, map build) cannot shift the episode's draws.
 * 2. ?map=<id> is written to the game's own map preference key before boot.
 * 3. The service worker is not registered (every load comes from the copy).
 */
(function () {
  var q = new URLSearchParams(location.search);
  var seed = (parseInt(q.get("seed") || "1", 10) >>> 0) || 1;
  function mulberry(a) {
    return function () {
      a = (a + 0x6D2B79F5) >>> 0;
      var t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  var rnd = mulberry(seed);
  Math.random = function () { return rnd(); };
  window.__ufa_seed = seed;
  window.__ufa_reseed = function (s) { rnd = mulberry((s >>> 0) || 1); };
  try {
    var map = q.get("map");
    if (map) localStorage.setItem("greywatch.map", map);
  } catch (e) {}
  try {
    if (navigator.serviceWorker) {
      navigator.serviceWorker.register = function () { return Promise.reject(new Error("ufa: no sw")); };
    }
  } catch (e) {}
})();
