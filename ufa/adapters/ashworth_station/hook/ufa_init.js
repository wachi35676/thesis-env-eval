/* UFA init script for Ashworth Station (uid R41865). Inserted as the first
   script in <head> of the WORKING COPY only. It runs before the game boots and
   (1) takes over requestAnimationFrame so the adapter decides when a frame runs
   and with what timestamp (lockstep), (2) seeds Math.random from ?seed=N so the
   whole boot, including procedural textures and AI, is reproducible. Nothing
   here changes game rules. */
(function(){
  var q = new URLSearchParams(location.search);
  var s = (parseInt(q.get('seed') || '1', 10) >>> 0) || 1;
  Math.random = function(){ s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; };
  window.__ufaSeed = function(v){ s = (v >>> 0) || 1; };
  var callbacks = new Map(), next = 0;
  window.requestAnimationFrame = function(cb){ callbacks.set(++next, cb); return next; };
  window.cancelAnimationFrame = function(id){ callbacks.delete(id); };
  window.__ufaFrames = 0;
  window.__ufaRunFrame = function(now){
    var batch = callbacks; callbacks = new Map();
    batch.forEach(function(cb){ window.__ufaFrames++; cb(now); });
  };
})();
