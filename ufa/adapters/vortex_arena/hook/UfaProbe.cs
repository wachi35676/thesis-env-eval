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
        private static readonly System.Collections.Generic.List<UfaRandom> All = new();
        /// <summary>Reseed every bot Random, including the ones created at match start, so a reset repeats the bot RNG.</summary>
        public static void Reseed(int seed)
        {
            _base = unchecked(0xB07 + seed * 1000003);
            foreach (var r in All) r.Re(_base);
        }
        public static int NextSeed() => unchecked(_base + (_n++) * 7919);
        /// <summary>A bot Random that can be reseeded in place (the bots outlive a restart, their RNG state otherwise carries over).</summary>
        private static UfaRandom? _shared;
        /// <summary>Stand in for Random.Shared in gameplay code (Minelayer), reseedable.</summary>
        public static Random Shared { get { if (_shared == null) { _shared = new UfaRandom(1000); _shared.Re(_base); All.Add(_shared); } return _shared; } }
        public static Random Make() { var r = new UfaRandom(_n++); r.Re(_base); All.Add(r); return r; }
    }

    public sealed class UfaRandom : Random
    {
        private readonly int _idx;
        private Random _in = new Random(0);
        public UfaRandom(int idx) { _idx = idx; }
        public void Re(int baseSeed) { _in = new Random(unchecked(baseSeed + _idx * 7919)); }
        public override int Next() => _in.Next();
        public override int Next(int maxValue) => _in.Next(maxValue);
        public override int Next(int minValue, int maxValue) => _in.Next(minValue, maxValue);
        public override double NextDouble() => _in.NextDouble();
        public override float NextSingle() => _in.NextSingle();
        public override void NextBytes(byte[] buffer) => _in.NextBytes(buffer);
        protected override double Sample() => _in.NextDouble();
    }
}
