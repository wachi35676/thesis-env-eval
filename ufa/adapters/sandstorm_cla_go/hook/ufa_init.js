/* UFA init script for Sandstorm / Cla-Go (uid R49872). Inserted as the first
   script in <head> of the WORKING COPY only. Runs before the game boots and
   (1) takes over requestAnimationFrame so the adapter decides when a frame runs
   and with what timestamp (lockstep), (2) seeds Math.random from ?seed=N,
   (3) replaces performance.now with the virtual clock. No game rule changes. */
(function(){
  var q = new URLSearchParams(location.search);
  var s = (parseInt(q.get('seed') || '1', 10) >>> 0) || 1;
  Math.random = function(){ s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; };
  window.__ufaSeed = function(v){ s = (v >>> 0) || 1; };
  /* the single bug guard list (contract 1.3 bug tools): cause ids armed for this launch,
     from ?ufa_bugs=ID,ID. Read once here before the game boots; empty when nothing is armed. */
  window.UFA_BUGS = Object.freeze((q.get('ufa_bugs') || '').split(',').filter(function(x){ return x.length > 0; }));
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
})();
