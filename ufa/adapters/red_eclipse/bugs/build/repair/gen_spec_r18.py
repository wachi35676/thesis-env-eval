"""Round 18 (2026-12-07 night, repair round, after the L7 armed block on patched19): r17 with two link families moved onto the
gate's own quantity. Everything else is r17, unchanged.
* RQ_SW. The gate reads the weapon in hand at the control step boundary (the stream's weapon field is the client's weapselect), so it
  sees every way the weapon changes: the switch command (switchevent, server.cpp 5063), an item use that selects the weapon (useitem,
  game.h 923 to 927, weapswitch with W_S_USE) and a drop that selects the best weapon (dropevent, server.cpp 5142). The r17 patch
  advanced only at the switch command, so a pickup that selected the rifle passed the gate and not the patch (L7arm, coach g530727 e2
  step 217, RE-AMM-444, RE-KIL-542, 422 and 529 silent). The r18 patch reads the same client state (game::player1 weapselect and
  state) at the hook's step boundary, just before the step counter advances, and applies gate_sw's two branches.
* RQ_TREL as a PREFIX link. The server sees the emptied reload at reloadevent, the gate only when the agent is still alive at the
  step's end. The r18 patch marks the reload at reloadevent and advances the chain at the step boundary only when the agent is alive
  there, so a reload in a step where the agent dies advances neither side.
* RQ_TREL as the LAST link acts at reloadevent as before (the effect must land inside the step). A reload followed by the agent's
  death inside the same step therefore acts in a step the stream cannot show (L7arm, coach g530730 e2 step 707, RE-AMM-541 and 546).
  The points causes now read the RQ_PTSD oracle: RE_PTSX with the frozen KIL oracle's own confound clause (a step where the agent
  dies, is killed or completes an objective is skipped, oracles.py 245 to 249). The acts at such steps are counted separately by
  strict_match (death_acts) and reported.

Round 17, REPAIR ROUND for freeze 7 (2026-12-07 night, rulings 3, 4 and 8 of RULINGS-2026-12-07-NIGHT.md, repair queue line
red_eclipse). Written from the game source (hook tree src/game) and the freeze 6 live streams (S0, X1, F6, F6X, all DEV now) only.

What changes against r16 (every change is logged per cause in the "fix" field and in bugs-work/repair/ADJUSTMENTS-R17.md):
* EXACT GATE = PATCH. Every patch tests the same quantity, at the same control step resolution, with the same strict order and the
  same scope (the epoch since the agent's last spawn) as its gate (custom_2026_12_07r.py). The trackers are new (GUARD-Q in
  ufa_hook.cpp, next to the hook's step counter, and one TRACK-Q block per server site). Windows are numbers of control steps on both
  sides. No distance, speed or millisecond condition is left, because the server samples those at the event and the stream at the
  step boundary, which made freeze 6 act where its gates did not pass.
* A HIT is what the client reports: realdamage > 0 and hitdealt(realflags) (game.cpp 1541 to 1558 and ufa_hook.cpp 398 report
  nothing else). A push without damage (realflags cleared to HIT(WAVE), server.cpp 4275) is not a hit on either side (DEV D18 found
  plasma splash pushes recorded as hostile damage by the patch and not by the stream, 2026-12-07).
* OWN CHANNEL per cause: one frag bit of the kill weapon (RE_KILW) or one single bit points field (RE_PTSX, shifts 8 to 23) each, and
  every patch acts at most once per control step (ufa_q_once), so two acts can never carry into a neighbour's bit.
* Every effect is credit only (frags or points). Play neutrality is shown by playing live armed against disarmed and comparing the
  applied actions (bugs-work/repair/NEUTRAL-*.md).
* Dropped from the build: every cause whose trigger needs a distance, a speed or a millisecond window (RE-KIL-91, 131, 132, 402, 405,
  408 as a twin of 102, RE-HIT-416, RE-KIL-329, 330, 181, 253, 134, 135, RE-HIT-432 and the r16 dropped 32, 88, 404, 406, 412, 413,
  430, 361, 364, 137, 147), the any weapon kill twins RE-KIL-171, 173, 271, RE-AMM-441 and RE-SWI-443 (the game's own switch to
  the pistol in the dry step hides the dry link from the stream), and RE-REG-446 (regeneration ticks are not exact in the stream).
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUGS = ROOT / "ufa" / "adapters" / "red_eclipse" / "bugs"
TREE = "trees/patched20"
src = json.load(open(BUGS / "armed_set-2026-12-07-r16.json", encoding="utf-8"))
old = {c["id"]: c for c in src["causes"]}
spec = {k: json.loads(json.dumps(v)) for k, v in src.items() if k not in ("causes", "support", "final")}
for k in ("patched", "sabotage"):
    spec["copies"][k] = f"D:/fps-slr/bugs-2026-12/red_eclipse/{TREE}/game/src"
    spec["launch"]["builds"][k] = {"game_dir": f"/mnt/d/fps-slr/bugs-2026-12/red_eclipse/{TREE}/game",
                                   "home_dir": f"/mnt/d/fps-slr/bugs-2026-12/red_eclipse/{TREE}/home"}
CAT = {"kill": dict(old["RE-KIL-401"]["catalogue"]), "pts": dict(old["RE-AMM-441"]["catalogue"])}

KILL_AT = "                v->frags++;"
HIT_AT = "        if(smode) smode->dodamage(m, v, realdamage, hurt, weap, realflags, material, hitpush, hitvel, dist);"
REL_AT = "        ci->weapload[weap][W_A_CLIP] = diff;"
SW_AT = '        sendf(-1, 1, "ri3x", N_WEAPSELECT, ci->clientnum, weap, ci->clientnum);'
SPAWN_AT = "        ci->spawnstate(gamemode, mutators, weap, health);"
WC = {"smg": "W_SMG", "rifle": "W_RIFLE", "pistol": "W_PISTOL"}

C_KILL = "kill credit server.cpp 4399-4403 (v->frags++ for a kill of another client); the agent spawns holding the smg (57 of 57 respawns and 36 of 36 episode starts on the freeze 6 live streams)"
C_HEAD = "head flag HIT_HEAD weapons.h 98, carried in the kill flags realflags server.cpp 4392 and in the kill event flags"
C_PAIN = "hostile damage to the agent at the hit site server.cpp 4278-4283 (m->lastpain), every other client is hostile in this free for all mode"
C_HIT = "hit damage server.cpp 4278-4283 (realdamage > 0, m != v), one damage_dealt event per hit"
C_SW = "weapon in hand becomes w: switchevent::process server.cpp 5063, an item use that selects it (useitem game.h 923-927, weapswitch W_S_USE) or a drop that selects the best weapon (dropevent server.cpp 5142); read at the control step boundary from the client state the stream reports on both sides (rifle and pistol are owned from spawn, the smg is held at spawn)"
C_TR = "reload of an emptied magazine reloadevent::process server.cpp 4934-4953 needs the clip below capacity (game.h 867) and a store; the clip empties only by the agent's own shots (server.cpp 760, 4817)"
C_PTR = "pistol store is infinite, weapons.h 196 ammostore -1"
C_EPOCH = "scope: the epoch since the agent's last spawn on both sides (spawnstate server.cpp 2308 clears the trackers, the gate starts a new epoch at each respawn step)"


def KG(**k):
    return dict({"type": "RQ_KILL", "weapons": ["smg"]}, **k)


def HG(**k):
    return dict({"type": "RQ_HIT", "weapons": ["smg"]}, **k)


HITN = lambda n: {"type": "RQ_HITN", "weapons": ["smg"], "n": n}
TREL = lambda w="smg": {"type": "RQ_TREL", "weapons": [w]}
SW = lambda w: {"type": "RQ_SW", "weapon": w}
HITP = lambda w: {"type": "RQ_HIT", "weapons": [w]}
KILP = lambda w: {"type": "RQ_KILL", "weapons": [w]}


def chain(*links):
    # framework chain of two links: the prefix of the step's own epoch (RQ_PRE) and the last link, at the same step (within_s 0)
    return {"type": "chain", "strict": False, "within_s": 0, "links": [{"type": "RQ_PRE", "links": list(links[:-1])}, links[-1]]}


causes = []
slot = [0]
ADJ = []      # (id, what changed, why)


def cond_of(last, site):
    """C++ condition of the last link at its site (cn = the agent's clientnum)."""
    w = last["weapons"][0]
    c = [f"weap == {WC[w]}"]
    if last["type"] == "RQ_KILL":
        if last.get("head"):
            c.append("(realflags&HIT(HEAD))")
        if last.get("react") is not None:
            c.append(f"ufa_q_react(cn, {int(last['react'])})")
        if last.get("revenge") is not None:
            c.append(f"ufa_q_reactby(cn, m->clientnum, {int(last['revenge'])})")
        if last.get("prev") is not None:
            c.append(f"ufa_q_prevkill(cn, 1) >= 0 && ufa_q_step() - ufa_q_prevkill(cn, 1) <= {int(last['prev'])}")
        if last.get("third") is not None:
            c.append(f"ufa_q_prevkill(cn, 2) >= 0 && ufa_q_step() - ufa_q_prevkill(cn, 2) <= {int(last['third'])}")
        if last.get("burst") is not None:
            c.append(f"ufa_q_hitsteps(cn, {int(last['burst'][1])}, 0) >= {int(last['burst'][0])}")
    elif last["type"] == "RQ_HIT":
        if last.get("react") is not None:
            c.append(f"ufa_q_react(cn, {int(last['react'])})")
        if last.get("reactby") is not None:
            c.append(f"ufa_q_reactby(cn, m->clientnum, {int(last['reactby'])})")
        if last.get("steps") is not None:
            c.append(f"ufa_q_hitsteps(cn, {int(last['steps'][1])}, 1) >= {int(last['steps'][0])}")
    elif last["type"] == "RQ_TREL":
        c.append("oldammo == 0 && ammoadd > 0")
    return c


def add(cid, lab, tier, title, gate, eff, oracle, cites, fix=None, origin="new", gate_override=None, patch_override=None):
    k = slot[0]
    slot[0] += 1
    if gate["type"] == "chain":
        prefix, last = gate["links"][0]["links"], gate["links"][-1]
    else:
        prefix, last = [], gate
    if patch_override is not None:
        site, conds = patch_override
    else:
        site = {"RQ_KILL": "kill", "RQ_HIT": "hit", "RQ_TREL": "reload"}[last["type"]]
        conds = cond_of(last, site)
    if prefix:
        conds = conds + [f"ufa_q_ready({k}, cn, {len(prefix)})"]
    who = {"kill": "v", "hit": "v", "reload": "ci"}[site]
    at, where = {"kill": (KILL_AT, "after"), "hit": (HIT_AT, "before"), "reload": (REL_AT, "before")}[site]
    actor = {"kill": "v->actortype == A_PLAYER", "hit": "v->actortype == A_PLAYER && m != v && realdamage > 0 && hitdealt(realflags) && m->clientnum >= 0 && m->clientnum < 256",
             "reload": "ci->actortype == A_PLAYER"}[site]
    if eff[0] == "frags":
        body = f"{{ {who}->frags += {eff[1]}; {who}->totalfrags += {eff[1]}; {who}->localtotalfrags += {eff[1]}; }}"
    else:
        body = f"givepoints({who}, (1<<{eff[1]}), true, false);"
    ind = "                " if site == "kill" else "        "
    block = (f"{ind}if(ufa_bug(\"{cid}\") && {actor} && {who}->clientnum >= 0 && {who}->clientnum < 256)\n"
             f"{ind}{{ int cn = {who}->clientnum; if({' && '.join(conds)} && ufa_q_once({k}, cn)) {body} }}")
    c = {"id": cid, "archetype": cid.split("-")[1] if cid.split("-")[1] in ("KIL", "AMM") else "KIL", "class": lab, "tier": tier,
         "title": title, "catalogue": CAT["kill" if eff[0] == "frags" else "pts"], "gate": gate_override or gate, "oracle": oracle,
         "citations": cites, "q_slot": k, "q_prefix": prefix, "origin": origin,
         "patch": [{"file": "game/server.cpp", "anchor": at, "where": where, "block": block}]}
    if cid in old:
        c["class_old"] = old[cid].get("class_old") or old[cid].get("class")
        c["label_r16"] = old[cid]["class"]
        c["gate_r16"] = old[cid]["gate"]
    else:
        c["class_old"] = None
    if fix:
        c["fix"] = fix
        ADJ.append((cid, fix))
    causes.append(c)


KW = lambda w, bit: {"type": "RE_KILW", "weapons": [w], "dir": "over", "bit": bit, "of": {"type": "KIL"}}
PX = lambda sh: {"type": "RQ_PTSD", "shift": sh, "width": 1}
F_STEP = "2026-12-07 repair round (ruling 8): patch rewritten on the exact step trackers (strict step order, epoch since spawn, once per step)"

# ---------------- R: one event with a reflex condition, no enforced prerequisite chain (agent holds the smg from spawn)
add("RE-KIL-401", "R", "S", "an smg head kill by the agent is credited an extra 4 frags", KG(head=True), ("frags", 4), KW("smg", 4),
    [C_KILL, C_HEAD], origin="freeze6 kept", fix=F_STEP + ", channel bit 8 -> 4")
add("RE-KIL-403", "R", "S", "an smg kill within 15 control steps (2 s) after the agent took hostile damage is credited an extra 2 frags",
    KG(react=15), ("frags", 2), KW("smg", 2), [C_KILL, C_PAIN, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", window 2.0 s (patch 2500 ms) -> 15 control steps on both sides, channel bit 64 -> 2")
add("RE-KIL-102", "R", "S", "a second smg kill within 37 control steps (5 s) of the previous smg kill is credited an extra 8 frags",
    KG(prev=37), ("frags", 8), KW("smg", 8), [C_KILL, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", window 5 s (patch 5500 ms) -> 37 control steps on both sides, channel bit 2 -> 8")
add("RE-KIL-501", "R", "C", "an smg head kill within 15 control steps after hostile damage is credited an extra 1024 frags",
    KG(head=True, react=15), ("frags", 1024), KW("smg", 1024), [C_KILL, C_HEAD, C_PAIN, C_EPOCH])
add("RE-KIL-502", "R", "C", "a second smg kill within 37 control steps that is a head kill is credited an extra 4096 frags",
    KG(head=True, prev=37), ("frags", 4096), KW("smg", 4096), [C_KILL, C_HEAD, C_EPOCH])
add("RE-KIL-503", "R", "S", "a third smg kill within 52 control steps (7 s) is credited an extra 8192 frags",
    KG(third=52), ("frags", 8192), KW("smg", 8192), [C_KILL, C_EPOCH])
add("RE-KIL-504", "R", "C", "a second smg kill within 37 control steps made within 15 steps of hostile damage is credited an extra 512 frags",
    KG(prev=37, react=15), ("frags", 512), KW("smg", 512), [C_KILL, C_PAIN, C_EPOCH])
add("RE-KIL-505", "R", "S", "an smg kill of the client that damaged the agent within the last 15 control steps is credited an extra 256 frags",
    KG(revenge=15), ("frags", 256), KW("smg", 256), [C_KILL, C_PAIN, C_EPOCH])
add("RE-HIT-506", "R", "S", "an smg hit on the client that damaged the agent at most 2 control steps (0.27 s) before awards 2^14 extra points",
    HG(reactby=2), ("pts", 14), PX(14), [C_HIT, C_PAIN, C_EPOCH])
add("RE-HIT-507", "R", "S", "the sixth distinct smg hit step within 8 control steps (1 s) awards 2^15 extra points",
    HG(steps=[6, 8]), ("pts", 15), PX(15), [C_HIT, C_EPOCH])
add("RE-HIT-508", "R", "C", "the sixth distinct smg hit step within 8 control steps, made within 15 steps of hostile damage, awards 2^16 extra points",
    HG(steps=[6, 8], react=15), ("pts", 16), PX(16), [C_HIT, C_PAIN, C_EPOCH])
add("RE-KIL-509", "R", "C", "an smg head kill of the client that damaged the agent within the last 15 control steps is credited an extra 131072 frags",
    KG(head=True, revenge=15), ("frags", 131072), KW("smg", 131072), [C_KILL, C_HEAD, C_PAIN, C_EPOCH])
add("RE-HIT-510", "R", "C", "an smg hit on the client that damaged the agent at most 2 control steps before, as the third distinct hit step within 4 steps, awards 2^17 extra points",
    HG(reactby=2, steps=[3, 4]), ("pts", 17), PX(17), [C_HIT, C_PAIN, C_EPOCH])
add("RE-KIL-511", "R", "S", "an smg kill ending a burst of at least 3 distinct smg hit steps within 4 control steps is credited an extra 2048 frags",
    KG(burst=[3, 4]), ("frags", 2048), KW("smg", 2048), [C_KILL, C_HIT, C_EPOCH])
add("RE-KIL-512", "R", "C", "an smg head kill ending a burst of at least 3 distinct smg hit steps within 4 control steps is credited an extra 524288 frags",
    KG(head=True, burst=[3, 4]), ("frags", 524288), KW("smg", 524288), [C_KILL, C_HEAD, C_HIT, C_EPOCH])
add("RE-KIL-513", "R", "C", "a second smg kill within 37 control steps that kills the client that damaged the agent within 15 steps is credited an extra 262144 frags",
    KG(prev=37, revenge=15), ("frags", 262144), KW("smg", 262144), [C_KILL, C_PAIN, C_EPOCH])

# ---------------- P: game enforced chains, no reflex step (unqualified events are filters, label reading Q1 and Q2)
add("RE-AMM-161", "P", "S", "after 5 distinct smg hit steps since spawn, reloading an emptied smg awards 2^8 extra points",
    chain(HITN(5), TREL()), ("pts", 8), PX(8), [C_HIT, C_TR, C_EPOCH], origin="freeze6 spare",
    fix=F_STEP + ", hits counted as distinct steps on both sides, channel RE_PTSW 65536 -> RE_PTSX bit 8")
add("RE-AMM-162", "P", "S", "after 10 distinct smg hit steps since spawn, reloading an emptied smg awards 2^9 extra points",
    chain(HITN(10), TREL()), ("pts", 9), PX(9), [C_HIT, C_TR, C_EPOCH], origin="freeze6 spare",
    fix=F_STEP + ", hits counted as distinct steps on both sides, channel RE_PTSW 131072 -> RE_PTSX bit 9")
add("RE-AMM-165", "P", "S", "after 3 distinct smg hit steps since spawn, reloading an emptied smg awards 2^10 extra points",
    chain(HITN(3), TREL()), ("pts", 10), PX(10), [C_HIT, C_TR, C_EPOCH], origin="freeze6 spare",
    fix=F_STEP + ", hits counted as distinct steps on both sides, channel RE_PTSW 1048576 -> RE_PTSX bit 10")
add("RE-AMM-167", "P", "C", "after 5 distinct smg hit steps since spawn, the second later reload of an emptied smg awards 2^11 extra points",
    chain(HITN(5), TREL(), TREL()), ("pts", 11), PX(11), [C_HIT, C_TR, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", both reloads now after the fifth hit step (sequential chain), channel RE_PTSW 4194304 -> RE_PTSX bit 11")
add("RE-KIL-211", "P", "C", "after reloading an emptied smg since spawn, an smg kill is credited an extra 16 frags",
    chain(TREL(), KILP("smg")), ("frags", 16), KW("smg", 16), [C_TR, C_KILL, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", a reload and a kill in the same control step no longer acts (strict order on both sides), channel bit 1 -> 16")
add("RE-KIL-243", "P", "C", "after an smg hit, then reloading an emptied smg since spawn, an smg kill is credited an extra 32 frags",
    chain(HITN(1), TREL(), KILP("smg")), ("frags", 32), KW("smg", 32), [C_HIT, C_TR, C_KILL, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", strict order on both sides, channel bit 128 -> 32")
add("RE-KIL-182", "P", "S", "after 5 distinct smg hit steps then reloading an emptied smg since spawn, a rifle kill is credited an extra 4 frags",
    chain(HITN(5), TREL(), KILP("rifle")), ("frags", 4), KW("rifle", 4), [C_HIT, C_TR, C_SW, C_KILL, C_EPOCH], origin="freeze6 spare",
    fix=F_STEP + ", channel rifle bit 512 -> 4")
add("RE-KIL-349", "P", "S", "after 10 distinct smg hit steps then reloading an emptied smg since spawn, a rifle kill is credited an extra 8 frags",
    chain(HITN(10), TREL(), KILP("rifle")), ("frags", 8), KW("rifle", 8), [C_HIT, C_TR, C_SW, C_KILL, C_EPOCH], origin="freeze6 spare",
    fix=F_STEP + ", channel rifle bit 262144 -> 8")
add("RE-KIL-61", "P", "S", "after an smg hit since spawn, a rifle kill is credited an extra 2 frags",
    chain(HITN(1), KILP("rifle")), ("frags", 2), KW("rifle", 2), [C_HIT, C_SW, C_KILL, C_EPOCH], origin="freeze6 kept", fix=F_STEP)
add("RE-KIL-447", "P", "C", "after switching to the rifle and reloading the emptied rifle since spawn, a rifle kill is credited an extra 32 frags",
    chain(SW("rifle"), TREL("rifle"), KILP("rifle")), ("frags", 32), KW("rifle", 32), [C_SW, C_TR, C_KILL, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", channel rifle bit 64 -> 32")
add("RE-KIL-448", "P", "C", "after two reloads of the emptied smg since spawn, an smg kill is credited an extra 8388608 frags",
    chain(TREL(), TREL(), KILP("smg")), ("frags", 8388608), KW("smg", 8388608), [C_TR, C_KILL, C_EPOCH], origin="freeze6 kept", fix=F_STEP)
add("RE-AMM-444", "P", "C", "after switching to the rifle and a rifle hit since spawn, reloading the emptied rifle awards 2^12 extra points",
    chain(SW("rifle"), HITP("rifle"), TREL("rifle")), ("pts", 12), PX(12), [C_SW, C_HIT, C_TR, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", channel RE_PTSX bit 27 -> 12")
add("RE-AMM-541", "P", "C", "after switching to the pistol, reloading the emptied pistol since spawn awards 2^13 extra points",
    chain(SW("pistol"), TREL("pistol")), ("pts", 13), PX(13), [C_SW, C_TR, C_PTR, C_EPOCH])
add("RE-KIL-542", "P", "S", "after reloading an emptied smg then switching to the rifle since spawn, a rifle kill is credited an extra 64 frags",
    chain(TREL(), SW("rifle"), KILP("rifle")), ("frags", 64), KW("rifle", 64), [C_TR, C_SW, C_KILL, C_EPOCH])
add("RE-AMM-543", "P", "C", "the third reload of an emptied smg since spawn awards 2^18 extra points",
    chain(TREL(), TREL(), TREL()), ("pts", 18), PX(18), [C_TR, C_EPOCH])
add("RE-KIL-544", "P", "S", "after switching to the pistol since spawn, a pistol kill is credited an extra 2 frags",
    chain(SW("pistol"), KILP("pistol")), ("frags", 2), KW("pistol", 2), [C_SW, C_KILL, C_EPOCH])
add("RE-KIL-545", "P", "C", "after switching to the pistol and reloading the emptied pistol since spawn, a pistol kill is credited an extra 4 frags",
    chain(SW("pistol"), TREL("pistol"), KILP("pistol")), ("frags", 4), KW("pistol", 4), [C_SW, C_TR, C_PTR, C_KILL, C_EPOCH])
add("RE-AMM-546", "P", "C", "after reloading an emptied smg, then switching to the pistol, reloading the emptied pistol since spawn awards 2^19 extra points",
    chain(TREL(), SW("pistol"), TREL("pistol")), ("pts", 19), PX(19), [C_TR, C_SW, C_PTR, C_EPOCH])

# ---------------- RP: game enforced prefix, reflex qualified last step
add("RE-KIL-425", "RP", "C", "after reloading an emptied smg since spawn, an smg head kill is credited an extra 128 frags",
    chain(TREL(), KG(head=True)), ("frags", 128), KW("smg", 128), [C_TR, C_KILL, C_HEAD, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", channel bit 1048576 -> 128")
add("RE-KIL-426", "RP", "C", "after reloading an emptied smg since spawn, an smg kill within 15 control steps of hostile damage is credited an extra 64 frags",
    chain(TREL(), KG(react=15)), ("frags", 64), KW("smg", 64), [C_TR, C_KILL, C_PAIN, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", window 2.0 s (patch 2500 ms) -> 15 control steps, channel bit 2097152 -> 64")
add("RE-KIL-184", "RP", "C", "after 10 distinct smg hit steps then reloading an emptied smg, a second smg kill within 37 control steps is credited an extra 65536 frags",
    chain(HITN(10), TREL(), KG(prev=37)), ("frags", 65536), KW("smg", 65536), [C_HIT, C_TR, C_KILL, C_EPOCH], origin="freeze6 kept",
    fix=F_STEP + ", window 5 s (patch 5500 ms) -> 37 control steps, hits counted as distinct steps")
add("RE-KIL-422", "RP", "S", "after switching to the rifle, a rifle kill within 15 control steps of hostile damage is credited an extra 128 frags",
    chain(SW("rifle"), KG(weapons=["rifle"], react=15)), ("frags", 128), KW("rifle", 128), [C_SW, C_KILL, C_PAIN, C_EPOCH], origin="freeze6 spare",
    fix=F_STEP + ", window 2.0 s -> 15 control steps, channel rifle bit 32 -> 128")
add("RE-KIL-521", "RP", "S", "after switching to the rifle, a rifle head kill is credited an extra 256 frags",
    chain(SW("rifle"), KG(weapons=["rifle"], head=True)), ("frags", 256), KW("rifle", 256), [C_SW, C_KILL, C_HEAD, C_EPOCH])
add("RE-KIL-522", "RP", "C", "after reloading an emptied smg since spawn, an smg kill of the client that damaged the agent within 15 control steps is credited an extra 32768 frags",
    chain(TREL(), KG(revenge=15)), ("frags", 32768), KW("smg", 32768), [C_TR, C_KILL, C_PAIN, C_EPOCH])
add("RE-KIL-523", "RP", "C", "after reloading an emptied smg since spawn, a second smg kill within 37 control steps is credited an extra 16384 frags",
    chain(TREL(), KG(prev=37)), ("frags", 16384), KW("smg", 16384), [C_TR, C_KILL, C_EPOCH])
add("RE-KIL-524", "RP", "C", "after two reloads of the emptied smg since spawn, an smg head kill is credited an extra 2097152 frags",
    chain(TREL(), TREL(), KG(head=True)), ("frags", 2097152), KW("smg", 2097152), [C_TR, C_KILL, C_HEAD, C_EPOCH])
add("RE-HIT-525", "RP", "C", "after reloading an emptied smg since spawn, the sixth distinct smg hit step within 8 control steps awards 2^20 extra points",
    chain(TREL(), HG(steps=[6, 8])), ("pts", 20), PX(20), [C_TR, C_HIT, C_EPOCH])
add("RE-HIT-526", "RP", "C", "after switching to the pistol and reloading the emptied pistol, a pistol hit on the client that damaged the agent at most 4 control steps before awards 2^21 extra points",
    chain(SW("pistol"), TREL("pistol"), HG(weapons=["pistol"], reactby=4)), ("pts", 21), PX(21), [C_SW, C_TR, C_PTR, C_HIT, C_PAIN, C_EPOCH])
add("RE-HIT-527", "RP", "C", "after reloading an emptied smg since spawn, an smg hit on the client that damaged the agent at most 2 control steps before awards 2^22 extra points",
    chain(TREL(), HG(reactby=2)), ("pts", 22), PX(22), [C_TR, C_HIT, C_PAIN, C_EPOCH])
add("RE-KIL-528", "RP", "C", "after switching to the rifle and reloading the emptied rifle, a rifle kill within 15 control steps of hostile damage is credited an extra 512 frags",
    chain(SW("rifle"), TREL("rifle"), KG(weapons=["rifle"], react=15)), ("frags", 512), KW("rifle", 512), [C_SW, C_TR, C_KILL, C_PAIN, C_EPOCH])
add("RE-KIL-529", "RP", "S", "after switching to the rifle, a rifle kill of the client that damaged the agent within 15 control steps is credited an extra 1024 frags",
    chain(SW("rifle"), KG(weapons=["rifle"], revenge=15)), ("frags", 1024), KW("rifle", 1024), [C_SW, C_KILL, C_PAIN, C_EPOCH])
add("RE-KIL-530", "RP", "C", "after reloading an emptied smg since spawn, a third smg kill within 52 control steps is credited an extra 1048576 frags",
    chain(TREL(), KG(third=52)), ("frags", 1048576), KW("smg", 1048576), [C_TR, C_KILL, C_EPOCH])
add("RE-HIT-531", "RP", "S", "after switching to the pistol, a pistol hit on the client that damaged the agent at most 4 control steps before awards 2^23 extra points",
    chain(SW("pistol"), HG(weapons=["pistol"], reactby=4)), ("pts", 23), PX(23), [C_SW, C_HIT, C_PAIN, C_EPOCH])
add("RE-KIL-532", "RP", "C", "after two reloads of the emptied smg since spawn, an smg kill within 15 control steps of hostile damage is credited an extra 4194304 frags",
    chain(TREL(), TREL(), KG(react=15)), ("frags", 4194304), KW("smg", 4194304), [C_TR, C_KILL, C_PAIN, C_EPOCH])

ids = [c["id"] for c in causes]
assert len(set(ids)) == len(ids)
# channel check: every oracle its own (weapon, bit) or points shift
chan = [(c["oracle"]["type"], tuple(c["oracle"].get("weapons", [])), c["oracle"].get("bit", c["oracle"].get("shift"))) for c in causes]
assert len(set(chan)) == len(chan), "shared channel"
assert slot[0] <= 64

# ---------------- support: GUARD (ufa_bug) and GUARD-H from r16; new GUARD-Q trackers and one TRACK-Q block per site
keep_sup = [s for s in src["support"] if s["id"] in ("GUARD", "GUARD-H")]
qon = " || ".join(f'ufa_bug("{i}")' for i in ids)
GQ = f"""// UFA repair round r17 (2026-12-07 night): exact step trackers. Every stored value is a control step index read from the
// hook's own step counter (ufa_step_index, the counter the stream's step number follows), so a patch tests the same quantity at the same
// resolution and with the same strict order as its gate. Scope is the epoch since the client's last spawn: ufa_q_reset at spawnstate
// clears the record, and a record whose generation differs from ufa_q_gen (bumped where the hook zeroes its step counter at an episode
// reset) is cleared too. Written only while one r17 cause is armed.
struct ufa_q_rec {{ long long gen, dl, dp, bl[256], bp[256], kl, kp, kp2, hr[8], hlast; int hn; }};
static ufa_q_rec ufa_q_tab[256];
static long long ufa_q_gen = 1;
static int ufa_q_cn[64][256];
static long long ufa_q_cs[64][256], ufa_q_on[64][256];
bool ufa_qon()
{{
    static int c = -1;
    if(c < 0) c = ({qon}) ? 1 : 0;
    return c == 1;
}}
void ufa_q_newgen() {{ ufa_q_gen++; }}
void ufa_q_reset(int cn) {{ if(cn >= 0 && cn < 256) ufa_q_tab[cn].gen = 0; }}
long long ufa_q_step() {{ return ufa_step_index; }}
static ufa_q_rec &ufa_q_get(int cn)
{{
    ufa_q_rec &q = ufa_q_tab[cn];
    if(q.gen != ufa_q_gen)
    {{
        q.gen = ufa_q_gen;
        q.dl = q.dp = q.kl = q.kp = q.kp2 = q.hlast = -1; q.hn = 0;
        loopi(256) {{ q.bl[i] = -1; q.bp[i] = -1; }}
        loopi(8) q.hr[i] = -1;
        loopi(64) {{ ufa_q_cn[i][cn] = 0; ufa_q_cs[i][cn] = -1; ufa_q_on[i][cn] = -1; }}
    }}
    return q;
}}
void ufa_q_dmg(int cn, int a)
{{
    if(cn < 0 || cn >= 256) return;
    ufa_q_rec &q = ufa_q_get(cn); long long s = ufa_step_index;
    if(q.dl != s) {{ q.dp = q.dl; q.dl = s; }}
    if(a >= 0 && a < 256 && q.bl[a] != s) {{ q.bp[a] = q.bl[a]; q.bl[a] = s; }}
}}
static long long ufa_q_before(long long l, long long p)
{{
    long long s = ufa_step_index;
    if(l >= 0 && l < s) return l;
    if(p >= 0 && p < s) return p;
    return -1;
}}
bool ufa_q_react(int cn, int n)
{{
    if(cn < 0 || cn >= 256) return false;
    ufa_q_rec &q = ufa_q_get(cn);
    long long u = ufa_q_before(q.dl, q.dp);
    return u >= 0 && ufa_step_index - u <= n;
}}
bool ufa_q_reactby(int cn, int a, int n)
{{
    if(cn < 0 || cn >= 256 || a < 0 || a >= 256) return false;
    ufa_q_rec &q = ufa_q_get(cn);
    long long u = ufa_q_before(q.bl[a], q.bp[a]);
    return u >= 0 && ufa_step_index - u <= n;
}}
void ufa_q_hit(int cn)
{{
    if(cn < 0 || cn >= 256) return;
    ufa_q_rec &q = ufa_q_get(cn); long long s = ufa_step_index;
    if(q.hlast == s) return;
    q.hlast = s; q.hn++;
    int o = 0;
    loopi(8) if(q.hr[i] < q.hr[o]) o = i;
    q.hr[o] = s;
}}
int ufa_q_hn(int cn) {{ return cn >= 0 && cn < 256 ? ufa_q_get(cn).hn : 0; }}
int ufa_q_hitsteps(int cn, int n, int cur)
{{
    // distinct smg hit steps in (now - n, now]. cur 1: the caller sits at an smg hit of this step, so the current step counts once
    // whether or not the tracker already saw it; cur 0: the current step counts only if an smg hit was tracked at it (a kill site,
    // reached after the killing hit's own damage site in the same call)
    if(cn < 0 || cn >= 256) return 0;
    ufa_q_rec &q = ufa_q_get(cn); long long s = ufa_step_index;
    int c = (cur || q.hlast == s) ? 1 : 0;
    loopi(8) {{ long long u = q.hr[i]; if(u >= 0 && u < s && u > s - n) c++; }}
    return c;
}}
void ufa_q_kill(int cn)
{{
    if(cn < 0 || cn >= 256) return;
    ufa_q_rec &q = ufa_q_get(cn); long long s = ufa_step_index;
    if(q.kl != s) {{ q.kp2 = q.kp; q.kp = q.kl; q.kl = s; }}
}}
long long ufa_q_prevkill(int cn, int which)
{{
    // the which-th most recent distinct smg kill step strictly before the current step (1 = the latest), or -1
    if(cn < 0 || cn >= 256) return -1;
    ufa_q_rec &q = ufa_q_get(cn); long long s = ufa_step_index;
    long long a[3] = {{ q.kl, q.kp, q.kp2 }};
    int k = 0;
    loopi(3) if(a[i] >= 0 && a[i] < s) {{ k++; if(k == which) return a[i]; }}
    return -1;
}}
void ufa_q_adv(int k, int cn, int link)
{{
    if(k < 0 || k >= 64 || cn < 0 || cn >= 256) return;
    ufa_q_get(cn);
    if(ufa_q_cn[k][cn] == link && ufa_q_cs[k][cn] < ufa_step_index) {{ ufa_q_cn[k][cn] = link + 1; ufa_q_cs[k][cn] = ufa_step_index; }}
}}
bool ufa_q_ready(int k, int cn, int n)
{{
    if(k < 0 || k >= 64 || cn < 0 || cn >= 256) return false;
    ufa_q_get(cn);
    return ufa_q_cn[k][cn] >= n && ufa_q_cs[k][cn] < ufa_step_index;
}}
bool ufa_q_once(int k, int cn)
{{
    if(k < 0 || k >= 64 || cn < 0 || cn >= 256) return false;
    ufa_q_get(cn);
    if(ufa_q_on[k][cn] == ufa_step_index) return false;
    ufa_q_on[k][cn] = ufa_step_index;
    return true;
}}"""
GQH = """extern bool ufa_qon();
extern long long ufa_q_step();
extern void ufa_q_reset(int cn);
extern void ufa_q_dmg(int cn, int a);
extern bool ufa_q_react(int cn, int n);
extern bool ufa_q_reactby(int cn, int a, int n);
extern void ufa_q_hit(int cn);
extern int ufa_q_hn(int cn);
extern int ufa_q_hitsteps(int cn, int n, int cur);
extern void ufa_q_kill(int cn);
extern long long ufa_q_prevkill(int cn, int which);
extern void ufa_q_adv(int k, int cn, int link);
extern bool ufa_q_ready(int k, int cn, int n);
extern bool ufa_q_once(int k, int cn);
extern void ufa_q_relpend(int cn, int weap);"""

# chain advances, per site, generated from each cause's prefix links (guarded by the cause's own id)
adv = {"hit": [], "kill": [], "reload": [], "switch": []}
for c in causes:
    k = c["q_slot"]
    for i, l in enumerate(c["q_prefix"]):
        t = l["type"]
        if t == "RQ_HITN":
            assert i == 0
            adv["hit"].append(f'if(ufa_bug("{c["id"]}") && weap == W_SMG && ufa_q_hn(cn) >= {int(l["n"])}) ufa_q_adv({k}, cn, {i});')
        elif t == "RQ_HIT":
            adv["hit"].append(f'if(ufa_bug("{c["id"]}") && weap == {WC[l["weapons"][0]]}) ufa_q_adv({k}, cn, {i});')
        elif t == "RQ_KILL":
            adv["kill"].append(f'if(ufa_bug("{c["id"]}") && weap == {WC[l["weapons"][0]]}) ufa_q_adv({k}, cn, {i});')
        elif t == "RQ_TREL":
            adv["reload"].append(f'if(ufa_bug("{c["id"]}") && (rp & (1 << {WC[l["weapons"][0]]}))) ufa_q_adv({k}, cn, {i});')
        elif t == "RQ_SW":
            adv["switch"].append(f'if(ufa_bug("{c["id"]}") && w == {WC[l["weapon"]]}) ufa_q_adv({k}, cn, {i});')
        else:
            raise ValueError(t)
GQB = ("// UFA repair round r18 (2026-12-07 night): the step boundary trackers. Called just before the hook's step counter advances, so\n"
       "// they read the same client state the stream reports for this step (weapselect, state) and store the step index the server\n"
       "// trackers use for every event of this step. RQ_SW: the weapon in hand becomes w (gate_sw's two branches, alive at the previous\n"
       "// boundary with another weapon, or dead there and w is not the spawn smg). RQ_TREL prefix: an emptied reload marked at\n"
       "// reloadevent in this step advances only if the agent is alive at the boundary.\n"
       "static int ufa_q_bw = -1, ufa_q_ba = 0, ufa_q_rp[256];\n"
       "void ufa_q_relpend(int cn, int weap) { if(cn >= 0 && cn < 256 && weap >= 0 && weap < 30) ufa_q_rp[cn] |= 1 << weap; }\n"
       "static void ufa_q_bset()\n"
       "{\n"
       "    gameent &p = *game::player1;\n"
       "    ufa_q_bw = p.weapselect; ufa_q_ba = p.state == CS_ALIVE ? 1 : 0;\n"
       "    loopi(256) ufa_q_rp[i] = 0;\n"
       "}\n"
       "static void ufa_q_bound()\n"
       "{\n"
       "    gameent &p = *game::player1;\n"
       "    int cn = p.clientnum, w = p.weapselect, a = p.state == CS_ALIVE ? 1 : 0;\n"
       "    if(a && cn >= 0 && cn < 256)\n"
       "    {\n"
       "        if((ufa_q_ba && ufa_q_bw != w) || (!ufa_q_ba && w != W_SMG))\n"
       "        {\n"
       "            " + "\n            ".join(adv["switch"]) + "\n"
       "        }\n"
       "        int rp = ufa_q_rp[cn];\n"
       "        if(rp)\n"
       "        {\n"
       "            " + "\n            ".join(adv["reload"]) + "\n"
       "        }\n"
       "    }\n"
       "    ufa_q_bw = w; ufa_q_ba = a;\n"
       "    loopi(256) ufa_q_rp[i] = 0;\n"
       "}")
J = "\n            "
sup = keep_sup + [
    {"id": "GUARD-Q", "file": "game/ufa_hook.cpp", "anchor": "static long long ufa_tick = 0;          // engine frames since reset", "where": "after", "block": GQ},
    {"id": "GUARD-QH", "file": "game/game.h", "anchor": "#define MAXNAMELEN 24", "where": "after", "block": GQH},
    {"id": "TRACK-Q-SPAWN", "file": "game/server.cpp", "anchor": SPAWN_AT, "where": "after",
     "block": "        if(ufa_qon() && ci->actortype == A_PLAYER) ufa_q_reset(ci->clientnum);"},
    {"id": "TRACK-Q-GEN", "file": "game/ufa_hook.cpp", "anchor": "                ufa_step_index = 0;", "where": "after",
     "block": "                if(ufa_qon()) { ufa_q_newgen(); ufa_q_bset(); }"},
    {"id": "GUARD-QB", "file": "game/ufa_hook.cpp", "anchor": "static int ufa_reset_lastmillis = 0;", "where": "after", "block": GQB},
    {"id": "TRACK-Q-BOUND", "file": "game/ufa_hook.cpp", "anchor": "                ufa_step_index++;", "where": "before",
     "block": "                if(ufa_qon()) ufa_q_bound();"},
    {"id": "TRACK-Q-HIT", "file": "game/server.cpp", "anchor": HIT_AT, "where": "before",
     "block": ("        if(ufa_qon() && m != v && realdamage > 0 && hitdealt(realflags) && m->clientnum >= 0 && m->clientnum < 256 && v->clientnum >= 0 && v->clientnum < 256)\n"
               "        {\n"
               "            if(m->actortype == A_PLAYER) ufa_q_dmg(m->clientnum, v->clientnum);\n"
               "            if(v->actortype == A_PLAYER)\n"
               "            {\n"
               "            int cn = v->clientnum;\n"
               "            if(weap == W_SMG) ufa_q_hit(cn);\n"
               "            " + J.join(adv["hit"]) + "\n"
               "            }\n"
               "        }")},
    {"id": "TRACK-Q-KILL", "file": "game/server.cpp", "anchor": KILL_AT, "where": "after",
     "block": ("                if(ufa_qon() && v->actortype == A_PLAYER && v->clientnum >= 0 && v->clientnum < 256)\n"
               "                {\n"
               "                int cn = v->clientnum;\n"
               "                if(weap == W_SMG) ufa_q_kill(cn);\n"
               "                " + "\n                ".join(adv["kill"]) + "\n"
               "                }")},
    {"id": "TRACK-Q-REL", "file": "game/server.cpp", "anchor": REL_AT, "where": "before",
     "block": ("        if(ufa_qon() && ci->actortype == A_PLAYER && oldammo == 0 && ammoadd > 0 && ci->clientnum >= 0 && ci->clientnum < 256)\n"
               "        {\n"
               "            ufa_q_relpend(ci->clientnum, weap);\n"
               "        }")},
]
R18 = "r18 2026-12-07 20:45: "
for c in causes:
    pre = [l["type"] for l in c["q_prefix"]]
    last = c["gate"]["links"][-1]["type"] if c["gate"]["type"] == "chain" else c["gate"]["type"]
    notes = []
    if "RQ_SW" in pre:
        notes.append("the switch link is read at the step boundary from the client state on both sides (a pickup or drop that selects the weapon now advances the patch as it passes the gate, L7arm coach g530727 e2 step 217)")
    if "RQ_TREL" in pre:
        notes.append("the emptied reload prefix link advances at the step boundary only when the agent is alive there, as the gate sees it")
    if c["oracle"]["type"] == "RQ_PTSD":
        notes.append("oracle RE_PTSX -> RQ_PTSD, the same field with the frozen KIL oracle's confound clause (steps where the agent dies are skipped; L7arm coach g530730 e2 step 707)")
    if notes:
        n = R18 + ", and ".join(notes)
        c["fix"] = (c.get("fix") + " | " if c.get("fix") else "") + n
        ADJ.append((c["id"], n))
spec["support"] = sup
spec["causes"] = causes
spec["plugins"] = src["plugins"] + ["ufa.adapters.red_eclipse.bugs.custom_2026_12_07r"]
spec["_note"] = src["_note"] + (" Round 18 (2026-12-07 night, repair round, rulings 3, 4 and 8): exact step gates and patches, own channel per"
                                " cause, switch and reload prefix links read at the step boundary, see bugs-work/repair/gen_spec_r18.py.")
out = BUGS / "armed_set-2026-12-07-r18.json"
out.write_text(json.dumps(spec, indent=1), encoding="utf-8")
(ROOT / "bugs-work" / "repair" / "adjustments-r18.json").write_text(json.dumps(ADJ, indent=1), encoding="utf-8")
print("wrote", out, "causes", len(causes), {l: sum(1 for c in causes if c["class"] == l) for l in ("R", "P", "RP")},
      "complex", {l: sum(1 for c in causes if c["class"] == l and c["tier"] == "C") for l in ("R", "P", "RP")})
