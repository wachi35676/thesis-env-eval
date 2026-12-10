/*UFA-BUG TH10 BEGIN*/
if (typeof window !== "undefined" && window.UFA_BUGS && window.UFA_BUGS.length) { (function () {
/* TH10 (theasis, 2026-12-10). One evaluator at the end of each control step, in the game's own bundle. Present only when the
   adapter set window.UFA_BUGS (it does so only for a non empty arming list); otherwise this block defines nothing and the two call
   sites in the render loop do nothing. The step boundary: the CORE adapter's lockstep hook runs 30 settling frames at reset and
   then 8 frames of 1/60 s per control step, through the virtual clock window.__ufaT (frame k at k*1000/60 ms); the end of a
   step is the end of a frame k > 30 with (k - 30) % 8 == 0, and k == 30 is the reset baseline. The symptom: the sum of 2^bit of
   the armed causes whose gate holds is ADDED to player.energy at the end of the step (published by the adapter as extra.energy,
   read by no arm, no layer and no game rule in that window) and the saved value is put back before the next frame renders. */
var TH10_IDS = ["R01", "R02", "R03", "R04", "R05", "R06", "R07", "R08", "R09", "R10", "R11", "R12", "R13",
                "P01", "P02", "P03", "P04", "P05", "P06", "P07", "P08", "P09", "P10",
                "RP01", "RP02", "RP03", "RP04", "RP05", "RP06", "RP07", "RP08", "RP09", "RP10", "RP11", "RP12", "RP13", "RP14"];
/*TH10-TRACK BEGIN*/
var START = [50, 25, 25, 30, 10];
var PACK_OF = {"pistolAmmo": 0, "shotgunAmmo": 1, "akAmmo": 2, "raygunAmmo": 3, "lightninggunAmmo": 4};
function Tracker() { this.p1 = null; }
Tracker.prototype.reset = function (S) {
  this.p1 = S; this.p2 = null; this.t = 0;
  this.shots = [0, 0, 0, 0, 0]; this.packs = [0, 0, 0, 0, 0]; this.hpk = 0;
  this.hitT = []; this.killT = []; this.dmgT = []; this.hitWho = [];
};
Tracker.prototype.step = function (S) {
  if (this.p1 === null) { this.reset(S); return null; }
  var P = this.p1, Q = this.p2, i, j, k, u;
  this.t = this.t + 1;
  var t = this.t, w = S.w, n = S.eh.length;
  var hits = [], kills = [];
  for (i = 0; i < n; i++) {
    if (P.ea[i] && S.eh[i] < P.eh[i]) hits.push(i);
    if (P.ea[i] && !S.ea[i]) kills.push(i);
  }
  var fired = S.ammo[w] < P.ammo[w];
  if (fired) this.shots[w] = this.shots[w] + 1;
  var shots = this.shots[w];
  var dmg = P.h - S.h > 0;
  var alive = S.h > 0 && P.h > 0;
  var own2 = -1.0;
  if (Q !== null) own2 = (P.x - Q.x) * (P.x - Q.x) + (P.z - Q.z) * (P.z - Q.z);
  var hd2 = [], hmv2 = [], hgrow = [];
  for (j = 0; j < hits.length; j++) {
    i = hits[j];
    var dx = P.ex[i] - P.x, dz = P.ez[i] - P.z;
    var d2 = dx * dx + dz * dz;
    hd2.push(d2);
    if (Q !== null) {
      var mx = P.ex[i] - Q.ex[i], mz = P.ez[i] - Q.ez[i];
      hmv2.push(mx * mx + mz * mz);
      var qx = Q.ex[i] - Q.x, qz = Q.ez[i] - Q.z;
      hgrow.push(d2 - (qx * qx + qz * qz));
    } else { hmv2.push(-1.0); hgrow.push(-1.0e9); }
  }
  var kd2 = [];
  for (j = 0; j < kills.length; j++) {
    i = kills[j];
    var kx = P.ex[i] - P.x, kz = P.ez[i] - P.z;
    kd2.push(kx * kx + kz * kz);
  }
  var lastDmg = this.dmgT.length > 0 ? this.dmgT[this.dmgT.length - 1] : -1000;
  var lastHit = this.hitT.length > 0 ? this.hitT[this.hitT.length - 1] : -1000;
  var lastKill = this.killT.length > 0 ? this.killT[this.killT.length - 1] : -1000;
  var hitsIn4 = 0;
  for (k = 0; k < this.hitT.length; k++) { u = this.hitT[k]; if (t - u <= 4) hitsIn4 = hitsIn4 + 1; }
  var otherHit2 = false;
  for (k = 0; k < this.hitWho.length; k++) {
    var hw = this.hitWho[k];
    if (t - hw[0] <= 2) { for (j = 0; j < hits.length; j++) { if (hw[1] !== hits[j]) otherHit2 = true; } }
  }
  var F = {"t": t, "alive": alive, "w": w, "fired": fired, "shots": shots, "start": START[w],
           "hits": hits, "kills": kills, "hd2": hd2, "hmv2": hmv2, "hgrow": hgrow, "kd2": kd2,
           "own2": own2, "dmg": dmg, "hprev": P.h, "lastDmg": lastDmg, "lastHit": lastHit,
           "lastKill": lastKill, "hitsIn4": hitsIn4, "otherHit2": otherHit2,
           "packs": this.packs.slice(), "hpk": this.hpk};
  if (hits.length > 0) { this.hitT.push(t); for (j = 0; j < hits.length; j++) this.hitWho.push([t, hits[j]]); }
  if (kills.length > 0) this.killT.push(t);
  if (dmg) this.dmgT.push(t);
  for (k = 0; k < S.picks.length; k++) {
    var nm = S.picks[k];
    if (Object.prototype.hasOwnProperty.call(PACK_OF, nm)) { var pk = PACK_OF[nm]; this.packs[pk] = this.packs[pk] + 1; }
    if (nm === "healthPack") this.hpk = this.hpk + 1;
  }
  this.p2 = P; this.p1 = S;
  return F;
};
/*TH10-TRACK END*/
/*TH10-GATES BEGIN*/
function anyhit(F, d2min, d2max, mv2min, growPos) {
  for (var j = 0; j < F.hits.length; j++) {
    var ok = true;
    if (d2min !== null && F.hd2[j] < d2min) ok = false;
    if (d2max !== null && F.hd2[j] > d2max) ok = false;
    if (mv2min !== null && F.hmv2[j] < mv2min) ok = false;
    if (growPos && !(F.hgrow[j] > 0)) ok = false;
    if (ok) return true;
  }
  return false;
}
function anykill(F, d2min, d2max) {
  for (var j = 0; j < F.kills.length; j++) {
    var ok = true;
    if (d2min !== null && F.kd2[j] < d2min) ok = false;
    if (d2max !== null && F.kd2[j] > d2max) ok = false;
    if (ok) return true;
  }
  return false;
}
function anykillmv(F, mv2min) {
  for (var j = 0; j < F.kills.length; j++) {
    var i = F.kills[j];
    for (var k = 0; k < F.hits.length; k++) { if (F.hits[k] === i && F.hmv2[k] >= mv2min) return true; }
  }
  return false;
}
function start(F) { return F.shots < F.start; }
function refill(F) { return F.shots >= F.start; }
var GATES = {
  "R01": function (F) { return F.alive && anyhit(F, 144.0, null, null, false); },
  "R02": function (F) { return F.alive && anykill(F, 100.0, null); },
  "R03": function (F) { return F.alive && F.own2 >= 1.0 && anyhit(F, 64.0, null, null, false); },
  "R04": function (F) { return F.alive && F.own2 >= 1.0 && anykill(F, 36.0, null); },
  "R05": function (F) { return F.alive && anyhit(F, 64.0, null, 0.36, false); },
  "R06": function (F) { return F.alive && anykillmv(F, 0.36); },
  "R07": function (F) { return F.alive && F.t - F.lastKill <= 20 && anykill(F, null, null); },
  "R08": function (F) { return F.alive && F.t - F.lastDmg <= 2 && anyhit(F, 36.0, null, null, false); },
  "R09": function (F) { return F.alive && F.t - F.lastDmg <= 5 && anykill(F, null, null); },
  "R10": function (F) { return F.alive && F.own2 >= 1.0 && anyhit(F, null, null, null, true); },
  "R11": function (F) { return F.alive && F.otherHit2; },
  "R12": function (F) { return F.alive && anykill(F, null, 25.0); },
  "R13": function (F) { return F.alive && F.hitsIn4 >= 2 && anyhit(F, 64.0, null, null, false); },
  "P01": function (F) { return F.alive && F.w === 1 && start(F) && F.hits.length > 0; },
  "P02": function (F) { return F.alive && F.w === 2 && start(F) && F.hits.length > 0; },
  "P03": function (F) { return F.alive && F.w === 3 && start(F) && F.hits.length > 0; },
  "P04": function (F) { return F.alive && F.w === 4 && start(F) && F.hits.length > 0; },
  "P05": function (F) { return F.alive && F.w === 0 && refill(F) && F.hits.length > 0; },
  "P06": function (F) { return F.alive && F.w === 1 && refill(F) && F.hits.length > 0; },
  "P07": function (F) { return F.alive && F.w === 2 && refill(F) && F.hits.length > 0; },
  "P08": function (F) { return F.alive && F.w === 3 && refill(F) && F.hits.length > 0; },
  "P09": function (F) { return F.alive && F.w === 4 && refill(F) && F.hits.length > 0; },
  "P10": function (F) { return F.alive && F.hprev > 20 && F.hits.length > 0; },
  "RP01": function (F) { return F.alive && F.w === 1 && anyhit(F, 144.0, null, null, false); },
  "RP02": function (F) { return F.alive && F.w === 2 && anyhit(F, 256.0, null, null, false); },
  "RP03": function (F) { return F.alive && F.w === 3 && anyhit(F, 256.0, null, null, false); },
  "RP04": function (F) { return F.alive && F.w === 1 && F.own2 >= 1.0 && anyhit(F, 64.0, null, null, false); },
  "RP05": function (F) { return F.alive && F.w === 1 && F.t - F.lastDmg <= 2 && anyhit(F, 64.0, null, null, false); },
  "RP06": function (F) { return F.alive && F.w >= 2 && F.t - F.lastHit <= 3 && anyhit(F, 64.0, null, null, false); },
  "RP07": function (F) { return F.alive && F.w === 2 && F.own2 >= 1.0 && anyhit(F, 64.0, null, null, false); },
  "RP08": function (F) { return F.alive && F.w === 1 && anykill(F, 100.0, null); },
  "RP09": function (F) { return F.alive && F.w === 0 && refill(F) && anyhit(F, 64.0, null, null, false); },
  "RP10": function (F) { return F.alive && F.w === 2 && refill(F) && anyhit(F, 144.0, null, null, false); },
  "RP11": function (F) { return F.alive && F.w >= 1 && anyhit(F, 64.0, null, 0.36, false); },
  "RP12": function (F) { return F.alive && F.w >= 1 && F.t - F.lastDmg <= 5 && anykill(F, null, null); },
  "RP13": function (F) { return F.alive && F.w === 3 && F.own2 >= 1.0 && anyhit(F, null, null, null, false); },
  "RP14": function (F) { return F.alive && F.w >= 1 && F.t - F.lastKill <= 20 && anykill(F, null, null); }
};
/*TH10-GATES END*/
/*TH10-EVAL BEGIN*/
var ARMED = {}, ARMED_LIST = [];
for (var a = 0; a < TH10_IDS.length; a++) {
  if (window.UFA_BUGS.indexOf("TH10-" + TH10_IDS[a]) >= 0) { ARMED[TH10_IDS[a]] = a; ARMED_LIST.push("TH10-" + TH10_IDS[a]); }
}
window.__th10_armed = ARMED_LIST;
var GUI_PLANES = {plane: 1, plane2: 1, sdsdsdsd: 1};
function aimCentre(e) {            // verbatim the hook's own aimCentre (ufa_hook.js), the centre the adapter publishes as actor pos
  var mesh = e.mesh;
  mesh.computeWorldMatrix(true);
  var kids = mesh.getChildMeshes(false);
  for (var i = 0; i < kids.length; i++) kids[i].computeWorldMatrix(true);
  var lo = null, hi = null;
  function add(m) {
    var b = m.getBoundingInfo().boundingBox, a = b.minimumWorld, z = b.maximumWorld;
    if (!lo) { lo = a.clone(); hi = z.clone(); return; }
    lo.minimizeInPlace(a); hi.maximizeInPlace(z);
  }
  if (e.collisionMesh) add(e.collisionMesh);
  else kids.forEach(function (m) { if (m.isPickable && !GUI_PLANES[m.name]) add(m); });
  if (!lo) { var p = mesh.getAbsolutePosition(); return [p.x, p.y, p.z, 0]; }
  return [(lo.x + hi.x) / 2, (lo.y + hi.y) / 2, (lo.z + hi.z) / 2, (hi.y - lo.y) / 2];
}
var tracker = new Tracker(), prevDisp = null, saved = null;
function snap(g) {
  var p = g.player, cam = g.camera, S = {h: p.health, x: cam.position.x, z: cam.position.z, w: p.currentWeapon,
    ammo: p.gunLoadout.map(function (q) { return q.ammo; }), eh: [], ea: [], ex: [], ez: [], picks: []};
  g.enemyList.forEach(function (e) {
    var c = aimCentre(e);
    S.eh.push(Math.max(0, e.health)); S.ea.push(!e.destroyed); S.ex.push(c[0]); S.ez.push(c[2]);
  });
  var disp = g.collectibleList.map(function (c) { return c.mesh.isDisposed(); });
  if (prevDisp !== null) {
    for (var k = 0; k < disp.length; k++) if (disp[k] && !prevDisp[k]) S.picks.push(g.collectibleList[k].name);
  }
  prevDisp = disp;
  return S;
}
window.__th10 = {
  pre: function (g) {                      // before a frame renders: put back the clean value
    if (saved !== null && g.player) { g.player.energy = saved; saved = null; }
  },
  post: function (g) {                     // after a frame rendered
    if (!g.player || !g.player.gunLoadout || g.player.gunLoadout.length !== 5 || !g.enemyList || g.enemyList.length < 19) return;
    var fr = Math.round(window.__ufaT * 60 / 1000);
    if (fr === 30) { prevDisp = null; tracker = new Tracker(); tracker.reset(snap(g)); return; }
    if (fr < 30 || (fr - 30) % 8 !== 0) return;
    var F = tracker.step(snap(g));
    if (F === null) return;
    var code = 0;
    for (var id in ARMED) { if (GATES[id](F)) code = code + Math.pow(2, ARMED[id]); }
    if (code > 0) { saved = g.player.energy; g.player.energy = g.player.energy + code; }
  }
};
/*TH10-EVAL END*/
})(); }
/*UFA-BUG TH10 END*/
