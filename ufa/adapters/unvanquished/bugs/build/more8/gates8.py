"""gates8.py: the UN8 candidate causes. One table, read by the spec generator (C++ patch predicate and Python gate come from the SAME
expression string), by the rate scripts and by the mirror. Expression syntax: feature names of un8.Tracker joined by && and ||,
integer comparisons on no feature (all thresholds live inside the features). Order = bit number in the symptom code word.

kind and tier are the DESIGN labels (BUG-LABEL-RULE-2026-12-07), written before any run of a patched build.
"""
CAUSES = [
    # id, kind, tier, gate, family
    ("UN8-R01", "R", "simple", "H && far", "distance"),
    ("UN8-R02", "R", "simple", "H && run", "own speed"),
    ("UN8-R03", "R", "simple", "H && air", "airborne"),
    ("UN8-R04", "R", "simple", "K && burst", "kill, hit window"),
    ("UN8-R05", "R", "simple", "K && react", "kill, reaction window"),
    ("UN8-R06", "R", "simple", "K && tmove", "kill, target motion"),
    ("UN8-R07", "R", "simple", "K && jog", "kill, own speed"),
    ("UN8-R08", "R", "complex", "H && mid && jog", "distance, own speed"),
    ("UN8-R09", "R", "complex", "H && burst && jog", "hit window, own speed"),
    ("UN8-R10", "R", "complex", "H && far && tmove", "distance, target motion"),
    ("UN8-R11", "R", "complex", "H && react && burst", "reaction window, hit window"),
    ("UN8-R12", "R", "complex", "H && react && jog", "reaction window, own speed"),
    ("UN8-R13", "R", "complex", "K && mid && tmove", "kill, distance, target motion"),
    ("UN8-R14", "R", "complex", "H && air && mid", "airborne, distance"),
    ("UN8-P01", "P", "complex", "RDONE", "reload"),
    ("UN8-P02", "P", "complex", "RDONE && rl2", "reload"),
    ("UN8-P03", "P", "simple", "DRY", "magazine counter"),
    ("UN8-P04", "P", "complex", "H && rl", "reloaded rifle"),
    ("UN8-P05", "P", "complex", "K && rl", "reloaded rifle"),
    ("UN8-P06", "P", "simple", "REFILL", "armoury refill"),
    ("UN8-P07", "P", "complex", "REFILLC", "armoury refill"),
    ("UN8-P08", "P", "simple", "H && evo", "evolved opponent"),
    ("UN8-P09", "P", "simple", "K && evo", "evolved opponent"),
    ("UN8-P10", "P", "simple", "HB", "blaster"),
    ("UN8-P11", "P", "simple", "KB", "blaster"),
    ("UN8-P12", "P", "simple", "H && low", "magazine counter"),
    ("UN8-P13", "P", "complex", "EMPTY", "magazine counter"),
    ("UN8-RP01", "RP", "complex", "H && rl && mid", "reloaded rifle"),
    ("UN8-RP02", "RP", "complex", "H && rl && burst", "reloaded rifle"),
    ("UN8-RP03", "RP", "complex", "H && rl && jog", "reloaded rifle"),
    ("UN8-RP04", "RP", "complex", "H && fresh", "reload"),
    ("UN8-RP05", "RP", "complex", "H && rl && tmove", "reloaded rifle"),
    ("UN8-RP06", "RP", "simple", "H && evo && mid", "evolved opponent"),
    ("UN8-RP07", "RP", "simple", "H && evo && burst", "evolved opponent"),
    ("UN8-RP08", "RP", "simple", "H && evo && jog", "evolved opponent"),
    ("UN8-RP09", "RP", "simple", "H && evo && react", "evolved opponent"),
    ("UN8-RP10", "RP", "simple", "H && low && mid", "magazine counter"),
    ("UN8-RP11", "RP", "simple", "H && low && burst", "magazine counter"),
    ("UN8-RP12", "RP", "simple", "HB && mid", "blaster"),
    ("UN8-RP13", "RP", "simple", "K && evo && mid", "evolved opponent"),
]
IDS = [c[0] for c in CAUSES]
KIND = {c[0]: c[1] for c in CAUSES}
TIER = {c[0]: c[2] for c in CAUSES}
GATE = {c[0]: c[3] for c in CAUSES}
BIT = {c[0]: i for i, c in enumerate(CAUSES)}


def py_expr(g):
    return g.replace("&&", " and ").replace("||", " or ")


def c_expr(g):
    import re
    return re.sub(r"[A-Za-z_][A-Za-z_0-9]*", lambda m: "ufa8." + m.group(0), g)


_code = {i: compile(py_expr(g), i, "eval") for i, g in GATE.items()}


def gates_of(F, ids=None):
    """ids whose gate holds on the feature dict F"""
    return [i for i in (ids or IDS) if eval(_code[i], {}, F)]


def code_of(F, armed):
    c = 0
    for i in armed:
        if eval(_code[i], {}, F):
            c |= 1 << BIT[i]
    return c
