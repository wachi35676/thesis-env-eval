"""TH10 build: the patched served folder <OUT>/dist = the CORE clean pin dist (D:\\fps-slr\\adapters\\work\\R00162\\src\\dist,
tree 115632cf, read only) with main.js carrying the TH10 guarded blocks: th10_block.js prepended, and the render loop call site
runRenderLoop(()=>{this.scene.render()}) wrapped by two one line blocks. index.html is a byte copy. Then: strip hash (remove every
UFA-BUG TH10 span; the result must equal the clean main.js byte for byte), node --check, and tree hashes with the frozen main tree
run.py _tree_sha. usage: prepare10.py OUT_ROOT EVIDENCE.json"""
import hashlib, json, re, shutil, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, r"D:\wt\core-reflex")
from core_reflex.run import _tree_sha

CLEAN = Path(r"D:\fps-slr\adapters\work\R00162\src\dist")
HERE = Path(__file__).resolve().parent
ANCHOR = "runRenderLoop(()=>{this.scene.render()})"
B, E = "/*UFA-BUG TH10 BEGIN*/", "/*UFA-BUG TH10 END*/"
NEW = ("runRenderLoop(()=>{" + B + "window.__th10&&window.__th10.pre(this);" + E + "this.scene.render()"
       + B + ";window.__th10&&window.__th10.post(this)" + E + "})")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def build():
    js = (CLEAN / "main.js").read_bytes().decode("utf-8")      # bytes: the bundle has CRLF line ends, keep them
    if js.count(ANCHOR) != 1:
        raise SystemExit(f"anchor count {js.count(ANCHOR)}")
    block = (HERE / "th10_block.js").read_text(encoding="utf-8").replace("\r\n", "\n")
    block = block.rstrip("\n")
    if not (block.startswith(B) and block.endswith(E)):
        raise SystemExit("block markers")
    # the head block keeps its newline INSIDE the span so that removing the span gives the clean bytes
    head = block[: -len(E)] + "\n" + E
    return head + js.replace(ANCHOR, NEW, 1)


def strip(text):
    return re.sub(re.escape(B) + r".*?" + re.escape(E), "", text, flags=re.S)


if __name__ == "__main__":
    out = Path(sys.argv[1]) / "dist"
    out.mkdir(parents=True, exist_ok=True)
    pj = build()
    (out / "main.js").write_bytes(pj.encode("utf-8"))
    shutil.copyfile(CLEAN / "index.html", out / "index.html")
    clean = (CLEAN / "main.js").read_bytes()
    stripped = strip(pj).encode("utf-8")
    chk = subprocess.run(["node", "--check", str(out / "main.js")], capture_output=True, text=True)
    rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "clean_dist": str(CLEAN), "clean_tree": _tree_sha(CLEAN),
           "patched_dist": str(out), "patched_tree": _tree_sha(out), "patched_main_js": sha(pj.encode("utf-8")),
           "clean_main_js": sha(clean), "stripped_main_js": sha(stripped), "strip_equals_clean": stripped == clean,
           "index_html_equal": (out / "index.html").read_bytes() == (CLEAN / "index.html").read_bytes(),
           "spans": len(re.findall(re.escape(B), pj)), "node_check_rc": chk.returncode, "node_check_err": chk.stderr[-400:],
           "block_sha256": sha((HERE / "th10_block.js").read_bytes())}
    Path(sys.argv[2]).write_text(json.dumps(rec, indent=1))
    print(json.dumps(rec, indent=1))
    if not (rec["strip_equals_clean"] and rec["index_html_equal"] and chk.returncode == 0):
        raise SystemExit("PREPARE FAILED")
