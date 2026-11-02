// UFA probe seam (uid R15601). Added file in VortexArena.Common (WORKING COPY only). Three static delegates that the
// hook in the host assembly sets; they stay null, and the three call sites do nothing, unless UFA_PORT is set.
using System;

namespace VortexArena.Common.Framework
{
    public static class UfaProbe
    {
        /// <summary>A client's weapon fired (WeaponFiring.SetupShot, called once per shot).</summary>
        public static Action<Entity>? Shot;
        /// <summary>Health or armour was actually removed: (attacker, target, amount, deathType).</summary>
        public static Action<Entity?, Entity, float, string>? Damage;
        /// <summary>A target died: (victim, attacker, deathType).</summary>
        public static Action<Entity, Entity?, string>? Killed;
        /// <summary>True when UFA_PORT is set: bots get deterministic Random seeds instead of time based ones.</summary>
        public static readonly bool Det = !string.IsNullOrEmpty(Environment.GetEnvironmentVariable("UFA_PORT"));
        private static int _n;
        private static int _base = 0xB07;
        public static void Reseed(int seed) { _base = 0xB07 + seed * 1000003; _n = 0; }
        public static int NextSeed() => unchecked(_base + (_n++) * 7919);
    }
}
