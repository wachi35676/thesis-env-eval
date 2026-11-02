/* UFA init script for Operation Ironhold (uid R00119). Inserted as the first
   script in <head> of the WORKING COPY only. It runs before the game boots and
   (1) takes over requestAnimationFrame so the adapter decides when a frame runs
   and with what timestamp (lockstep), (2) seeds Math.random from ?seed=N,
   (3) replaces performance.now with the virtual clock (the game reads it into
   `perfNow` at load and uses it for the gunfire alert cooldown, the combat
   director sweep timer and camera shake), (4) stubs pointer lock so the game
   believes the mouse is captured and never pauses itself. No game rule changes. */
(function(){
  var q = new URLSearchParams(location.search);
  var s = (parseInt(q.get('seed') || '1', 10) >>> 0) || 1;
  Math.random = function(){ s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; };
  window.__ufaSeed = function(v){ s = (v >>> 0) || 1; };
  window.__ufaT = 0;
  performance.now = function(){ return window.__ufaT; };
  var callbacks = new Map(), next = 0;
  window.requestAnimationFrame = function(cb){ callbacks.set(++next, cb); return next; };
  window.cancelAnimationFrame = function(id){ callbacks.delete(id); };
  window.__ufaFrames = 0;
  window.__ufaRunFrame = function(now){
    window.__ufaT = now;
    var batch = callbacks; callbacks = new Map();
    batch.forEach(function(cb){ window.__ufaFrames++; cb(now); });
  };
  Object.defineProperty(document, 'pointerLockElement', { get: function(){ return document.body; }, configurable: true });
  Element.prototype.requestPointerLock = function(){};
  document.exitPointerLock = function(){};
})();
