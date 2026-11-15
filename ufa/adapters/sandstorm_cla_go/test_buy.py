"""Unit tests of the opt in armour purchase (config key ``buy``), Round 2 handicap fix, as reworked
by the student decision of 2026-11-15 "Buy armour only, keep the pistol".

No game is launched. Four layers are checked.

1. The config key. Absent, empty or False gives no purchase. Only the shipped armour items
   (``kevlar``, ``helmet``) are accepted, every weapon id and any other id is refused at launch,
   and the accepted list is checked against the shipped shop tables.
2. Key off is the HEAD adapter. The HEAD file is loaded with ``git show`` and both adapters are
   driven with the same fake page: the sent expressions, the observations and the capabilities
   are identical, with the fix groups off and on.
3. Key on. ``reset`` sends exactly the census expression and returns the unchanged spawn state.
   The purchase is made at the first step at which the game's own ``canBuy`` holds, and only once.
   A weapon change refuses with an error.
4. The page expression, run in Node against the game's OWN ``buyState``, ``buy``, ``giveWeapon``,
   the comp mode's ``canBuy`` and ``buyTimeLeft`` and the weapon tables, read from the pristine
   clone (read only). Skipped when Node or the clone is missing.

    python -m unittest ufa.adapters.sandstorm_cla_go.test_buy -v
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ufa.adapters.sandstorm_cla_go import adapter as A
from ufa.contract import Action

PRISTINE_JS = Path(r"D:\fps-slr\games\R49872-sandstorm-cla-go\src\js")
REPO = Path(__file__).resolve().parents[3]
ADAPTER_REL = "ufa/adapters/sandstorm_cla_go/adapter.py"


def raw_state(weapon: str = "usp", money: int = 800, armor: int = 0, events: list | None = None,
              phase: str = "freeze") -> dict:
    return {
        "frame": 0, "gtime": 0.0, "over": False, "reason": None, "weapon": weapon, "ammo": 12,
        "reserve": 24, "mode": "comp", "phase": phase, "round": 1, "timeLeft": 8, "frozen": True,
        "inSite": False, "inBuyZone": True, "bomb": None, "kills": 0, "deaths": 0,
        "score": {"CT": 0, "T": 0}, "items": [],
        "player": {"pos": [0.0, 0.0, -38.0], "vel": [0.0, 0.0, 0.0], "team": "CT", "yaw": 0.0, "pitch": 0.0,
                   "hp": 100, "armor": armor, "alive": True, "ducked": False, "fov": 73.74, "eye": 1.6256,
                   "money": money, "helmet": False, "sliding": False, "onGround": True, "scoped": 0,
                   "planting": False, "defusing": False, "sprinting": False, "slot": "secondary",
                   "needsRelease": True, "hasC4": False, "hasDefuser": False, "reloading": False,
                   "aspect": 1.7778},
        "actors": [],
        "events": events if events is not None else [],
    }


class FakeCDP:
    """Replies are taken in order; the last one repeats."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.sent: list[str] = []

    def eval(self, expr: str, timeout: float = 60.0):
        self.sent.append(expr)
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


BASE_CFG = {"max_steps": 0, "width": 1280, "height": 720, "mode": "comp", "team": "CT",
            "diff": "normal", "size": 5, "skip_freeze": False, "end_on_death": True}


def make(config: dict, *replies: str, module=A):
    a = module.SandstormClaGoAdapter()
    a.config = {**BASE_CFG, **config}
    a._fix = module.enabled_groups(config)
    if hasattr(module, "buy_items"):
        a._buy = module.buy_items(config)
    cdp = FakeCDP(*replies)
    a._cdp = cdp
    return a, cdp


RESET_OPTS = {"seed": 7, "mode": "comp", "team": "CT", "diff": "normal", "size": 5,
              "skip_freeze": False, "end_on_death": True}
CENSUS_RESET = f"JSON.stringify(__ufa.reset({json.dumps(RESET_OPTS)}))"
ROUND_START = [{"type": "round_start", "frame": 0, "source": None, "target": None, "amount": None,
                "detail": {"reset": True, "mode": "comp", "team": "CT"}}]


def bought(item="kevlar", ok=True, s_after="usp"):
    return {"id": item, "ok": ok, "state_ok": ok, "money_before": 800, "money_after": 150 if ok else 800,
            "secondary_before": "usp", "secondary_after": s_after, "primary_before": None,
            "primary_after": None, "armor": 100 if ok else 0, "helmet": False, "phase": "freeze"}


