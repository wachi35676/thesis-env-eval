// Browser entry for the screenshot: the agent's first-person view drawn with the
// game's OWN renderer modules (client/src/mapRenderer.js, remotePlayers.js,
// weaponView.js), from a state dump the hook returns for {"cmd": "view"}.
// Bundled by render_view.mjs with esbuild from the working copy.
import * as THREE from 'three';
import { getMap } from '@shared/maps/index.js';
import { createRenderer, createCamera, createWorld, loadMap } from './mapRenderer.js';
import { createRemotePlayers, syncRemotePlayers } from './remotePlayers.js';
import { createWeaponView, setViewWeapon, renderWeaponView, updateWeaponView } from './weaponView.js';

const view = await (await fetch('view.json')).json();
const canvas = document.getElementById('c');
const renderer = createRenderer(canvas);
const world = createWorld(renderer);
const map = getMap(view.map);
loadMap(world, map);
const camera = createCamera(view.fov);
const remotes = createRemotePlayers(world.scene);
const weaponView = createWeaponView();
setViewWeapon(weaponView, view.weapon);

const states = new Map();
const roster = new Map();
for (const p of view.players) {
  states.set(p.id, { pos: p.pos, yaw: p.yaw, pitch: p.pitch, flags: p.alive ? p.flags & ~16 : p.flags | 16, weapon: p.weapon });
  roster.set(p.id, { name: p.name, team: p.team });
}

camera.position.set(view.eye[0], view.eye[1], view.eye[2]);
camera.rotation.set(0, 0, 0);
camera.rotateY(view.yaw);
camera.rotateX(view.pitch);

const player = { yaw: view.yaw, pitch: view.pitch, vel: [0, 0, 0], onGround: true, adsProgress: 0,
  bobAmount: 0, bobPhase: 0, alive: true, inventory: [view.weapon], slotIndex: 0, reloadingUntil: 0,
  switchingUntil: 0, lastShotAt: 0, parachuting: false, vehicleId: null };
let frames = 0;
const t0 = performance.now();
import { resizeWeaponView } from './weaponView.js';
let lastW = 0, lastH = 0;
function fit() {
  const w = window.innerWidth, h = window.innerHeight;
  if (w === lastW && h === lastH) return;
  lastW = w; lastH = h;
  renderer.setSize(w, h, false);
  camera.aspect = w / h; camera.updateProjectionMatrix();
  resizeWeaponView(weaponView);
}
function frame() {
  const now = performance.now();
  fit();
  syncRemotePlayers(remotes, states, { myId: 'agent', mode: 'ffa', myTeam: null, roster, camera, solids: map.solids, dt: 1 / 60 });
  try { updateWeaponView(weaponView, 1 / 60, now, player, { dx: 0, dy: 0 }); } catch (e) { /* cosmetic only */ }
  renderer.render(world.scene, camera);
  renderWeaponView(weaponView, renderer);
  frames++;
  if (now - t0 > 6000 && frames > 30) document.title = 'READY';
  requestAnimationFrame(frame);
}
frame();
