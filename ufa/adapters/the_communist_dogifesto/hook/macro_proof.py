# No teleport, rendering off: the shipped way out of the first room. Break the vent grate with the
# start pipe, crawl the duct, reach a real enemy and fight it.
import sys, json, math, collections
sys.path.insert(0, r'C:\Users\wasif\Documents\GitHub\thesis-env-eval')
from ufa.adapters.the_communist_dogifesto.adapter import CommunistDogifestoAdapter as A
from ufa.contract import Action, wrap_deg
OUT = {}
a = A()
a.launch(1, {"log_path": r"D:\fps-slr\adapters\work\R60082\dev\game_macro.log", "debug_validate": True,
          "start_weapon": True})


_log = []
_step = a.step


def _logged(act):
    _log.append([act.move, act.turn, act.pitch, act.fire, act.jump, act.crouch, act.reload, act.use,
                 act.next_weapon])
    return _step(act)


a.step = _logged


def aim(o, tgt, tol=4.6):
    s = o['self']; p = s['pos']; e = p[2] + o['extra']['eye_height_now']
    dx, dy, dz = tgt[0]-p[0], tgt[1]-p[1], tgt[2]-e
    wy = math.degrees(math.atan2(dy, dx)); wp = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
    ey = wrap_deg(wy - s['yaw_deg']); ep = wp - s['pitch_deg']
    t = 3 if ey > 14 else 4 if ey < -14 else 1 if ey > tol else 2 if ey < -tol else 0
    pi = 1 if ep > tol else 2 if ep < -tol else 0
    return t, pi, abs(ey), abs(ep)


def goto(o, x, y, maxs=120, crouch=0):
    for i in range(maxs):
        p = o['self']['pos']
        if math.hypot(x-p[0], y-p[1]) < 0.5:
            return o, True
        t, _, ey, _ = aim(o, [x, y, p[2]+0.45])
        pit = o['self']['pitch_deg']
        o, _ = a.step(Action(move=1 if ey < 25 else 0, turn=t, crouch=crouch,
                             pitch=2 if pit > 5 else 1 if pit < -5 else 0))
    return o, False


try:
    o = a.reset(1)
    d = a._cmd('dump')
    p = o['self']['pos']
    print('grates near', sorted([(round(math.dist(g[1:4], p), 1), g) for g in d['grates']])[:6], len(d['grates']))
    json.dump(d['grates'], open(r'D:\fps-slr\adapters\work\R60082\dev\grates.json', 'w'))
    g = min(d['grates'], key=lambda g: math.dist(g[1:4], p))
    gp = g[1:4]
    # stand in front of the grate
    o, ok = goto(o, gp[0], max(gp[1] + 1.2, 4.6))
    print('near grate', ok, o['self']['pos'], gp)
    n0 = len(d['grates'])
    gone = False
    for i in range(80):
        t, pi, ey, ep = aim(o, gp, 3)
        o, ev = a.step(Action(turn=t, pitch=pi, fire=1 if ey < 8 and ep < 8 and i % 6 == 0 else 0))
        if i % 6 == 5:
            dd = a._cmd('dump')
            if len(dd['grates']) < n0:
                gone = True
                print('grate broken at', i, [e for e in ev])
                break
    OUT['grate_broken_no_teleport'] = gone
    print('broken', gone, o['self']['pos'], o['self']['pitch_deg'])
    if gone:
        # crawl: walk at the grate, crouched, then along the duct to the west
        path = [(gp[0], 3.4), (gp[0], 3.0)]
        for x, y in path:
            o, ok = goto(o, x, y, 60, crouch=1)
            print('wp', x, y, ok, o['self']['pos'], o['self']['crouched'])
        for x in (52, 50, 49.0):
            o, ok = goto(o, x, 3.0, 80, crouch=1)
            print('duct', x, ok, o['self']['pos'])
        g2 = [49.0, 4.06, 34.5]
        n1 = len(a._cmd('dump')['grates'])
        gone2 = False
        for i in range(80):
            t, pi, ey, ep = aim(o, g2, 3)
            o, ev = a.step(Action(turn=t, pitch=pi, crouch=1, fire=1 if ey < 8 and ep < 8 and i % 6 == 0 else 0))
            if i % 6 == 5 and len(a._cmd('dump')['grates']) < n1:
                gone2 = True
                break
        print('second grate', gone2, o['self']['pos'])
        OUT['second_grate'] = gone2
        o, ok = goto(o, 49.0, 5.6, 40, crouch=1)
        print('room', ok, o['self']['pos'])
        for _ in range(4):
            o, _e = a.step(Action())
        o, ok = goto(o, 47.0, 8.5, 60)
        print('corridor', ok, o['self']['pos'], o['self']['crouched'])
        c = collections.Counter()
        from ufa.aim import ActionResolver
        res = ActionResolver(a, seed=1).configure(a.capabilities())
        res.reset(1)
        th = []
        for i in range(500):
            live = [x for x in o['actors'] if x['alive'] and x['los']]
            if not live:
                o, ok = goto(o, 47.0, 17.0, 3)
                continue
            tgt = min(live, key=lambda x: math.dist(x['pos'], o['self']['pos']))
            dist = math.dist(tgt['pos'], o['self']['pos'])
            act = res(Action(move=1 if dist > 1.4 else 0, aim=1), o)
            o, ev = a.step(act)
            for e in ev:
                c[e['type']] += 1
                if e['type'] in ('hit', 'kill', 'death'):
                    print(i, e['type'], e['target'], e['amount'], e['detail'], e['source'], res.macro.last)
            if o['episode']['done']:
                print('done', o['episode'])
                break
            if c['kill'] >= 2:
                break
        print(c, dict(res.macro.counters))
        OUT['macro_fight'] = dict(c); OUT['macro_counters'] = dict(res.macro.counters)
        OUT['fight_no_teleport'] = dict(c)
    print(o['self']['pos'], o['self']['hp'], 'steps at game s', o['game_time_s'])
finally:
    a.close()
    json.dump(OUT, open(r'D:\fps-slr\adapters\work\R60082\dev\t_macro.json', 'w'), indent=1)
    json.dump(_log, open(r'D:\fps-slr\adapters\work\R60082\dev\t_macro_actions.json', 'w'))
