"""apply10.py SRC_DIR: insert the NX10 guarded blocks into a COPY of the hooked engine source (sv_main.c, ufa_hook.c) and
strip them again. Every block is whole lines between "// UFA-BUG NX10 BEGIN" and "// UFA-BUG NX10 END".

  python3 apply10.py apply DIR     insert (refuses if a block is already there)
  python3 apply10.py strip DIR OUT  write the stripped sv_main.c and ufa_hook.c to OUT (strip proof input)
"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
B, E = "// UFA-BUG NX10 BEGIN", "// UFA-BUG NX10 END"


def blk(code):
    return [B + "\n", "#ifdef UFA_NX10\n"] + [l + "\n" for l in code] + ["#endif\n", E + "\n"]


TAP_HEADER = ["void NX10_Reset (void); void NX10_NoteStepCmd (void); void NX10_NoteHit (int i);",
              "void NX10_NoteKill (int i, int direct); void NX10_StepEnd (int is_reset);"]
HIT = 'ev_add("hit", "\\"self\\"", tgt, d, 1, "null");'
KILL = 'ev_add("kill", "\\"self\\"", tgt, 1, 1, vict_direct[i] ? "\\"direct\\"" : "\\"pushed_into_hazard\\"");'


def apply(d):
    hook = open(os.path.join(d, "ufa_hook.c")).read().split("\n")
    if any(B in l for l in hook):
        sys.exit("ufa_hook.c already patched")
    lines = [l + "\n" for l in hook[:-1]] + ([hook[-1]] if hook[-1] else [])

    def find(text, start=0, unique=True):
        idx = [i for i, l in enumerate(lines) if l.strip() == text and i >= start]
        if not idx or (unique and len(idx) != 1):
            sys.exit(f"anchor {text!r}: {len(idx)} matches")
        return idx[0]
    # step end: inside UFA_FrameBegin, case M_STEP, the write_state("ok"); reply(); that follows "ufa_frames++;" / "return;" / "}"
    fb = find("void UFA_FrameBegin (void)")
    se = find('write_state("ok"); reply();', start=fb, unique=False)
    rs = find("static int reset_frame (void)")
    ev = find("ufa_ev_len = 0; ufa_ev[0] = 0; ufa_ev_n = 0;", start=rs, unique=False)
    if not (rs < ev < fb) or lines[ev + 1].strip() != 'write_state("ok"); reply();':
        sys.exit("reset_frame anchor not as expected")
    cs = find("static void cmd_step (const char *args)")
    ms = find("mode = M_STEP;", start=cs, unique=False)
    if lines[ms - 1].strip() != "frames_left = UFA_FRAMES;":
        sys.exit("cmd_step anchor not as expected")
    cr = find("static void cmd_reset (const char *args)")
    ct = find("clear_trackers();", start=cr, unique=False)
    ins = {}   # line index -> lines inserted BEFORE (b) or AFTER (a)
    ins[find("#undef vsnprintf")] = ("a", TAP_HEADER)
    ins[find(HIT)] = ("a", ["NX10_NoteHit(i);"])
    ins[find(KILL)] = ("a", ["NX10_NoteKill(vict[i], vict_direct[i]);"])
    ins[ms] = ("a", ["NX10_NoteStepCmd();"])
    ins[ct] = ("a", ["NX10_Reset();"])
    ins[ev] = ("a", ["NX10_StepEnd(1);"])
    ins[se] = ("b", ["NX10_StepEnd(0);"])
    out = []
    for i, l in enumerate(lines):
        if i in ins and ins[i][0] == "b":
            out += blk(ins[i][1])
        out.append(l)
        if i in ins and ins[i][0] == "a":
            out += blk(ins[i][1])
    open(os.path.join(d, "ufa_hook.c"), "w").write("".join(out))
    sv = open(os.path.join(d, "sv_main.c")).read()
    if B in sv:
        sys.exit("sv_main.c already patched")
    block = open(os.path.join(HERE, "nx10_block.c")).read()
    if not sv.endswith("\n"):
        sys.exit("sv_main.c does not end with a newline")
    open(os.path.join(d, "sv_main.c"), "w").write(sv + block)
    print("applied: ufa_hook.c", len(ins), "taps; sv_main.c block", block.count("\n"), "lines")


def strip(d, outd):
    os.makedirs(outd, exist_ok=True)
    for f in ("ufa_hook.c", "sv_main.c"):
        res, on = [], False
        for l in open(os.path.join(d, f)).read().split("\n"):
            if l.strip().startswith(B):
                on = True
                continue
            if l.strip().startswith(E):
                on = False
                continue
            if not on:
                res.append(l)
        open(os.path.join(outd, f), "w").write("\n".join(res))
    print("stripped to", outd)


if __name__ == "__main__":
    if sys.argv[1] == "apply":
        apply(sys.argv[2])
    else:
        strip(sys.argv[2], sys.argv[3])
