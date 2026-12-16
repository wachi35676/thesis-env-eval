"""Round 16 (more bugs, label rule of 2026-12-07), written 2026-12-07 from the game source (hook tree src/game) and the CORE DEV
streams it0 and it1 only. No fresh block of this round has run when this file is committed.

What it builds: armed_set-2026-12-07-r16.json for a NEW tree trees/patched16. The spec keeps ONLY the causes this round may arm:
30 carried or recovered old ids (patches unchanged, byte for byte from r15) and 22 new ids. Every other r15 cause is left out of the
build (listed with its new label in the results file; A labelled ones and spares are not armed in any r16 run).

Channels (each cause owns its own field, decoded wrap tolerant where new):
* RE_KILW smg frag bits owned by kept old ids: 1 2 4 32 128 256 512 1024 2048 4096 16384(any) 65536 131072(any) 524288 4194304
  16777216(any) 33554432. New smg bits: 8 16 64 8192 32768 262144 1048576 2097152 8388608. Rifle new bits: 32 64.
* RE_PTSW points k = round(d/65536) bits owned by kept old ids: 1 2 16 64 256. New points use RE_PTSX on V = (d + 8) mod 2**32:
  2 bit fields at bits 6 8 10 12 and 18 (k bits 4 and 8), single bits 14, 21, 23, 26, 27. The low fields and bit 14 sum to at
  most 32704 plus a clean change of at most 31, so k of RE_PTSW stays 0 for them (clean d on DEV is -3 to +5; kill bonuses vars.h
  605-622 about 11 per kill). 2^25 is left free because two RE-KIL-361 acts in one step (2 x 2^24) land there (audit D-P1-3).
* Every new patch acts at most once per control step per client (ufa_m_once, keyed on the hook's ufa_step_index), so a field holds
  at most two acts when a server step and a stream step straddle.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUGS = ROOT / "ufa" / "adapters" / "red_eclipse" / "bugs"
TREE = "trees/patched16"
src = json.load(open(BUGS / "armed_set-2026-12-07-r15.json", encoding="utf-8"))
spec = json.loads(json.dumps(src))
for k in ("patched", "sabotage"):
    spec["copies"][k] = f"D:/fps-slr/bugs-2026-12/red_eclipse/{TREE}/game/src"
    spec["launch"]["builds"][k] = {"game_dir": f"/mnt/d/fps-slr/bugs-2026-12/red_eclipse/{TREE}/game",
                                   "home_dir": f"/mnt/d/fps-slr/bugs-2026-12/red_eclipse/{TREE}/home"}
OLD = {"R": ["RE-KIL-32", "RE-KIL-91", "RE-KIL-102", "RE-KIL-88", "RE-KIL-131", "RE-KIL-132"],
       "P": ["RE-AMM-161", "RE-AMM-162", "RE-AMM-165", "RE-AMM-167", "RE-KIL-171", "RE-KIL-173", "RE-KIL-271", "RE-KIL-211",
             "RE-KIL-243", "RE-KIL-182", "RE-KIL-349", "RE-KIL-61", "RE-KIL-136"],
       "RP": ["RE-KIL-184", "RE-KIL-329", "RE-KIL-330", "RE-KIL-181", "RE-KIL-361", "RE-KIL-364", "RE-KIL-253", "RE-KIL-134",
              "RE-KIL-135", "RE-KIL-137", "RE-KIL-147"]}
old = {c["id"]: c for c in src["causes"]}
keep = []
for lab, ids in OLD.items():
    for i in ids:
        c = json.loads(json.dumps(old[i]))
        c["class_old"] = c.get("class")
        c["class"] = lab
        keep.append(c)

# Label audit 2026-12-07 P0 (bugs-work/more/label-audit-r16.md): six carried speed gates used the generic 3D step displacement speed,
# which a standing jump passes while the patch reads the horizontal speed at the last shot. FIX (allowed, ruling 2026-12-06, re proven
# on the fresh block of this round): the gate now reads the agent's horizontal velocity at the step before and the kill step through
# RE_KILX min_hspeed; thresholds and patches are unchanged (patch margins 4 m/s or more: 91 8 m/s, 131 6, 132 7, 134 2, 253 6.5, 330 4).
FIXED = {
    "RE-KIL-91": {"type": "chain", "same_life": True, "strict": True, "links": [{"type": "DMG", "weapons": ["smg"]}, {"type": "RE_KILX", "weapons": ["smg"], "min_hspeed": 12}]},
    "RE-KIL-131": {"type": "RE_KILX", "weapons": ["smg"], "max_dist": 16, "min_hspeed": 10},
    "RE-KIL-132": {"type": "RE_KILX", "weapons": ["smg"], "max_dist": 20, "min_hspeed": 11},
    "RE-KIL-134": {"type": "chain", "same_life": True, "strict": True, "links": [{"type": "RE_SWITCH", "weapon": "rifle"}, {"type": "RE_KILX", "weapons": ["rifle"], "min_hspeed": 6}]},
    # RP gates must be chains (validator, Addendum M): the rifle kills write their enforced switch link explicitly (Q3); narrower.
    "RE-KIL-135": {"type": "chain", "same_life": True, "strict": True, "links": [{"type": "RE_SWITCH", "weapon": "rifle"}, {"type": "RE_KILX", "weapons": ["rifle"], "min_dist": 15}]},
    "RE-KIL-137": {"type": "chain", "same_life": True, "strict": True, "links": [{"type": "RE_SWITCH", "weapon": "rifle"}, {"type": "RE_KILX", "weapons": ["rifle"], "max_dist": 20}]},
    "RE-KIL-253": {"type": "chain", "same_life": True, "strict": True, "links": [{"type": "RE_AMMT", "weapons": ["smg"]}, {"type": "RE_KILX", "weapons": ["smg"], "min_hspeed": 10}]},
    "RE-KIL-330": {"type": "chain", "same_life": True, "strict": True, "links": [{"type": "DMG", "weapons": ["smg"], "min_count": 10, "same_life": True}, {"type": "RE_AMMT", "weapons": ["smg"]}, {"type": "RE_KILX", "weapons": ["smg"], "max_dist": 14, "min_hspeed": 8}]},
}
for c in keep:
    if c["id"] in FIXED:
        c["gate_r15"] = c["gate"]
        c["gate"] = FIXED[c["id"]]
        c["fix"] = ("gate written as a switch then kill chain (validator: RP gates are chains); patch unchanged" if c["id"] in ("RE-KIL-135", "RE-KIL-137")
                    else "gate speed made horizontal (label audit P0, 2026-12-07); patch unchanged")

def chain(*l): return {"type": "chain", "same_life": True, "strict": True, "links": list(l)}
KX = lambda **k: dict({"type": "RE_KILX", "weapons": ["smg"]}, **k)
HX = lambda **k: dict({"type": "RE_HITX", "weapons": ["smg"]}, **k)
TR = lambda w, n=1: {"type": "RE_TRELOAD", "weapons": [w], "nth": n}
SW = lambda w, **k: dict({"type": "RE_SWITCH", "weapon": w}, **k)

CV = "v->clientnum >= 0 && v->clientnum < 256"
CM = "m->clientnum >= 0 && m->clientnum < 256"
CI = "ci->clientnum >= 0 && ci->clientnum < 256"
V, I = "v->clientnum", "ci->clientnum"
REACT = f"ufa_m_hp[{V}] >= 0 && (gamemillis - ufa_m_hp[{V}]) <= 2500"
SPD = lambda u: f"vec(v->vel.x + v->falling.x, v->vel.y + v->falling.y, 0).magnitude() >= {u}.f"
KILL_AT = "                v->frags++;"
HIT_AT = "        if(smode) smode->dodamage(m, v, realdamage, hurt, weap, realflags, material, hitpush, hitvel, dist);"
REL_AT = '        sendf(-1, 1, "ri6x", N_RELOAD, ci->clientnum, weap, ci->weapload[weap][W_A_CLIP], ci->weapammo[weap][W_A_CLIP], ci->weapammo[weap][W_A_STORE], ci->clientnum);'
SHOT_AT = "        takeammo(ci, weap, sub);"
SW_AT = '        sendf(-1, 1, "ri3x", N_WEAPSELECT, ci->clientnum, weap, ci->clientnum);'
REG_AT = "                                ci->lastregenamt = eff;"
CAT = {"kill": dict(old["RE-KIL-14"]["catalogue"]), "pts": dict(old["RE-KIL-01"]["catalogue"])}

new = []
slot = [0]
def add(cid, lab, tier, title, gate, site, cond, eff, oracle, citations):
    k = slot[0]; slot[0] += 1
    if site == "kill":
        at, where, who, cn = KILL_AT, "after", "v", CV
        pre = f'                if(ufa_bug("{cid}") && v->actortype == A_PLAYER && {cn} && {cond} && ufa_m_once({k}, {V}))'
    elif site == "hit":
        at, where = HIT_AT, "before"
        pre = f'        if(ufa_bug("{cid}") && v->actortype == A_PLAYER && m != v && realdamage > 0 && {CV} && {CM} && {cond} && ufa_m_once({k}, {V}))'
    elif site == "regen":
        at, where = REG_AT, "after"
        pre = f'                                if(ufa_bug("{cid}") && ci->actortype == A_PLAYER && eff > 0 && {CI} && {cond} && ufa_m_once({k}, {I}))'
    else:
        at, where = {"reload": REL_AT, "shot": SHOT_AT, "switch": SW_AT}[site], "after"
        pre = f'        if(ufa_bug("{cid}") && ci->actortype == A_PLAYER && {CI} && {cond} && ufa_m_once({k}, {I}))'
    who = "ci" if site in ("regen", "reload", "shot", "switch") else "v"
    if eff[0] == "frags":
        n = eff[1]
        body = f" {{ {who}->frags += {n}; {who}->totalfrags += {n}; {who}->localtotalfrags += {n}; }}"
    else:
        body = f" givepoints({who}, {eff[1]}, true, false);"
    new.append({"id": cid, "archetype": {"HIT": "KIL", "SWI": "KIL", "REG": "KIL"}.get(cid.split("-")[1], cid.split("-")[1]), "class": lab, "tier": tier, "title": title,
                "catalogue": CAT["kill" if eff[0] == "frags" else "pts"], "gate": gate, "oracle": oracle,
                "citations": citations, "once_slot": k,
                "patch": [{"file": "game/server.cpp", "anchor": at, "where": where, "block": pre + body}]})

KW = lambda w, bit: {"type": "RE_KILW", "weapons": [w], "dir": "over", "bit": bit, "of": {"type": "KIL"}}
PX = lambda sh, wd=1: {"type": "RE_PTSX", "shift": sh, "width": wd}
C_KILL = "kill credit server.cpp 4399-4403; agent spawns holding the smg (spawn weapon smg, weapons.h loadout)"
C_HEAD = "head flag HIT_HEAD weapons.h 98, carried in the kill flags realflags server.cpp 4392"
C_PAIN = "hostile damage sets m->lastpain server.cpp 4282; FFA so every other client is hostile"
C_SW = "weapon switch switchevent::process server.cpp 4845-4865 (rifle and pistol are owned from spawn, the smg is held)"
C_TR = "reload of an emptied magazine reloadevent::process server.cpp 4934-4953 needs the clip below capacity (game.h 867) and a store"
C_DRY = "store drains only through reloads server.cpp 4951; the shot takes the clip server.cpp 760, 4817"
C_REG = "regeneration after regendelay server.cpp 5240-5267, reset by pain server.cpp 4281"

# R (one event, reflex conditions)
add("RE-KIL-401", "R", "S", "an smg head kill by the agent is credited an extra 8 frags", KX(head=True), "kill",
    "weap == W_SMG && (realflags&HIT(HEAD))", ("frags", 8), KW("smg", 8), [C_KILL, C_HEAD])
add("RE-KIL-402", "R", "C", "an smg head kill made at 6 m/s or faster is credited an extra 16 frags", KX(head=True, min_hspeed=6), "kill",
    f"weap == W_SMG && (realflags&HIT(HEAD)) && {SPD(16)}", ("frags", 16), KW("smg", 16), [C_KILL, C_HEAD])
add("RE-KIL-403", "R", "S", "an smg kill within 2 s of taking hostile damage is credited an extra 64 frags", KX(react_s=2.0), "kill",
    f"weap == W_SMG && {REACT}", ("frags", 64), KW("smg", 64), [C_KILL, C_PAIN])
add("RE-KIL-404", "R", "C", "an smg kill from 12 m or closer within 2 s of taking hostile damage is credited an extra 8192 frags",
    KX(react_s=2.0, max_dist=12), "kill", f"weap == W_SMG && {REACT} && v->o.dist(m->o) < 128.f", ("frags", 8192), KW("smg", 8192), [C_KILL, C_PAIN])
add("RE-KIL-405", "R", "C", "an smg kill at 8 m/s or faster within 2 s of taking hostile damage awards 2^26 extra points",
    KX(react_s=2.0, min_hspeed=8), "kill", f"weap == W_SMG && {REACT} && {SPD(32)}", ("pts", "(1<<26)"), PX(26), [C_KILL, C_PAIN])
add("RE-KIL-406", "R", "S", "an smg kill made while airborne (vertical speed 3 m/s or more) is credited an extra 32768 frags",
    KX(min_abs_vz=3), "kill", "weap == W_SMG && fabs(v->vel.z + v->falling.z) >= 16.f", ("frags", 32768), KW("smg", 32768),
    [C_KILL, "server copy of the client velocity and falling server.cpp 6237-6238"])
add("RE-KIL-408", "R", "S", "a second smg kill within 3 s in the same life is credited an extra 262144 frags",
    KX(min_count=2, window_s=3.0, same_life=True), "kill", f"weap == W_SMG && ufa_re_last_sk[{V}] >= 0 && (gamemillis - ufa_re_last_sk[{V}]) <= 3500",
    ("frags", 262144), KW("smg", 262144), [C_KILL])
add("RE-HIT-412", "R", "S", "the sixth smg hit step within 1 s awards 64 extra points", HX(min_count=6, window_s=1.0), "hit",
    f"weap == W_SMG && ufa_m_ring6(ufa_m_hr[{V}], gamemillis, 1500)", ("pts", 64), PX(6, 2), ["hit damage server.cpp 4278-4283"])
add("RE-HIT-413", "R", "C", "the sixth smg hit step from 20 m or farther within 1 s awards 256 extra points",
    HX(min_count=6, window_s=1.0, min_dist=20), "hit", f"weap == W_SMG && v->o.dist(m->o) >= 128.f && ufa_m_ring6(ufa_m_fr[{V}], gamemillis, 1500)",
    ("pts", 256), PX(8, 2), ["hit damage server.cpp 4278-4283"])
add("RE-HIT-416", "R", "C", "an smg hit from 20 m or farther within 0.3 s after that target damaged the agent awards 1024 extra points",
    HX(react_s=0.3, same_attacker=True, min_dist=20), "hit",
    f"weap == W_SMG && v->o.dist(m->o) >= 128.f && ufa_m_pa[{V}][m->clientnum] >= 0 && (gamemillis - ufa_m_pa[{V}][m->clientnum]) <= 800",
    ("pts", 1024), PX(10, 2), ["hit damage server.cpp 4278-4283", C_PAIN])
# P (game enforced chains, no reflex step)
add("RE-AMM-441", "P", "C", "the shot that runs the smg dry (magazine and store both empty) awards 2^21 extra points", {"type": "RE_DRY"}, "shot",
    "weap == W_SMG && ci->weapammo[W_SMG][W_A_CLIP] == 0 && ci->weapammo[W_SMG][W_A_STORE] == 0", ("pts", "(1<<21)"), PX(21), [C_DRY, C_TR])
add("RE-SWI-443", "P", "C", "after the smg runs dry in this life, switching to the pistol awards 2^23 extra points",
    chain({"type": "RE_DRY"}, SW("pistol", no_pickup=True)), "switch", f"weap == W_PISTOL && ufa_m_dry[{I}]", ("pts", "(1<<23)"), PX(23), [C_DRY, C_TR, C_SW])
add("RE-AMM-444", "P", "C", "after a rifle hit in this life, reloading the emptied rifle awards 2^27 extra points",
    chain(SW("rifle"), HX(weapons=["rifle"]), TR("rifle")), "reload", "weap == W_RIFLE && oldammo == 0 && ammoadd > 0 && ufa_m_rh[ci->clientnum] >= 1",
    ("pts", "(1<<27)"), PX(27), [C_SW, C_TR])
add("RE-REG-446", "P", "S", "after 5 smg hits in this life, each regeneration tick awards 16384 extra points",
    chain(HX(min_count=5, same_life=True), {"type": "RE_REGEN"}), "regen", f"ufa_re_shits[{I}] >= 5", ("pts", 16384), PX(14), [C_REG])
add("RE-KIL-447", "P", "C", "after reloading the emptied rifle in this life, a rifle kill is credited an extra 64 frags",
    chain(SW("rifle"), TR("rifle"), KX(weapons=["rifle"])), "kill", f"weap == W_RIFLE && ufa_m_rrel[{V}] >= 1", ("frags", 64), KW("rifle", 64), [C_SW, C_TR, C_KILL])
add("RE-KIL-448", "P", "C", "after two reloads of the emptied smg in this life, an smg kill is credited an extra 8388608 frags",
    chain(TR("smg", 1), TR("smg", 2), KX()), "kill", f"weap == W_SMG && ufa_re_srn[{V}] >= 2", ("frags", 8388608), KW("smg", 8388608), [C_TR, C_KILL])
# RP (game enforced prefix, reflex last step)
add("RE-KIL-422", "RP", "S", "a rifle kill within 2 s of taking hostile damage is credited an extra 32 frags",
    chain(SW("rifle"), KX(weapons=["rifle"], react_s=2.0)), "kill", f"weap == W_RIFLE && {REACT}", ("frags", 32), KW("rifle", 32), [C_SW, C_KILL, C_PAIN])
add("RE-KIL-425", "RP", "C", "after reloading the emptied smg in this life, an smg head kill is credited an extra 1048576 frags",
    chain(TR("smg"), KX(head=True)), "kill", f"weap == W_SMG && ufa_re_srel[{V}] && (realflags&HIT(HEAD))", ("frags", 1048576), KW("smg", 1048576), [C_TR, C_HEAD])
add("RE-KIL-426", "RP", "C", "after reloading the emptied smg in this life, an smg kill within 2 s of taking hostile damage is credited an extra 2097152 frags",
    chain(TR("smg"), KX(react_s=2.0)), "kill", f"weap == W_SMG && ufa_re_srel[{V}] && {REACT}", ("frags", 2097152), KW("smg", 2097152), [C_TR, C_PAIN])
add("RE-HIT-430", "RP", "C", "after reloading the emptied smg in this life, the sixth smg hit step within 1 s awards 4096 extra points",
    chain(TR("smg"), HX(min_count=6, window_s=1.0)), "hit", f"weap == W_SMG && ufa_re_srel[{V}] && ufa_m_ring6(ufa_m_hr[{V}], gamemillis, 1500)",
    ("pts", 4096), PX(12, 2), [C_TR, "hit damage server.cpp 4278-4283"])
add("RE-HIT-432", "RP", "C", "after reloading the emptied pistol in this life, a pistol hit from 10 m or farther awards 2^18 extra points",
    chain(SW("pistol"), TR("pistol"), HX(weapons=["pistol"], min_dist=10)), "hit", f"weap == W_PISTOL && v->o.dist(m->o) >= 48.f && ufa_m_prel[{V}] >= 1",
    ("pts", "(1<<18)"), PX(18, 2), [C_SW, C_TR, "pistol store is infinite, weapons.h 196 ammostore -1"])

ids = [c["id"] for c in new]
assert len(set(ids)) == len(ids) and not set(ids) & set(old)
for c in new:
    c["class_old"] = None

# ---- support: new trackers (GUARD-M after the hook's step counter, header, spawn reset, hit, reload, shot)
trkm = " || ".join(f'ufa_bug("{i}")' for i in ids)
GM = f"""// UFA more bugs round (2026-12-07): trackers for the r16 causes, written only while one of them is armed, and a once per
// control step guard (ufa_step_index is the hook's own step counter, so a cause acts at most once per step and client).
int ufa_m_hp[256];          // server: gamemillis of the last hostile damage taken by that client in its life (-1 none)
int ufa_m_pa[256][256];     // server: gamemillis of the last damage to client a by client b in a's life (-1 none)
int ufa_m_hr[256][6];       // server: times of that client's last 6 smg hits in its life (ring, -1 empty)
int ufa_m_fr[256][6];       // server: the same for smg hits from 16 m (128 u) or farther
int ufa_m_rrel[256];        // server: reloads of an emptied rifle in the life
int ufa_m_prel[256];        // server: reloads of an emptied pistol in the life
int ufa_m_rh[256];          // server: rifle hits in the life
int ufa_m_dry[256];         // server: 1 when the smg ran dry (clip and store 0) in the life
long long ufa_m_last[32][256];
bool ufa_trkm()
{{
    static int c = -1;
    if(c < 0) c = ({trkm}) ? 1 : 0;
    return c == 1;
}}
bool ufa_m_once(int k, int cn)
{{
    if(k < 0 || k >= 32 || cn < 0 || cn >= 256 || ufa_m_last[k][cn] == ufa_step_index) return false;
    ufa_m_last[k][cn] = ufa_step_index;
    return true;
}}
void ufa_m_push(int *r, int now)
{{
    int o = 0;
    loopi(6) if(r[i] < r[o]) o = i;
    r[o] = now;
}}
bool ufa_m_ring6(const int *r, int now, int win)
{{
    int n = 0;
    loopi(6) if(r[i] >= 0 && now - r[i] <= win) n++;
    return n >= 6;
}}
void ufa_m_reset(int cn)
{{
    if(cn < 0 || cn >= 256) return;
    ufa_m_hp[cn] = -1; ufa_m_rrel[cn] = 0; ufa_m_prel[cn] = 0; ufa_m_rh[cn] = 0; ufa_m_dry[cn] = 0;
    loopi(256) ufa_m_pa[cn][i] = -1;
    loopi(6) {{ ufa_m_hr[cn][i] = -1; ufa_m_fr[cn][i] = -1; }}
    loopi(32) ufa_m_last[i][cn] = -1;
}}"""
GMH = """extern int ufa_m_hp[256], ufa_m_pa[256][256], ufa_m_hr[256][6], ufa_m_fr[256][6], ufa_m_rrel[256], ufa_m_prel[256], ufa_m_rh[256], ufa_m_dry[256];
extern bool ufa_trkm();
extern bool ufa_m_once(int k, int cn);
extern void ufa_m_push(int *r, int now);
extern bool ufa_m_ring6(const int *r, int now, int win);
extern void ufa_m_reset(int cn);"""
sup_new = [
    {"id": "GUARD-M", "file": "game/ufa_hook.cpp", "anchor": "static long long ufa_tick = 0;          // engine frames since reset", "where": "after", "block": GM},
    {"id": "GUARD-MH", "file": "game/game.h", "anchor": "#define MAXNAMELEN 24", "where": "after", "block": GMH},
    {"id": "TRACK-M-SPAWN", "file": "game/server.cpp", "anchor": "        ci->spawnstate(gamemode, mutators, weap, health);", "where": "after",
     "block": "        if(ufa_trkm()) ufa_m_reset(ci->clientnum);"},
    {"id": "TRACK-M-HIT", "file": "game/server.cpp", "anchor": HIT_AT, "where": "before",
     "block": "        if(ufa_trkm() && m != v && realdamage > 0 && v->clientnum >= 0 && v->clientnum < 256 && m->clientnum >= 0 && m->clientnum < 256)\n"
              "        { ufa_m_hp[m->clientnum] = gamemillis; ufa_m_pa[m->clientnum][v->clientnum] = gamemillis;\n"
              "          if(v->actortype == A_PLAYER && weap == W_SMG) { ufa_m_push(ufa_m_hr[v->clientnum], gamemillis); if(v->o.dist(m->o) >= 128.f) ufa_m_push(ufa_m_fr[v->clientnum], gamemillis); }\n"
              "          if(v->actortype == A_PLAYER && weap == W_RIFLE) ufa_m_rh[v->clientnum]++; }"},
    {"id": "TRACK-M-REL", "file": "game/server.cpp", "anchor": "        ci->weapload[weap][W_A_CLIP] = diff;", "where": "before",
     "block": "        if(ufa_trkm() && ci->actortype == A_PLAYER && oldammo == 0 && ammoadd > 0 && ci->clientnum >= 0 && ci->clientnum < 256) { if(weap == W_RIFLE) ufa_m_rrel[ci->clientnum]++; if(weap == W_PISTOL) ufa_m_prel[ci->clientnum]++; }"},
    {"id": "TRACK-M-DRY", "file": "game/server.cpp", "anchor": SHOT_AT, "where": "after",
     "block": "        if(ufa_trkm() && ci->actortype == A_PLAYER && weap == W_SMG && ci->weapammo[W_SMG][W_A_CLIP] == 0 && ci->weapammo[W_SMG][W_A_STORE] == 0 && ci->clientnum >= 0 && ci->clientnum < 256) ufa_m_dry[ci->clientnum] = 1;"},
]
# old trackers (ufa_trk) must also run for the new causes that read them
g = next(s for s in spec["support"] if s["id"] == "GUARD")
needs_trk = ["RE-KIL-408", "RE-KIL-425", "RE-KIL-426", "RE-HIT-430", "RE-KIL-448", "RE-REG-446"]
add_trk = " || ".join(f'ufa_bug("{i}")' for i in needs_trk)
b = g["block"]
assert b.count('|| ufa_bug("RE-KIL-66");') == 1
g["block"] = b.replace('|| ufa_bug("RE-KIL-66");', f'|| ufa_bug("RE-KIL-66") || {add_trk};', 1)
spec["support"] += sup_new
spec["causes"] = keep + new
spec["plugins"] = src["plugins"] + ["ufa.adapters.red_eclipse.bugs.custom_2026_12_07m"]
spec["_note"] = (src["_note"] + " Round 16 (2026-12-07, more bugs, label rule of 2026-12-07): 30 carried or recovered ids plus 22 new ids,"
                 " every other r15 cause left out of the build; see bugs-work/more/gen_spec_r16.py.")
out = BUGS / "armed_set-2026-12-07-r16.json"
out.write_text(json.dumps(spec, indent=1), encoding="utf-8")
pool = {c["id"]: c["gate"] for c in new}
(ROOT / "bugs-work" / "more" / "pool-r16-new.json").write_text(json.dumps(pool, indent=1), encoding="utf-8")
print("wrote", out, "causes", len(spec["causes"]), "new", len(new), "by label",
      {l: sum(1 for c in spec["causes"] if c["class"] == l) for l in ("R", "P", "RP")})
