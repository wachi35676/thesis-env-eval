// Programmable replacement for client/src/input.js (keyboard, mouse, pointer lock).
// Exposes exactly the names client/src/localPlayer.js imports; the hook writes
// `ctl` once per physics substep from the canonical action.

export const ctl = {
  ax: 0, az: 0,            // move axes: x right, z forward (as input.js moveAxes)
  lookDx: 0, lookDy: 0,    // radians to apply this substep (yaw -= dx, pitch -= dy)
  sprint: false, crouch: false, firing: false, jump: false,
  pressed: new Set(),
};

export const input = {
  forward: false, back: false, left: false, right: false,
  jump: false, sprint: false, crouch: false, reload: false, use: false,
  firing: false, adsHeld: false, adsLatched: false,
  get ads() { return this.adsHeld || this.adsLatched; },
  pressed: ctl.pressed,
  mouseDx: 0, mouseDy: 0, locked: true,
  weaponSlot: 0, weaponCycle: 0,
};

export function moveAxes() { return { x: ctl.ax, z: ctl.az }; }
export function consumeLook() {
  const out = { dx: ctl.lookDx, dy: ctl.lookDy };
  ctl.lookDx = 0; ctl.lookDy = 0;
  return out;
}
export function consumePressed(name) {
  if (ctl.pressed.has(name)) { ctl.pressed.delete(name); return true; }
  return false;
}
export function sprintHeld() { return ctl.sprint; }
export function crouchHeld() { return ctl.crouch; }
export function firingHeld() { return ctl.firing; }
export function jumpHeld() { return ctl.jump; }
