/*UFA-BUG THRF BEGIN*/
if (typeof window !== "undefined" && window.UFA_BUGS && window.UFA_BUGS.length && window.UFA_BUGS.some(function (b) { return String(b).indexOf("TH10-RF-") === 0; })) { (function () {
/* THRF (theasis refill, 2026-12-15, bugs-work/refill/DESIGN-REFILL-2026-12-15.md). Present only when the adapter set window.UFA_BUGS
   and it names at least one TH10-RF id; otherwise this block defines nothing. It sits right after the frozen TH10 block, which is not
   changed, and wraps the frozen window.__th10 pre/post pair (the two call sites around this.scene.render() in the render loop): pre puts
   back its own saved energy and then calls the frozen pre; post calls the frozen post and then, at the same step boundary as TH10
   (end of frame k > 30 with (k - 30) % 8 == 0, baseline at k == 30), runs its own copy of the TH10 tracker plus the refill quantities
   and ADDS 2^bit of every armed refill cause whose gate holds (bits 37 to 52) to player.energy, saving the value it found. The
   frozen TH10 bits 0 to 36 and the refill bits 37 to 52 share extra.energy - 20; every sum of distinct powers of two below 2^53 plus
   20 is an exact double, and the seven TH10 spares (bits 8, 10, 11, 31, 34, 35, 36) are never armed, so the code never reaches 2^53. */
var RF_IDS = ["R01", "R02", "R03", "R04", "R05", "R06", "R07", "R08", "R09", "RP01", "RP02", "RP03", "RP04", "RP05", "RP06", "RP07"];
var RF_BIT0 = 37;
/*THRF-TRACK BEGIN*/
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
/*THRF-TRACK END*/
/*THRF-RF BEGIN*/
function RfTracker() { this.tr = new Tracker(); this.nk = 0; this.ks = 0; }
RfTracker.prototype.reset = function (S) { this.tr.reset(S); this.nk = 0; this.ks = 0; };
RfTracker.prototype.step = function (S) {
  if (this.tr.p1 === null) { this.reset(S); return null; }
  var P = this.tr.p1, Q = this.tr.p2, j, i;
  var F = this.tr.step(S);
  var mx = 0.0, mz = 0.0;
  if (Q !== null) { mx = P.x - Q.x; mz = P.z - Q.z; }
  var H = [];
  for (j = 0; j < F.hits.length; j++) {
    i = F.hits[j];
    var dx = P.ex[i] - P.x, dz = P.ez[i] - P.z;
    H.push({"q": Q !== null, "d2": dx * dx + dz * dz, "dot": mx * dx + mz * dz, "cr": mx * dz - mz * dx});
  }
  var G = {"F": F, "nk": this.nk, "ks": this.ks, "H": H};
  this.nk = this.nk + F.kills.length;
  if (F.w === 1) this.ks = this.ks + F.kills.length;
  return G;
};
/*THRF-RF END*/
/*THRF-GATES BEGIN*/
function adv(G, h) { return h.q && G.F.own2 >= 1.0 && h.dot > 0 && h.dot * h.dot >= 0.25 * h.d2; }
function strafe(G, h, L) { return h.q && G.F.own2 >= 1.0 && h.cr * h.cr >= L * h.d2; }
function anyh(G, f) { for (var j = 0; j < G.H.length; j++) { if (f(G.H[j])) return true; } return false; }
function dmg2(G) { return G.F.t - G.F.lastDmg <= 2; }
function hit3(G) { return G.F.t - G.F.lastHit <= 3; }
function r01(G) { return dmg2(G) && anyh(G, function (h) { return adv(G, h); }); }
function r02(G) { return hit3(G) && anyh(G, function (h) { return adv(G, h); }); }
function r03(G) { return dmg2(G) && anyh(G, function (h) { return adv(G, h) && h.d2 >= 16.0; }); }
function r04(G) { return anyh(G, function (h) { return adv(G, h) && h.d2 <= 16.0; }); }
function r05(G) { return G.F.own2 >= 1.0 && anyh(G, function (h) { return h.d2 <= 9.0; }); }
function r06(G) { return dmg2(G) && anyh(G, function (h) { return h.d2 <= 9.0; }); }
function r07(G) { return anyh(G, function (h) { return strafe(G, h, 1.0); }); }
function r08(G) { return anyh(G, function (h) { return strafe(G, h, 0.5); }); }
function r09(G) { return anyh(G, function (h) { return strafe(G, h, 0.5) && h.d2 >= 16.0; }); }
var GATES = {
  "R01": function (G) { return G.F.alive && r01(G); },
  "R02": function (G) { return G.F.alive && r02(G); },
  "R03": function (G) { return G.F.alive && r03(G); },
  "R04": function (G) { return G.F.alive && r04(G); },
  "R05": function (G) { return G.F.alive && r05(G); },
  "R06": function (G) { return G.F.alive && r06(G); },
  "R07": function (G) { return G.F.alive && r07(G); },
  "R08": function (G) { return G.F.alive && r08(G); },
  "R09": function (G) { return G.F.alive && r09(G); },
  "RP01": function (G) { return G.F.alive && G.ks >= 1 && r01(G); },
  "RP02": function (G) { return G.F.alive && G.ks >= 1 && r05(G); },
  "RP03": function (G) { return G.F.alive && G.ks >= 1 && r07(G); },
  "RP04": function (G) { return G.F.alive && G.ks >= 1 && r03(G); },
  "RP05": function (G) { return G.F.alive && G.nk >= 2 && r02(G); },
  "RP06": function (G) { return G.F.alive && G.nk >= 2 && r08(G); },
  "RP07": function (G) { return G.F.alive && G.nk >= 2 && r04(G); }
};
/*THRF-GATES END*/
/*THRF-EVAL BEGIN*/
var ARMED = {}, ARMED_LIST = [];
for (var a = 0; a < RF_IDS.length; a++) {
  if (window.UFA_BUGS.indexOf("TH10-RF-" + RF_IDS[a]) >= 0) { ARMED[RF_IDS[a]] = RF_BIT0 + a; ARMED_LIST.push("TH10-RF-" + RF_IDS[a]); }
}
window.__thrf_armed = ARMED_LIST;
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
var tracker = new RfTracker(), prevDisp = null, saved = null;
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
var prevTh10 = window.__th10;
window.__th10 = {
  pre: function (g) {                      // before a frame renders: put back the value this block found, then the frozen pre
    if (saved !== null && g.player) { g.player.energy = saved; saved = null; }
    if (prevTh10) prevTh10.pre(g);
  },
  post: function (g) {                     // after a frame rendered: the frozen post first, then this block
    if (prevTh10) prevTh10.post(g);
    if (!g.player || !g.player.gunLoadout || g.player.gunLoadout.length !== 5 || !g.enemyList || g.enemyList.length < 19) return;
    var fr = Math.round(window.__ufaT * 60 / 1000);
    if (fr === 30) { prevDisp = null; tracker = new RfTracker(); tracker.reset(snap(g)); return; }
    if (fr < 30 || (fr - 30) % 8 !== 0) return;
    var G = tracker.step(snap(g));
    if (G === null) return;
    var code = 0;
    for (var id in ARMED) { if (GATES[id](G)) code = code + Math.pow(2, ARMED[id]); }
    if (code > 0) { saved = g.player.energy; g.player.energy = g.player.energy + code; }
  }
};
/*THRF-EVAL END*/
})(); }
/*UFA-BUG THRF END*/
