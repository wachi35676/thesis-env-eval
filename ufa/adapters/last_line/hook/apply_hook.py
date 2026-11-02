"""Apply or revert the UFA hook on a WORKING COPY of Last Line (uid R49685).

The pristine clone under D:\\fps-slr\\games\\R49685-last-line\\src is only read.
``apply`` copies its ``src/`` tree (the game's TypeScript, no .git, no
node_modules, no dist) to D:\\fps-slr\\adapters\\work\\R49685\\src, adds
``src/ufa/harness.ts`` (hook/ufa_harness.ts) and bundles it with the pristine
tree's own esbuild binary into ``harness.mjs`` (Node ESM, no dependencies: the
harness imports only the game's pure simulation modules, never Babylon or the DOM).

``revert`` deletes the working copy. A manifest with sha256 of the harness source,
the bundle and every game source file is written beside the copy.

    python -m ufa.adapters.last_line.hook.apply_hook apply|revert|status
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRISTINE = Path(r"D:\fps-slr\games\R49685-last-line\src")
WORK = Path(r"D:\fps-slr\adapters\work\R49685")
WORK_SRC = WORK / "src"
BUNDLE = WORK / "harness.mjs"
ESBUILD = PRISTINE / "node_modules" / "@esbuild" / "win32-x64" / "esbuild.exe"
MANIFEST = WORK / "hook_manifest.json"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _tree_sha(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def apply() -> dict:
    harness = (HERE / "ufa_harness.ts").read_bytes()
    want = {"pristine_tree_sha256": _tree_sha(PRISTINE / "src"), "harness_sha256": _sha(harness)}
    if MANIFEST.exists() and BUNDLE.exists():
        m = json.loads(MANIFEST.read_text())
        if all(m.get(k) == v for k, v in want.items()):
            return m
    if WORK_SRC.exists():
        shutil.rmtree(WORK_SRC)
    WORK.mkdir(parents=True, exist_ok=True)
    shutil.copytree(PRISTINE / "src", WORK_SRC)
    (WORK_SRC / "ufa").mkdir(exist_ok=True)
    (WORK_SRC / "ufa" / "harness.ts").write_bytes(harness)
    if not ESBUILD.exists():
        raise RuntimeError(f"esbuild binary not found at {ESBUILD}")
    r = subprocess.run([str(ESBUILD), str(WORK_SRC / "ufa" / "harness.ts"), "--bundle", "--platform=node",
                        "--format=esm", "--target=node22", f"--outfile={BUNDLE}", "--log-level=warning"],
                       capture_output=True, text=True, cwd=str(WORK))
    if r.returncode != 0:
        raise RuntimeError(f"esbuild failed: {r.stderr[:2000]}")
    m = {"pristine": str(PRISTINE), "work": str(WORK_SRC), "bundle": str(BUNDLE),
         **want, "bundle_sha256": _sha(BUNDLE.read_bytes()),
         "work_tree_sha256": _tree_sha(WORK_SRC)}
    MANIFEST.write_text(json.dumps(m, indent=1))
    return m


WEB = WORK / "web"
WEB_DIST = WORK / "web-dist"

RENDER_METHOD = """
  // UFA render hook (working copy only): lets the adapter overwrite the dynamic state of this
  // session with the state its Node run produced, so the game's own renderer draws it.
  public ufaApply(snap: any): void {
    const st = this.simulation.state;
    st.phase = "combat";
    st.elapsedSeconds = snap.sim_t + 1e-6;
    const setActor = (a: ActorState, o: any, isPlayer: boolean) => {
      a.position = { x: o.p[0], y: o.p[1], z: o.p[2] };
      a.yaw = o.yaw; a.pitch = o.pitch ?? 0;
      a.health = o.hp; a.armor = o.ar ?? 0; a.alive = o.alive; a.deployment = o.dep;
      a.velocity = { x: 0, y: 0, z: 0 };
      const w = o.w;
      a.inventory.weaponSlots = [w ? createWeaponState(w) : null, null];
      a.inventory.activeWeaponSlot = 0;
      void isPlayer;
    };
    const me = snap.me;
    setActor(st.actors[PLAYER_ID], { p: me.p, yaw: me.yaw, pitch: me.pitch, hp: me.hp, ar: me.ar, alive: me.alive,
      dep: me.dep, w: me.weapon }, true);
    for (const o of snap.actors) { const a = st.actors[o.id]; if (a) setActor(a, o, false); }
    const z = snap.extra.safe_zone;
    st.safeZone.center = { x: z.cx, y: 0, z: z.cz }; st.safeZone.radius = z.r;
    this.syncVisuals();
  }