#: The comparison base (auditor relay 2026-11-15 section 3 item 3, "compare with the pin commit, not with HEAD").
#: 261bdc5e is the last commit whose adapter.py (LF 841abd33...) precedes the buy change, which 58f946c4 committed
#: (LF 67694094..., the pin of the cleared verdict). The Round 0 census pin 235d8688 (LF 017a6ed7...) predates the
#: adapter fix groups and cannot be loaded by these tests. Which commit the auditor meant is a question back.
PIN_COMMIT = "261bdc5eae5f8e1c3acbad6c4c4bc798ac39bab5"


def load_head_module():
    """The adapter as committed at the pin commit, loaded under its own module name."""
    git = shutil.which("git")
    if git is None:
        raise unittest.SkipTest("git missing")
    r = subprocess.run([git, "-C", str(REPO), "show", f"{PIN_COMMIT}:{ADAPTER_REL}"], capture_output=True)
    if r.returncode != 0:
        raise unittest.SkipTest("HEAD adapter not readable: " + r.stderr.decode(errors="replace"))
    tmp = Path(tempfile.mkdtemp(prefix="sandstorm_head_"))
    f = tmp / "sandstorm_head_adapter.py"
    f.write_bytes(r.stdout)
    spec = importlib.util.spec_from_file_location("sandstorm_head_adapter", f)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sandstorm_head_adapter"] = mod
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ 1. the config key
class ConfigKey(unittest.TestCase):
    def test_off_values(self):
        for cfg in (None, {}, {"buy": None}, {"buy": []}, {"buy": False}, {"buy": ""}):
            self.assertEqual(A.buy_items(cfg), [], cfg)

    def test_on_values(self):
        self.assertEqual(A.buy_items({"buy": ["kevlar"]}), ["kevlar"])
        self.assertEqual(A.buy_items({"buy": "kevlar"}), ["kevlar"])
        self.assertEqual(A.buy_items({"buy": ["helmet"]}), ["helmet"])
        self.assertEqual(A.buy_items({"buy": ["kevlar", "helmet"]}), ["kevlar", "helmet"])

    def test_refuses_every_weapon_and_other_id(self):
        for bad in (["deagle"], ["usp"], ["glock"], ["m4a4"], ["ak47"], ["awp"], ["mp9"],
                    ["he"], ["flash"], ["smoke"], ["defuser"], ["kevlar", "deagle"],
                    ["rocket"], ["c4"], ["knife"], ["kevlar", "x');alert(1);//"]):
            with self.assertRaises(ValueError) as cm:
                A.buy_items({"buy": bad})
            self.assertIn("buy armour only, keep the pistol", str(cm.exception))

    def test_launch_refuses_before_any_process(self):
        a = A.SandstormClaGoAdapter()
        with self.assertRaises(ValueError):
            a.launch(1, {"buy": ["deagle"]})
        self.assertIsNone(a._procs)
        self.assertIsNone(a._cdp)

    def test_armour_ids_are_the_shipped_shop_armour(self):
        src = PRISTINE_JS / "weapons.js"
        if not src.exists():
            self.skipTest("pristine clone not present")
        text = src.read_text(encoding="utf-8")
        equip = text[text.index("const EQUIP = {"):]
        equip = equip[:equip.index("};")]
        prices = {m.group(1): int(m.group(2))
                  for m in re.finditer(r"(\w+): \{ id: '\w+', name: '[^']*', price: (\d+)", equip)}
        self.assertEqual(set(prices), {"kevlar", "helmet", "defuser"})
        self.assertEqual((prices["kevlar"], prices["helmet"]), (650, 1000))
        menu = text[text.index("const BUY_MENU"):]
        menu = menu[:menu.index("];")]
        for item in A.ARMOUR_ITEMS:
            self.assertIn(f"'{item}'", menu)                       # sold in the shipped shop
        self.assertNotIn("defuser", A.ARMOUR_ITEMS)                # not armour
        game = (PRISTINE_JS / "game.js").read_text(encoding="utf-8")
        self.assertIn("for (const a of g.actors) { a.money = 800; a.stripForNewGame(); }", game)
        self.assertLessEqual(prices["kevlar"], 800)                # affordable at the start
        self.assertGreater(prices["helmet"], 800)                  # not affordable at the start


