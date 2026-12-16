"""THRF build (theasis refill, 2026-12-15): the refill served folder <OUT>/dist = the FROZEN TH10 patched dist
(D:/fps-slr/bugs-2026-12/theasis/th10/b10/patched/dist, tree 985be159, read only) with ONE span added to main.js: the THRF block
(bugs-work/refill/thrf_block.js, LF) inserted right after the frozen TH10 head block's end marker and before the game bundle.
index.html is a byte copy. Checks, all required:
  - the three verbatim copies inside thrf_block.js (tracker, aimCentre with GUI_PLANES, snap) equal the frozen TH10 block's text;
  - strip THRF: removing the THRF span gives the frozen patched main.js byte for byte (a17187969...);
  - strip all: removing every TH10 and THRF span gives the CORE clean pin main.js byte for byte;
  - node --check on the refill main.js; tree hashes (the drivers' plain tree form) of the src roots (the folder holding dist/), as the frozen spec records them (the clean pin as its dist tree, the spec's hook_only form).
usage: prepare_rf.py OUT_ROOT EVIDENCE.json   (OUT_ROOT must not exist yet: an existing build is never overwritten)"""
import hashlib, json, re, shutil, subprocess, sys, time
from pathlib import Path

FROZEN = Path(r"D:\fps-slr\bugs-2026-12\theasis\th10\b10\patched\dist")
CLEAN = Path(r"D:\fps-slr\adapters\work\R00162\src\dist")
FROZEN_MAIN_SHA = "a17187969dbb554c7c2adea88f762eee3f41568e3f3ac18732617ce11bebeee0"
FROZEN_TREE_SHA = "985be159f1b407c4560ffdd3ce57326d89495c8e8600b86186f2c815540b328a"
CLEAN_TREE_SHA = "115632cf7939e6f5146d694f615cf39b1274dfdf419584f8751dbfef39c77e2a"
HERE = Path(__file__).resolve().parent
ANCHOR = "/*UFA-BUG TH10 END*/!function(e){var t={};"
RB, RE = "/*UFA-BUG THRF BEGIN*/", "/*UFA-BUG THRF END*/"
TB, TE = "/*UFA-BUG TH10 BEGIN*/", "/*UFA-BUG TH10 END*/"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def plain_tree_sha(root: Path) -> str:
    """the drivers' tree hash (mix_thm8_rl_run.plain_tree_sha): sorted relative path, NUL, file sha256"""
    h = hashlib.sha256()
    for f in sorted(x for x in root.rglob("*") if x.is_file()):
        h.update(f.relative_to(root).as_posix().encode("utf-8") + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def strip(text, b, e):
    return re.sub(re.escape(b) + r".*?" + re.escape(e), "", text, flags=re.S)


def verbatim_ok(block):
    fz = (HERE.parent / "th10" / "th10_block.js").read_text(encoding="utf-8").replace("\r\n", "\n")
    def cut(s, a, b, inc=True):
        i = s.index(a); j = s.index(b, i)
        return s[i if inc else i + len(a):j]
    return {"tracker": cut(fz, "/*TH10-TRACK BEGIN*/", "/*TH10-TRACK END*/", False) == cut(block, "/*THRF-TRACK BEGIN*/", "/*THRF-TRACK END*/", False),
            "aimCentre": cut(fz, "var GUI_PLANES = ", "var tracker = new Tracker()") in block,
            "snap": cut(fz, "function snap(g) {", "window.__th10 = {") in block}


if __name__ == "__main__":
    root = Path(sys.argv[1])
    if root.exists():
        raise SystemExit(f"refused: {root} exists (a build is never overwritten)")
    fz_main = (FROZEN / "main.js").read_bytes()
    assert sha(fz_main) == FROZEN_MAIN_SHA and plain_tree_sha(FROZEN.parent) == FROZEN_TREE_SHA
    fz_txt = fz_main.decode("utf-8")
    if fz_txt.count(ANCHOR) != 1:
        raise SystemExit(f"anchor count {fz_txt.count(ANCHOR)}")
    block = (HERE / "thrf_block.js").read_text(encoding="utf-8").replace("\r\n", "\n").rstrip("\n")
    if not (block.startswith(RB) and block.endswith(RE)):
        raise SystemExit("block markers")
    vb = verbatim_ok(block)
    if not all(vb.values()):
        raise SystemExit(f"verbatim copies differ from the frozen TH10 block: {vb}")
    pos = fz_txt.index(ANCHOR) + len(TE)
    new = fz_txt[:pos] + block + fz_txt[pos:]
    out = root / "dist"
    out.mkdir(parents=True)
    (out / "main.js").write_bytes(new.encode("utf-8"))
    shutil.copyfile(FROZEN / "index.html", out / "index.html")
    clean = (CLEAN / "main.js").read_bytes()
    s_rf = strip(new, RB, RE).encode("utf-8")
    s_all = strip(strip(new, RB, RE), TB, TE).encode("utf-8")
    chk = subprocess.run(["node", "--check", str(out / "main.js")], capture_output=True, text=True)
    rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "frozen_dist": str(FROZEN), "clean_dist": str(CLEAN),
           "refill_dist": str(out), "refill_tree": plain_tree_sha(root), "refill_dist_tree": plain_tree_sha(out),
           "frozen_patched_tree": plain_tree_sha(FROZEN.parent), "clean_tree": plain_tree_sha(CLEAN), "refill_main_js": sha(new.encode("utf-8")), "frozen_main_js": sha(fz_main),
           "clean_main_js": sha(clean), "strip_thrf_equals_frozen_patched": s_rf == fz_main, "strip_all_equals_clean": s_all == clean,
           "index_html_equal": (out / "index.html").read_bytes() == (FROZEN / "index.html").read_bytes(),
           "thrf_spans": new.count(RB), "th10_spans": new.count(TB), "verbatim": vb, "node_check_rc": chk.returncode,
           "node_check_err": chk.stderr[-400:], "block_sha256": sha((HERE / "thrf_block.js").read_bytes())}
    rec["pass"] = bool(rec["strip_thrf_equals_frozen_patched"] and rec["strip_all_equals_clean"] and rec["index_html_equal"]
                       and chk.returncode == 0 and rec["thrf_spans"] == 1 and rec["th10_spans"] == 3
                       and rec["frozen_patched_tree"] == FROZEN_TREE_SHA and rec["clean_tree"] == CLEAN_TREE_SHA)
    Path(sys.argv[2]).write_text(json.dumps(rec, indent=1))
    print(json.dumps(rec, indent=1))
    if not rec["pass"]:
        raise SystemExit("PREPARE FAILED")
