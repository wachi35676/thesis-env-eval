/* UFA init script for Theasis (uid R00162). Inserted as the first script in <head> of the
   WORKING COPY's dist/index.html only. Runs before the game boots and
   (1) takes over requestAnimationFrame so the adapter decides when a frame runs and with what
   timestamp (lockstep), (2) seeds Math.random from ?seed=N, (3) replaces performance.now and
   Date.now with a virtual clock (enemy fire rate reads Date.now; Babylon's frame timing reads
   performance.now), (4) stubs alert (the game calls alert() when the gate opens and when all
   19 enemies are dead, which would block a headless page), (5) stubs pointer lock.
   No game rule changes. */
(function(){
  var q = new URLSearchParams(location.search);
  var s = (parseInt(q.get('seed') || '1', 10) >>> 0) || 1;
  Math.random = function(){ s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; };
  window.__ufaSeed = function(v){ s = (v >>> 0) || 1; };
  var T0 = 1700000000000;
  window.__ufaT = 0;
  performance.now = function(){ return window.__ufaT; };
  Date.now = function(){ return T0 + Math.floor(window.__ufaT); };
  window.alert = function(m){ (window.__ufaAlerts = window.__ufaAlerts || []).push(String(m)); };
  var callbacks = new Map(), next = 0;
  window.requestAnimationFrame = function(cb){ callbacks.set(++next, cb); return next; };
  window.cancelAnimationFrame = function(id){ callbacks.delete(id); };
  window.__ufaFrames = 0;
  window.__ufaRunFrame = function(now){
    window.__ufaT = now;
    var batch = callbacks; callbacks = new Map();
    batch.forEach(function(cb){ window.__ufaFrames++; cb(now); });
  };
  Element.prototype.requestPointerLock = function(){};
  document.exitPointerLock = function(){};
  Object.defineProperty(document, 'pointerLockElement', { get: function(){ return document.getElementById('renderCanvas'); }, configurable: true });
  window.addEventListener('error', function(e){ (window.__ufaErrors = window.__ufaErrors || []).push(String(e.message)); });
  // observation only (readiness diagnosis, 2026-11-05): keep the last console errors and warnings and any
  // unhandled promise rejection, so a load that ends with a disabled level root can say what failed
  var cons = window.__ufaConsole = [];
  function keep(kind, args){ try { cons.push(kind + ': ' + Array.prototype.map.call(args, function(a){
      return a && a.stack ? String(a.stack).slice(0, 300) : String(a).slice(0, 300); }).join(' '));
    if (cons.length > 60) cons.shift(); } catch (x) {} }
  ['error', 'warn'].forEach(function(k){ var o = console[k]; console[k] = function(){ keep(k, arguments); return o.apply(console, arguments); }; });
  window.addEventListener('unhandledrejection', function(e){ keep('unhandledrejection', [e.reason]); });
})();