# ------------------------------------------------------------------ 2. key off equals HEAD
class KeyOffEqualsHead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.H = load_head_module()

    def drive(self, module, config):
        replies = [json.dumps(raw_state(events=ROUND_START))] + [
            json.dumps(raw_state(phase="live")) for _ in range(4)]
        a, cdp = make(config, *replies, module=module)
        obs = [a.reset(7)]
        for act in (Action(), Action(move=1, fire=True), Action(turn=2, crouch=True), Action(look=(3.0, -1.0))):
            obs.append(a.step(act))
        return cdp.sent, obs, a.capabilities()

    def test_sent_obs_and_caps_identical(self):
        for cfg in ({}, {"buy": None}, {"buy": []}, {"buy": False},
                    {"ufa_adapter_fixes": True}, {"ufa_adapter_fixes": ["events"]},
                    {"ufa_adapter_fixes": ["items", "scale", "events", "aim_target"], "buy": []}):
            with self.subTest(cfg=cfg):
                new = self.drive(A, cfg)
                head = self.drive(self.H, {k: v for k, v in cfg.items() if k != "buy"})
                self.assertEqual(new[0], head[0])
                self.assertEqual(new[1], head[1])
                self.assertEqual(new[2], head[2])
                self.assertEqual(new[0][0], CENSUS_RESET)

    def test_head_has_no_buy_and_new_init_is_off(self):
        self.assertFalse(hasattr(self.H, "buy_items"))
        a = A.SandstormClaGoAdapter()
        self.assertEqual((a._buy, a._buy_pending, a.buy_log), ([], False, []))


# ------------------------------------------------------------------ 3. key on
class KeyOn(unittest.TestCase):
    def test_reset_is_the_census_reset(self):
        a_on, cdp_on = make({"buy": ["kevlar"]}, json.dumps(raw_state(events=ROUND_START)))
        a_off, cdp_off = make({}, json.dumps(raw_state(events=ROUND_START)))
        self.assertEqual(a_on.reset(7), a_off.reset(7))
        self.assertEqual(cdp_on.sent, [CENSUS_RESET])
        self.assertEqual(cdp_on.sent, cdp_off.sent)
        self.assertTrue(a_on._buy_pending)
        self.assertEqual(a_on.buy_log, [])

    def test_first_step_buys_then_plain_steps(self):
        r0 = json.dumps(raw_state(events=ROUND_START))
        r1 = json.dumps({"raw": raw_state(money=150, armor=100), "buy": [bought()], "open": True})
        r2 = json.dumps(raw_state(money=150, armor=100))
        a, cdp = make({"buy": ["kevlar"]}, r0, r1, r2)
        a.reset(7)
        obs, _ = a.step(Action(move=1))
        act = Action(move=1)
        plain = {"move": act.move, "dyaw": 0.0, "dpitch": 0.0, "fire": act.fire, "jump": act.jump,
                 "crouch": act.crouch, "reload": act.reload, "use": act.use, "next_weapon": act.next_weapon}
        self.assertEqual(cdp.sent[1], A.buy_step_expr(plain, ["kevlar"]))   # same action as a plain step
        self.assertIn("var s=__ufa.step(" + json.dumps(plain) + ");", cdp.sent[1])
        self.assertIn("g.buy(P,id,true)", cdp.sent[1])
        self.assertIn("md.canBuy(P)", cdp.sent[1])
        self.assertEqual(obs["self"]["armor"], 100)
        self.assertEqual(obs["self"]["weapon"], "usp")
        self.assertNotIn("buy", obs["extra"])                   # no new observation key
        self.assertFalse(a._buy_pending)
        self.assertEqual((a.buy_log[0]["id"], a.buy_log[0]["ok"], a.buy_log[0]["step"]), ("kevlar", True, 0))
        a.step(Action())
        self.assertTrue(cdp.sent[2].startswith("JSON.stringify(__ufa.step("))   # bought once only
        a.reset(8)                                              # next episode buys again
        self.assertTrue(a._buy_pending)

    def test_waits_while_buy_period_can_still_come(self):
        r0 = json.dumps(raw_state())
        wait = json.dumps({"raw": raw_state(), "buy": None, "open": True})
        r2 = json.dumps({"raw": raw_state(money=150, armor=100), "buy": [bought()], "open": True})
        a, cdp = make({"buy": ["kevlar"]}, r0, wait, r2)
        a.reset(7)
        a.step(Action())
        self.assertTrue(a._buy_pending)
        a.step(Action())
        self.assertFalse(a._buy_pending)
        self.assertEqual(a.buy_log[0]["step"], 1)

    def test_missed_when_buy_period_is_gone(self):
        a, cdp = make({"buy": ["kevlar"]}, json.dumps(raw_state()),
                      json.dumps({"raw": raw_state(), "buy": None, "open": False}),
                      json.dumps(raw_state()))
        a.reset(7)
        a.step(Action())
        self.assertFalse(a._buy_pending)
        self.assertEqual(a.buy_log, [{"id": "kevlar", "ok": False, "missed": True, "step": 0}])
        a.step(Action())
        self.assertTrue(cdp.sent[2].startswith("JSON.stringify(__ufa.step("))

    def test_weapon_change_refuses(self):
        a, _ = make({"buy": ["kevlar"]}, json.dumps(raw_state()),
                    json.dumps({"raw": raw_state(), "buy": [bought(s_after="deagle")], "open": True}))
        a.reset(7)
        with self.assertRaises(RuntimeError):
            a.step(Action())

    def test_caps_marked(self):
        a, _ = make({"buy": ["kevlar"]}, "{}")
        caps = a.capabilities()
        self.assertEqual(caps["buy"]["items"], ["kevlar"])
        self.assertEqual(caps["buy"]["version"], A.BUY_VERSION)
        self.assertIn("No weapon is bought", caps["notes"])
        from ufa.base import validate_capabilities
        self.assertEqual(validate_capabilities(caps), [])


