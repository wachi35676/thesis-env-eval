"""IC10 spent stream sources (read only) and a loader. Unique episodes per body, dedup by (group, episode)."""
import gzip, json, glob
G = "D:/fps-slr/core-games-2026-11-26/irr_chung/"
V = "D:/fps-slr/core-verify-2026-12-01/irr_chung/"
K = "D:/fps-slr/coach-skills-2026-12-08/irr_chung/clean/"  # frozen coach unit corereflex:coach, groups 475404..475409, clean build
# test block 475420..475425, dev it0 (475401..475403), CORE smoke (475400), core-verify (475419), and the clean coach arm of
# the coach skills job (475404..475409, the frozen coach; its coachsk arms are not bodies).
# Excluded: it0proof (repeat of it0, same keys), coach-proof-2026-11-30 (repeat of the test), adapt-smoke-repeat (same key),
# *.stopped-*, *.nocpu-wait-*, *.rewait-*, it0.paused-*, mixes.
SRC = {"coach": [G + "irr_chung-test/coach", G + "dev/iter/it0/coach", G + "adapt-smoke/coach", V + "coach", K + "coach"],
       "reflex_v3": [G + "irr_chung-test/reflex_v3", G + "dev/iter/it0/reflex_v3", V + "reflex_v3"],
       "random": [G + "irr_chung-test/random", G + "adapt-smoke/random"]}


def episodes(arm):
    seen = set()
    for d in SRC[arm]:
        for f in sorted(glob.glob(d + "/streams/*.jsonl.gz")):
            rows = [json.loads(l) for l in gzip.open(f, "rt")]
            meta = rows[0].get("meta", {})
            key = (meta.get("group"), meta.get("episode"))
            if key in seen:
                continue
            seen.add(key)
            yield f, key, [r for r in rows if "obs" in r]
