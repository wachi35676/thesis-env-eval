"""REFILL librequake 2026-12-14 step 2: make the refill patched copy, apply the spec, prove the source, build, record hashes.
Run once. Never overwrites: refuses if the copy folder or the WSL build folder exists.
  1. copy D:/fps-slr/bugs-2026-12/librequake/work8/hook (the frozen hook only copy, read only) to the new folder
     D:/fps-slr/bugs-2026-12/librequake/refill-2026-12-14/patched
  2. patchctl.apply with the refill spec; patchctl.strip_hash (every block stripped equals the hook only copy)
  3. extra proof: the refill copy with ONLY the refill blocks (SUPRF-*, LQ8-RF-*) stripped equals, file by file, the frozen
     patched copy work8/patched (so the frozen blocks are byte for byte the frozen build's)
  4. build (build_tree_rf.sh into /root/ufa-R00045/bugs/rf1214-patched), sha256 of progs.dat
  5. private run copy /root/core-mix-librequake-rf1214/patched/data (as the frozen /root/core-mix-librequake-1208), sha256 again
Writes bugs-work/refill/build-record-2026-12-14.json.
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ufa.bugs import patchctl as P                    # noqa: E402
from ufa.bugs.spec import load_armed_set              # noqa: E402

SPEC = ROOT / "ufa/adapters/librequake/bugs/armed_set-refill-2026-12-14.json"
HOOK = Path("D:/fps-slr/bugs-2026-12/librequake/work8/hook")
FROZEN_PATCHED = Path("D:/fps-slr/bugs-2026-12/librequake/work8/patched")
DST = Path("D:/fps-slr/bugs-2026-12/librequake/refill-2026-12-14/patched")
TOP = "/root/ufa-R00045/bugs/rf1214-patched"
PRIV = "/root/core-mix-librequake-rf1214/patched/data"
OUT = Path(__file__).resolve().parent / "build-record-2026-12-14.json"
RFMARK = re.compile(r"UFA-(BUG|SAB) (SUPRF-\S+|LQ8-RF-\S+) (BEGIN|END)\b")


def sh(cmd):
    p = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", cmd], capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def strip_rf(text):
    out, inside = [], False
    for ln in text.splitlines(keepends=True):
        m = RFMARK.search(ln)
        if m:
            inside = m.group(3) == "BEGIN"
            continue
        if not inside:
            out.append(ln)
    return "".join(out)


def main():
    rec = {"spec": str(SPEC.relative_to(ROOT)).replace("\\", "/"),
           "spec_sha256": hashlib.sha256(SPEC.read_bytes()).hexdigest()}
    if DST.exists():
        raise SystemExit(f"refusing: {DST} exists")
    rc, out, _ = sh(f"test -e {TOP} || test -e {PRIV}; echo $?")
    if out.strip() != "1":
        raise SystemExit("refusing: a WSL build or private folder exists")
    DST.parent.mkdir(parents=True, exist_ok=False)
    shutil.copytree(HOOK, DST)
    aset = load_armed_set(SPEC, catalogue=r"C:\Users\wasif\Documents\GitHub\thesis-bug-study\catalog\bugs-with-sources.csv")
    rec["apply"] = P.apply(aset)
    rec["strip_hash"] = P.strip_hash(aset)
    rows, ok = [], True
    for rel in rec["apply"]["files"]:
        a = (DST / rel).read_bytes().decode("latin-1")
        b = (FROZEN_PATCHED / rel).read_bytes().decode("latin-1")
        s = strip_rf(a)
        rows.append({"file": rel, "refill_stripped_of_rf_sha256": hashlib.sha256(s.encode("latin-1")).hexdigest(),
                     "frozen_patched_sha256": hashlib.sha256(b.encode("latin-1")).hexdigest(), "match": s == b})
        ok &= s == b
    rec["rf_strip_equals_frozen_patched"] = {"files": rows, "pass": ok}
    if not (rec["strip_hash"]["pass"] and ok):
        OUT.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
        raise SystemExit("source proof failed, see " + str(OUT))
    rec["build"] = P.run_build(aset)
    if not rec["build"]["built"]:
        OUT.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
        raise SystemExit("build failed")
    rc, out, err = sh(f"set -e; mkdir -p {PRIV}/id1 {PRIV}/ufabugs; install -m 644 {TOP}/data/ufabugs/progs.dat {PRIV}/ufabugs/progs.dat; "
                      f"ln -sfn /mnt/d/fps-slr/adapters/work/R00045/data/id1/pak0.pak {PRIV}/id1/pak0.pak; "
                      f"ln -sfn /mnt/d/fps-slr/adapters/work/R00045/data/id1/pak1.pak {PRIV}/id1/pak1.pak; "
                      f"sha256sum {TOP}/data/ufabugs/progs.dat {PRIV}/ufabugs/progs.dat")
    rec["wsl_sha256"] = out
    hs = {l.split()[1]: l.split()[0] for l in out.strip().splitlines()}
    win = hashlib.sha256((DST / "lq1/progs.dat").read_bytes()).hexdigest()
    rec["builds"] = {"patched": {"file": f"{TOP}/data/ufabugs/progs.dat", "sha256": hs[f"{TOP}/data/ufabugs/progs.dat"]},
                     "private_run_copy": {"file": f"{PRIV}/ufabugs/progs.dat", "sha256": hs[f"{PRIV}/ufabugs/progs.dat"]},
                     "windows_copy": {"file": str(DST / "lq1/progs.dat"), "sha256": win}}
    rec["builds_equal"] = len({hs[f"{TOP}/data/ufabugs/progs.dat"], hs[f"{PRIV}/ufabugs/progs.dat"], win}) == 1
    OUT.write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    print("strip_hash", rec["strip_hash"]["pass"], "rf_strip_equals_frozen", ok, "built", rec["builds"]["patched"]["sha256"],
          "equal", rec["builds_equal"])


if __name__ == "__main__":
    main()