# ------------------------------------------------------------------ 4. Node, shipped code
NODE_HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const dir = process.argv[2], expr = fs.readFileSync(process.argv[3], 'utf8');
const scen = JSON.parse(process.argv[4]);
const game = fs.readFileSync(dir + '/game.js', 'utf8'), actor = fs.readFileSync(dir + '/actor.js', 'utf8');
function cut(src, a, b) { const i = src.indexOf(a), j = src.indexOf(b, i); if (i < 0 || j < 0) throw new Error('marker ' + a); return src.slice(i, j); }
const buyMethods = cut(game, '  buyState(a, id) {', '  botBuy(a) {');
const giveWeapon = cut(actor, '  giveWeapon(id) {', '  stripForNewGame() {');
const lines = game.split('\n');
const canBuyLine = lines.find(l => l.includes('canBuy(a)') && l.includes('inBuyZone'));
const buyTimeLine = lines.find(l => l.includes('buyTimeLeft()') && l.includes('buyWindow'));
const ctx = { console, Math, JSON, U: 1 };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(dir + '/weapons.js', 'utf8') + `
;var HUD = { buyOpen: true, closeBuy(){ this.buyOpen = false; }, moneyFlash(){} };
var Sound = { play(){} };
class TestGame { constructor(){ this.drops = []; this.over = false; } dropWeapon(a, inst){ this.drops.push(inst.id); }
${buyMethods} }
class TestMode { constructor(g){ this.g = g; this.id = 'comp'; this.infiniteMoney = false; this.phase = 'freeze'; this.roundTime = 115; this.t = 8; this.buyWindow = 18; this.freezeTime = 8; }
${canBuyLine}
${buyTimeLine} }
class TestActor { constructor(team){ this.team = team; this.alive = true; this.money = 800; this.armor = 0; this.helmet = false;
  this.pos = { x: 0, z: 0 }; this.inv = { primary: null, secondary: new WeaponInst(team === 'T' ? 'glock' : 'usp'), nades: { he: 0, flash: 0, smoke: 0 }, defuser: false };
  this.weapon = this.inv.secondary; }
  switchTo(slot){ this.weapon = this.inv[slot]; }
${giveWeapon} }
var g = new TestGame(); g.mode = new TestMode(g);
var SC = ${JSON.stringify(scen)};
g.player = new TestActor(SC.team); g.player.money = SC.money; g.mode.phase = SC.phase; g.mode.t = SC.t;
g.player.alive = SC.alive;
g.map = { inBuyZone(team, p){ return SC.inZone; } };
var Engine = { game: g };
var stepped = [];
var __ufa = { step(a){ stepped.push(a); var P = g.player; return { stepped: stepped.length, weapon: P.weapon ? P.weapon.id : null,
    money: P.money, armor: P.armor, helmet: P.helmet, secondary: P.inv.secondary ? P.inv.secondary.id : null,
    primary: P.inv.primary ? P.inv.primary.id : null, drops: g.drops.slice(), buyOpen: HUD.buyOpen }; } };
var window = {};
`, ctx);
process.stdout.write(String(vm.runInContext(expr, ctx)));
"""

STEP_ARGS = {"move": 0, "dyaw": 0.0, "dpitch": 0.0, "fire": False, "jump": False, "crouch": False,
             "reload": False, "use": False, "next_weapon": False}


class PageExpressionAgainstShippedCode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        if cls.node is None or not (PRISTINE_JS / "game.js").exists():
            raise unittest.SkipTest("node or the pristine clone is missing")
        cls.tmp = Path(tempfile.mkdtemp(prefix="sandstorm_buy_"))
        (cls.tmp / "harness.js").write_text(NODE_HARNESS, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_page(self, items, team="CT", money=800, phase="freeze", t=8, in_zone=True, alive=True):
        ef = self.tmp / "expr.js"
        ef.write_text(A.buy_step_expr(STEP_ARGS, items), encoding="utf-8")
        scen = json.dumps({"team": team, "money": money, "phase": phase, "t": t, "inZone": in_zone,
                           "alive": alive})
        r = subprocess.run([self.node, str(self.tmp / "harness.js"), str(PRISTINE_JS), str(ef), scen],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["raw"]["stepped"], 1)          # the hook's step runs exactly once
        return out

    def test_kevlar_at_800_in_freeze_keeps_the_pistol(self):
        for team, pistol in (("CT", "usp"), ("T", "glock")):
            out = self.run_page(["kevlar"], team=team)
            b = out["buy"][0]
            self.assertTrue(b["ok"] and b["state_ok"])
            self.assertEqual((b["money_before"], b["money_after"]), (800, 150))
            self.assertEqual((b["secondary_before"], b["secondary_after"]), (pistol, pistol))
            s = out["raw"]
            self.assertEqual((s["weapon"], s["secondary"], s["primary"], s["armor"]), (pistol, pistol, None, 100))
            self.assertEqual(s["drops"], [])                 # nothing dropped
            self.assertFalse(s["buyOpen"])

    def test_helmet_refused_at_800_bought_at_1000(self):
        out = self.run_page(["helmet"])
        self.assertFalse(out["buy"][0]["ok"])
        self.assertEqual((out["raw"]["money"], out["raw"]["armor"]), (800, 0))
        out = self.run_page(["helmet"], money=1000)
        self.assertTrue(out["buy"][0]["ok"])
        self.assertEqual((out["raw"]["armor"], out["raw"]["helmet"], out["raw"]["secondary"]), (100, True, "usp"))

    def test_kevlar_then_helmet_at_800(self):
        out = self.run_page(["kevlar", "helmet"])
        self.assertEqual([b["ok"] for b in out["buy"]], [True, False])   # helmet upgrade needs 350
        self.assertEqual(out["raw"]["money"], 150)

    def test_inside_buy_period_in_the_live_phase(self):
        out = self.run_page(["kevlar"], phase="live", t=110)              # 5 s into the live phase
        self.assertTrue(out["buy"][0]["ok"])

    def test_no_purchase_outside_buy_period(self):
        out = self.run_page(["kevlar"], in_zone=False)                    # outside the buy zone
        self.assertIsNone(out["buy"])
        self.assertTrue(out["open"])
        self.assertEqual((out["raw"]["money"], out["raw"]["armor"]), (800, 0))
        out = self.run_page(["kevlar"], phase="live", t=100)              # 15 s in, window closed
        self.assertIsNone(out["buy"])
        self.assertFalse(out["open"])
        out = self.run_page(["kevlar"], phase="post", t=3)                # after the round
        self.assertIsNone(out["buy"])
        self.assertFalse(out["open"])
        out = self.run_page(["kevlar"], alive=False)                      # dead
        self.assertIsNone(out["buy"])
        self.assertFalse(out["open"])


if __name__ == "__main__":
    unittest.main()
