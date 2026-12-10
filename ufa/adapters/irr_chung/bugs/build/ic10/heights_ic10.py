"""IC10 height check (2026-12-10, after L10): for every stream, compare the monster heights at step 0 with the save's own
canonical values (the heights every healthy leg reads at the reset row). A stream whose step 0 heights are all 0 read the
monster height array at a wrong address (hook find_arrays, g_arr[1] = mzz - 0x60). usage: heights_ic10.py <out json> [roots...]
(no roots: every run under D:/fps-slr/bugs-2026-12/irr_chung/ic10/runs plus every spent unique episode of streams.SRC)"""
import glob, gzip, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
CANON = [1701.98, 161.33, 1804.68, 166.15, 1694.81, 106.16, 121.04, 38.61, 148.7, 690.6, 1309.08, 511.24, 1255.75, 497.39,
         822.9, 368.75, 163.77, 1385.73, 819.32, 233.56]


def first_obs(f):
    op = gzip.open if str(f).endswith(".gz") else open
    with op(f, "rt") as fh:
        for l in fh:
            if '"obs"' in l[:40] or '"actors"' in l:
                r = json.loads(l)
                o = r.get("obs", r)
                if "actors" in o:
                    return o
    return None


def classify(o):
    if o is None or not o.get("actors"):
        return "no_actors"
    h = [a["pos"][2] for a in sorted(o["actors"], key=lambda a: a["id"])]
    if all(abs(x) < 1e-9 for x in h):
        return "zero"
    if all(abs(a - b) < 0.006 for a, b in zip(h, CANON)):
        return "canon"
    return "other"


def main():
    out = sys.argv[1]
    files = []
    roots = sys.argv[2:]
    if not roots:
        files += glob.glob("D:/fps-slr/bugs-2026-12/irr_chung/ic10/runs/*/*/streams/*.gz")
        import streams as S
        for p in S.unique_spent() if hasattr(S, "unique_spent") else []:
            files.append(str(p))
    else:
        for r in roots:
            files += glob.glob(r.rstrip("/") + "/*/streams/*.gz")
    res, per = {}, {}
    for f in sorted(files):
        c = classify(first_obs(f))
        res[f] = c
        run = Path(f).parts[-4] if "/runs/" in f.replace("\\", "/") else "spent"
        per.setdefault(run, {}).setdefault(c, 0)
        per[run][c] += 1
    json.dump({"per_run": per, "files": res}, open(out, "w"), indent=1)
    print(json.dumps(per))


if __name__ == "__main__":
    main()
