"""Scripted route finder for hook/capture.py. Not part of what the policy sees."""
import collections, json, math, sys
from ufa.contract import Action, wrap_deg

BOX = [-95, 195, -70, 100]
CELL = 0.5

def grid(ad, y, doors):
    r = ad._ch.request({"cmd": "grid", "b": BOX[:4] + [y, CELL]})
    rows = [list(s) for s in r["rows"]]
    for d in doors:
        (cx, _, cz), (sx, _, sz) = d["pos"], d["size"]
        for iz, row in enumerate(rows):
            for ix in range(len(row)):
                x, z = BOX[0] + ix * CELL, BOX[2] + iz * CELL
                wx, wz = (1.3, sz / 2 + .4) if sx > sz else (sx / 2 + .4, 1.3)
                if abs(x - cx) <= wx and abs(z - cz) <= wz:
                    row[ix] = "."
    return rows

def bfs(rows, s, t):
    w, h = len(rows[0]), len(rows)
    def cell(p): return (int(round((p[0] - BOX[0]) / CELL)), int(round((p[1] - BOX[2]) / CELL)))
    a, b = cell(s), cell(t)
    def free(c): return 0 <= c[0] < w and 0 <= c[1] < h and rows[c[1]][c[0]] == "."
    if not free(a):
        a = min(((x, y) for x in range(a[0]-6, a[0]+7) for y in range(a[1]-6, a[1]+7) if free((x, y))), key=lambda c: abs(c[0]-a[0])+abs(c[1]-a[1]))
    if not free(b):
        b = min(((x, y) for x in range(b[0]-10, b[0]+11) for y in range(b[1]-10, b[1]+11) if free((x, y))), key=lambda c: abs(c[0]-b[0])+abs(c[1]-b[1]))
    prev = {a: None}; q = collections.deque([a])
    while q:
        c = q.popleft()
        if c == b: break
        for dx, dy in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)):
            n = (c[0]+dx, c[1]+dy)
            if n in prev or not free(n): continue
            if dx and dy and not (free((c[0]+dx, c[1])) and free((c[0], c[1]+dy))): continue
            prev[n] = c; q.append(n)
    if b not in prev: return None
    p = []; c = b
    while c: p.append(c); c = prev[c]
    p.reverse()
    return [(BOX[0] + c[0]*CELL, BOX[2] + c[1]*CELL) for c in p[::4]] + [(BOX[0] + b[0]*CELL, BOX[2] + b[1]*CELL)]

class Runner:
    def __init__(s, ad, log=True):
        s.ad, s.o, s.acts, s.log, s.seen = ad, None, [], log, []
    def st(s, a):
        s.acts.append(a.encode()); s.o, ev = s.ad.step(a); o = s.o
        s.seen += ev
        for e in ev:
            if s.log and e["type"] != "weapon_fired":
                print(o["tick"], e["type"], e["source"], e["target"], e["amount"], e["detail"], "hp", round(o["self"]["hp"], 1), "ammo", o["self"]["ammo_mag"], [round(x, 1) for x in o["self"]["pos"]])
        return o
    def turn_code(s, dy):
        return 3 if dy > 18 else 1 if dy > 4.6 else 4 if dy < -18 else 2 if dy < -4.6 else 0
    def go(s, tx, ty, radius=0.7, abort=None):
        best, stuck = None, 0
        while True:
            p = s.o["self"]["pos"]; d = math.hypot(tx - p[0], ty - p[1])
            if d < radius: return True
            if best is None or d < best - .05: best, stuck = d, 0
            else: stuck += 1
            if stuck > 45: print("stuck at", p, "for", tx, ty); return False
            dy = wrap_deg(math.degrees(math.atan2(ty - p[1], tx - p[0])) - s.o["self"]["yaw_deg"])
            s.st(Action(move=1 if abs(dy) < 35 else 0, turn=s.turn_code(dy)))
            if s.o["episode"]["done"]: return False
            if abort and abort(s.o): return False
    def follow(s, path, abort=None):
        for x, y in path[1:]:
            if not s.go(x, y, abort=abort): return False
        return True
    def aim_err(s, c):
        o = s.o; e = o["extra"]["eye"]
        dy = wrap_deg(math.degrees(math.atan2(c[1]-e[1], c[0]-e[0])) - o["self"]["yaw_deg"])
        dp = math.degrees(math.atan2(c[2]-e[2], math.hypot(c[0]-e[0], c[1]-e[1]))) - o["self"]["pitch_deg"]
        return dy, dp
    def shoot(s, aid, maxs=120):
        for _ in range(maxs):
            a = next((x for x in s.o["actors"] if x["id"] == aid), None)
            if a is None or s.o["episode"]["done"]: return
            dy, dp = s.aim_err(a["centre"])
            s.st(Action(turn=s.turn_code(dy), pitch=1 if dp > 4.6 else 2 if dp < -4.6 else 0, fire=1 if abs(dy) < 6 and abs(dp) < 8 else 0))