"""


def build_web() -> dict:
    """Working-copy game with the render hook, built with the pristine tree's own vite (read only)."""
    apply()
    marker = WEB / ".ufa_built"
    sig = _sha((HERE / "apply_hook.py").read_bytes() + (HERE / "ufa_harness.ts").read_bytes())
    if marker.exists() and marker.read_text() == sig and (WEB_DIST / "index.html").exists():
        return {"web_dist": str(WEB_DIST), "cached": True}
    if WEB.exists():
        subprocess.run(["cmd", "/c", "rmdir", str(WEB / "node_modules")], capture_output=True)
        shutil.rmtree(WEB, ignore_errors=True)
    WEB.mkdir(parents=True)
    shutil.copytree(WORK_SRC, WEB / "src", ignore=shutil.ignore_patterns("ufa"))
    shutil.copytree(PRISTINE / "public", WEB / "public")
    for f in ("index.html", "vite.config.ts", "tsconfig.json", "package.json"):
        shutil.copy2(PRISTINE / f, WEB / f)
    # node_modules: a directory junction to the pristine tree's modules (read only use)
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(WEB / "node_modules"), str(PRISTINE / "node_modules")],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"junction failed: {r.stdout} {r.stderr}")
    f = WEB / "src" / "app" / "BattleRoyaleSession.ts"
    t = f.read_text(encoding="utf8")
    a1 = "const state = createBattleRoyaleState(PLAYER_ID, undefined, Math.random, {"
    a2 = "    this.processEvents();\n    this.syncVisuals();\n    this.resumeInput();\n  }\n"
    a3 = "  public update(frameSeconds: number, fps: number): void {"
    for a in (a1, a2, a3):
        if t.count(a) != 1:
            raise RuntimeError(f"anchor not found once: {a!r}")
    t = t.replace(a1, "const state = createBattleRoyaleState(PLAYER_ID, undefined, (window as any).__ufaRandom ?? Math.random, {")
    t = t.replace(a2, "    this.processEvents();\n    this.syncVisuals();\n    this.resumeInput();\n    (window as any).__ufaSession = this;\n  }\n")
    t = t.replace(a3, RENDER_METHOD + "\n" + a3)
    t = t.replace("import {\n  getActiveWeapon,", "import {\n  createWeaponState,\n  getActiveWeapon,", 1)
    f.write_text(t, encoding="utf8")
    node = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"
    r = subprocess.run([node, str(WEB / "node_modules" / "vite" / "bin" / "vite.js"), "build",
                        "--outDir", str(WEB_DIST), "--emptyOutDir", "--logLevel", "warn"],
                       capture_output=True, text=True, cwd=str(WEB))
    if r.returncode != 0:
        raise RuntimeError(f"vite build failed: {(r.stdout + r.stderr)[-3000:]}")
    marker.write_text(sig)
    return {"web_dist": str(WEB_DIST), "cached": False}


def revert() -> None:
    if WEB.exists():
        subprocess.run(["cmd", "/c", "rmdir", str(WEB / "node_modules")], capture_output=True)
        shutil.rmtree(WEB, ignore_errors=True)
    if WEB_DIST.exists():
        shutil.rmtree(WEB_DIST, ignore_errors=True)
    if WORK_SRC.exists():
        shutil.rmtree(WORK_SRC)
    for p in (BUNDLE, MANIFEST):
        if p.exists():
            p.unlink()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "apply":
        print(json.dumps(apply(), indent=1))
    elif cmd == "build_web":
        print(json.dumps(build_web(), indent=1))
    elif cmd == "revert":
        revert()
        print("reverted")
    else:
        print(MANIFEST.read_text() if MANIFEST.exists() else "not applied")
