// UFA bug rollout probe seam (uid R15601, rollout 2026-11-08). Added file in VortexArena.Common, compiled ONLY into
// the rollout's private copies under D:\fps-slr\adapters\work\R15601\bugs\rollout-2026-11-08 (never the adapter's
// default runtime). Two static delegates that the rollout hook extension (NetGame.UfaBugs.cs) sets. They stay null,
// and the two call sites do nothing, unless UFA_PORT is set. Observation only: nothing here changes gameplay.
using System;
using System.Numerics;

namespace VortexArena.Common.Framework
{
    public static class UfaBugsProbe
    {
        /// <summary>A world item gave something to a player (ItemPickupRules.ItemGiveTo, after pickedUp): (item, player).</summary>
        public static Action<Entity, Entity>? Pickup;
        /// <summary>A player was put in the server (end of SpawnSystem.PutPlayerInServer): (player, spot origin, spot angles).</summary>
        public static Action<Entity, Vector3, Vector3>? Spawn;
    }

    // UFA guard anchor: the patched and sabotage copies insert the UfaBugs guard class after this line.
}
