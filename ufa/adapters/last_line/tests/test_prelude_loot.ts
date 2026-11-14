// Pure tests of hook/prelude_loot.ts. No game import. Bundled with esbuild and run by Node from
// test_fullloot.py. Exits 1 on the first failure and prints "PRELUDE_LOOT_OK <count>" on success.
import {
  FULL_LOOT_VERSION, censusContinue, fullLootVerdict, isAttackOnPlayer, maskPilotCommand, wouldAttack,
  type LootState,
} from "../hook/prelude_loot";

let count = 0;
function eq(got: unknown, want: unknown, what: string): void {
  count++;
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    console.log(`FAIL ${what}: got ${JSON.stringify(got)} want ${JSON.stringify(want)}`);
    process.exit(1);
  }
}

const CAP = 30 * 60;
const base: LootState = { finished: false, alive: true, armed: false, reserve: 0, attackedSinceArmed: false, ticks: 0, capTicks: CAP };
const s = (o: Partial<LootState>): LootState => ({ ...base, ...o });

eq(FULL_LOOT_VERSION, "2026-11-15.1", "version");

// verdict table
eq(fullLootVerdict(s({})), "continue", "unarmed continues");
eq(fullLootVerdict(s({ attackedSinceArmed: true })), "continue", "unarmed continues even if the flag is set");
eq(fullLootVerdict(s({ armed: true })), "continue", "armed, no reserve continues");
eq(fullLootVerdict(s({ armed: true, reserve: 1 })), "armed_with_reserve", "armed with reserve stops");
eq(fullLootVerdict(s({ armed: true, reserve: 0, attackedSinceArmed: true })), "attacked", "attacked stops");
eq(fullLootVerdict(s({ armed: true, reserve: 5, attackedSinceArmed: true })), "attacked", "attacked wins over reserve");
eq(fullLootVerdict(s({ armed: true, ticks: CAP })), "time_cap", "armed at cap");
eq(fullLootVerdict(s({ armed: false, ticks: CAP })), "unarmed_time_cap", "unarmed at cap");
eq(fullLootVerdict(s({ armed: true, ticks: CAP - 1 })), "continue", "one tick under cap");
eq(fullLootVerdict(s({ armed: true, reserve: 9, ticks: CAP + 5 })), "time_cap", "cap checked before reserve");
eq(fullLootVerdict(s({ alive: false, armed: true, reserve: 3 })), "dead", "dead");
eq(fullLootVerdict(s({ finished: true, alive: false })), "finished", "finished first");
eq(fullLootVerdict(s({ reserve: 10 })), "continue", "reserve without a weapon is not armed");

// the full loot rule never stops earlier than the census rule while unarmed
for (const ticks of [0, 1, 100, CAP - 1, CAP, CAP + 1]) {
  for (const alive of [true, false]) {
    for (const finished of [true, false]) {
      const st = s({ ticks, alive, finished });
      eq(fullLootVerdict(st) === "continue", censusContinue(st), `unarmed agreement ticks=${ticks} alive=${alive} finished=${finished}`);
    }
  }
}
// census stops at the first weapon, full loot goes on until reserve
eq(censusContinue(s({ armed: true })), false, "census stops once armed");

// mask
const cmd = { fire: true, throwGrenade: "throw", move: { x: 1, y: 0, z: 0 }, interact: true, sprint: true, useItem: "bandage" };
const m = maskPilotCommand(cmd);
eq(m.fire, false, "mask fire");
eq(m.throwGrenade, null, "mask grenade");
eq([m.move, m.interact, m.sprint, m.useItem], [cmd.move, true, true, "bandage"], "mask keeps the rest");
eq(cmd.fire, true, "mask does not mutate input fire");
eq(cmd.throwGrenade, "throw", "mask does not mutate input grenade");
eq(Object.keys(m).sort(), Object.keys(cmd).sort(), "mask keeps the key set");

// wouldAttack
eq(wouldAttack({ fire: false, throwGrenade: null }), false, "idle");
eq(wouldAttack({ fire: true, throwGrenade: null }), true, "fire");
eq(wouldAttack({ fire: false, throwGrenade: "throw" }), true, "grenade");
eq(wouldAttack({ fire: false, throwGrenade: undefined }), false, "grenade undefined");

// isAttackOnPlayer
eq(isAttackOnPlayer({ type: "actor-damaged", actorId: "player", sourceId: "bot3" }, "player"), true, "bot hits player");
eq(isAttackOnPlayer({ type: "actor-damaged", actorId: "player", sourceId: null }, "player"), false, "zone");
eq(isAttackOnPlayer({ type: "actor-damaged", actorId: "player", sourceId: "player" }, "player"), false, "self");
eq(isAttackOnPlayer({ type: "actor-damaged", actorId: "bot3", sourceId: "player" }, "player"), false, "player hits bot");
eq(isAttackOnPlayer({ type: "actor-damaged", actorId: "player" }, "player"), false, "no source");
eq(isAttackOnPlayer({ type: "shot-traced", actorId: "player", sourceId: "bot3" }, "player"), false, "other event");

console.log(`PRELUDE_LOOT_OK ${count}`);
