// UFA bug rollout hook extension (uid R15601, rollout 2026-11-08). A third partial of NetGame, compiled ONLY into the
// rollout's private copies. Observation only. It adds the agent's pickup event, the agent's last spawn record, the
// agent's frag score as the contract 1.3 key extra.score and whether the agent holds the shipped strength powerup.
using System;
using System.Collections.Generic;
using System.Numerics;
using VortexArena.Common.Framework;
using VortexArena.Common.Gameplay;

namespace VortexArena.Game.Net;

public sealed partial class NetGame
{
    private int _ufaSpawnN;
    private Dictionary<string, object?>? _ufaSpawnRec;

    private void UfaBugsSubscribe()
    {
        UfaBugsProbe.Pickup = (item, player) =>
        {
            if (!ReferenceEquals(player, LocalServerPlayer)) return;
            var ws = new List<string>();
            foreach (var w in item.OwnedWeaponSet.Weapons()) ws.Add(w.NetName);
            _ufaEvents.Add(new Dictionary<string, object?>
            {
                ["type"] = "pickup", ["tick"] = _ufaTick, ["source"] = "self", ["target"] = $"item{item.Index}",
                ["amount"] = 1f,
                ["detail"] = new Dictionary<string, object?> { ["kind"] = item.ClassName ?? "", ["item_id"] = $"item{item.Index}", ["weapons"] = ws },
            });
        };
        UfaBugsProbe.Spawn = (p, origin, angles) =>
        {
            if (!ReferenceEquals(p, LocalServerPlayer) || p is not Player pl) return;
            _ufaSpawnN++;
            var ws = new List<string>(pl.OwnedWeapons);
            ws.Sort(StringComparer.Ordinal);
            _ufaSpawnRec = new Dictionary<string, object?>
            {
                ["n"] = _ufaSpawnN,
                ["spot_origin"] = new[] { origin.X, origin.Y, origin.Z },
                ["spot_yaw"] = angles.Y,
                ["fix_yaw"] = pl.FixAngleAngles.Y,
                ["origin"] = new[] { pl.Origin.X, pl.Origin.Y, pl.Origin.Z },
                ["hp"] = pl.GetResource(ResourceType.Health),
                ["armor"] = pl.GetResource(ResourceType.Armor),
                ["weapons"] = ws,
                ["sim_time"] = _serverWorld?.Simulation.Time,
            };
        };
    }

    private static bool UfaBugsStrength(Entity e)
    {
        var def = StatusEffectsCatalog.ByName("strength");
        return def is not null && StatusEffectsCatalog.Has(e, def);
    }

    private void UfaBugsExtra(Dictionary<string, object?> extra)
    {
        var me = LocalServerPlayer!;
        extra["score"] = new Dictionary<string, object?> { ["self"] = (double)me.ScoreFrags, ["kills"] = null, ["teams"] = null };
        extra["va_strength"] = UfaBugsStrength(me);
        extra["va_spawn"] = _ufaSpawnRec;
        extra["va_rollout_obs"] = "2026-11-08";
    }
}
