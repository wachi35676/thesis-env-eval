// UFA hook for Vortex Arena (uid R15601). Added file, compiled into the Godot host assembly only in the
// WORKING COPY (never the pristine download). Inert unless the environment variable UFA_PORT is set.
// It lets an external process drive the LOCAL player in lockstep: the host blocks at the top of every
// NetGame._Process frame until the adapter sends the next command, then lets exactly N 72 Hz server ticks run.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using Godot;
using VortexArena.Common.Framework;
using VortexArena.Common.Gameplay;
using VortexArena.Common.Services;
using VortexArena.Net;
using VortexArena.Server;
using NVec3 = System.Numerics.Vector3;

namespace VortexArena.Game.Net;

public sealed partial class NetGame
{
    // ---- UFA state -------------------------------------------------------------------------------------
    private static readonly int UfaPort = int.TryParse(System.Environment.GetEnvironmentVariable("UFA_PORT"), out int ufaP) ? ufaP : 0;
    private static bool UfaOn => UfaPort > 0;
    private TcpListener? _ufaListener;
    private TcpClient? _ufaClient;
    private StreamReader? _ufaReader;
    private StreamWriter? _ufaWriter;
    private bool _ufaRunning;
    private float _ufaT0, _ufaTarget;
    private int _ufaTick;                 // control steps since mark
    private float _ufaResetTime;
    private float _ufaFwd, _ufaSide;
    private int _ufaButtons, _ufaImpulse;
    private NVec3 _ufaAng0, _ufaAng1;     // view angles at the start / end of the step
    private bool _ufaFirstTick;
    private readonly List<Dictionary<string, object?>> _ufaEvents = new();
    private readonly Dictionary<int, float> _ufaPrevHp = new();
    private readonly Dictionary<int, bool> _ufaPrevAlive = new();
    private float _ufaPrevMyHp = 100f;
    private bool _ufaPrevMyAlive = true;
    private int _ufaKillsTotal, _ufaDeathsTotal, _ufaShots, _ufaHits;
    private float _ufaDmgDealt;
    private int _ufaOtherKills;

    private bool _ufaHooked;

    private static string ActorName(Entity? e)
        => e is null ? "world" : (e is Player pl && !string.IsNullOrEmpty(pl.NetName) ? $"{pl.NetName}#{pl.Index}" : $"{e.ClassName}#{e.Index}");

    private void UfaSubscribe()
    {
        if (_ufaHooked) return;
        _ufaHooked = true;
        UfaProbe.Shot = actor =>
        {
            if (!ReferenceEquals(actor, LocalServerPlayer)) return;
            _ufaShots++;
            Weapon? wp = actor is Player p && p.ActiveWeaponId >= 0 ? Weapons.ById(p.ActiveWeaponId) : null;
            _ufaEvents.Add(Ev("weapon_fired", "agent", null, 1f, wp?.NetName ?? ""));
        };
        UfaProbe.Damage = (attacker, targ, amount, deathType) =>
        {
            var me = LocalServerPlayer;
            if (me is null) return;
            bool aMe = ReferenceEquals(attacker, me), tMe = ReferenceEquals(targ, me);
            bool tPlayer = targ is Player;
            if (aMe && !tMe && tPlayer)
            {
                bool friendly = targ.Team > 0 && targ.Team == me.Team;
                _ufaHits++; _ufaDmgDealt += amount;
                _ufaEvents.Add(Ev("hit", "agent", $"actor{targ.Index}", amount, friendly ? "friendly_fire:" + deathType : deathType));
                _ufaEvents.Add(Ev("damage_dealt", "agent", $"actor{targ.Index}", amount, friendly ? "friendly_fire:" + deathType : deathType));
            }
            else if (tMe)
            {
                string det = aMe ? "self_damage:" + deathType : (attacker is Player ? "enemy:" + deathType : "hazard_or_world:" + deathType);
                _ufaEvents.Add(Ev("damage_taken", aMe ? "agent" : ActorName(attacker), "agent", amount, det));
            }
        };
        UfaProbe.Killed = (victim, attacker, deathType) =>
        {
            var me = LocalServerPlayer;
            if (me is null || victim is not Player) return;
            bool aMe = ReferenceEquals(attacker, me), vMe = ReferenceEquals(victim, me);
            if (vMe)
            {
                _ufaDeathsTotal++;
                string det = aMe ? "suicide:" + deathType : (attacker is Player ? "killed_by_enemy:" + deathType : "hazard_or_world:" + deathType);
                _ufaEvents.Add(Ev("death", aMe ? "agent" : ActorName(attacker), "agent", 0f, det));
            }
            else if (aMe)
            {
                bool friendly = victim.Team > 0 && victim.Team == me.Team;
                if (friendly) { _ufaEvents.Add(Ev("kill", "agent", $"actor{victim.Index}", 1f, "friendly_fire_not_credited:" + deathType)); }
                else { _ufaKillsTotal++; _ufaEvents.Add(Ev("kill", "agent", $"actor{victim.Index}", 1f, deathType)); }
            }
            else _ufaOtherKills++;
        };
    }

    private Dictionary<string, object?> Ev(string type, string? source, string? target, float amount, string detail)
        => new() { ["type"] = type, ["tick"] = _ufaTick, ["source"] = source, ["target"] = target, ["amount"] = amount, ["detail"] = detail };

    // ---- connection -------------------------------------------------------------------------------------
    private void UfaEnsureConnected()
    {
        if (_ufaClient != null) return;
        if (_ufaListener == null)
        {
            _ufaListener = new TcpListener(IPAddress.Loopback, UfaPort);
            _ufaListener.Start();
            GD.Print($"[ufa] listening on 127.0.0.1:{UfaPort}");
        }
        _ufaClient = _ufaListener.AcceptTcpClient();   // blocks until the adapter connects
        _ufaClient.NoDelay = true;
        var ns = _ufaClient.GetStream();
        _ufaReader = new StreamReader(ns, new UTF8Encoding(false));
        _ufaWriter = new StreamWriter(ns, new UTF8Encoding(false)) { AutoFlush = true, NewLine = "\n" };
        Send(new Dictionary<string, object?> { ["hello"] = "vortex_arena", ["ticrate"] = 72, ["pid"] = System.Environment.ProcessId });
    }

    private void Send(object o) => _ufaWriter!.WriteLine(JsonSerializer.Serialize(o));

    // ---- per frame, called at the top of _Process --------------------------------------------------------
    private void UfaPreFrame()
    {
        if (!UfaOn || !_readyComplete) return;
        if (_serverWorld is null || LocalServerPlayer is null) return;
        UfaSubscribe();
        UfaEnsureConnected();
        float now = _serverWorld.Simulation.Time;
        if (_ufaRunning && now + 1e-4f >= _ufaTarget)
        {
            _ufaRunning = false;
            _ufaTick++;
            Send(UfaObservation(true));
        }
        while (!_ufaRunning)
        {
            string? line;
            try { line = _ufaReader!.ReadLine(); }
            catch (Exception e) { GD.Print($"[ufa] read error {e.Message}"); line = null; }
            if (line == null) { GetTree().Quit(); return; }
            using var doc = JsonDocument.Parse(line);
            var r = doc.RootElement;
            string cmd = r.GetProperty("cmd").GetString() ?? "";
            if (cmd == "quit") { Send(new { ok = true }); GetTree().Quit(); return; }
            if (cmd == "obs") { Send(UfaObservation(false)); continue; }
            if (cmd == "console")
            {
                string c = r.GetProperty("line").GetString() ?? "";
                string outp;
                try { outp = _serverWorld.Commands.Execute(c, isServerConsole: true, caller: LocalServerPlayer).Output; }
                catch (Exception e) { outp = "ERR " + e.Message; }
                Send(new { ok = true, output = outp });
                continue;
            }
            if (cmd == "seed")
            {
                int sd0 = r.GetProperty("seed").GetInt32();
                UfaProbe.Reseed(sd0);
                VortexArena.Common.Math.Prandom.Seed((uint)sd0);
                SpawnSystem.Reseed(sd0);
                Send(new { ok = true });
                continue;
            }
            if (cmd == "screenshot")
            {
                string path = r.GetProperty("path").GetString() ?? "";
                bool ok = false; string msg = "";
                try
                {
                    Image? img = GetViewport()?.GetTexture()?.GetImage();
                    if (img is null) msg = "no viewport image (headless?)";
                    else
                    {
                        string? dir = System.IO.Path.GetDirectoryName(path);
                        if (!string.IsNullOrEmpty(dir)) System.IO.Directory.CreateDirectory(dir);
                        ok = img.SavePng(path) == Error.Ok; msg = $"{img.GetWidth()}x{img.GetHeight()}";
                    }
                }
                catch (Exception e) { msg = "ERR " + e.Message; }
                Send(new { ok, msg });
                continue;
            }
            if (cmd == "mark")
            {   // rebase the tick counter and the event/score baselines (adapter calls this once an episode has settled)
                _ufaTick = 0; _ufaResetTime = now; _ufaEvents.Clear();
                UfaSnapshotBaselines();
                _ufaKillsTotal = 0; _ufaDeathsTotal = 0; _ufaShots = 0; _ufaHits = 0; _ufaDmgDealt = 0;
                Send(UfaObservation(false));
                continue;
            }
            if (cmd == "step")
            {
                int n = r.GetProperty("ticks").GetInt32();
                var a = r.GetProperty("action");
                float mv = 0, sd = 0; int mvt = a.GetProperty("move").GetInt32();
                if (mvt == 1) mv = 1f; else if (mvt == 2) mv = -1f; else if (mvt == 3) sd = -1f; else if (mvt == 4) sd = 1f;
                _ufaFwd = mv; _ufaSide = sd;
                int btn = 0;
                if (a.GetProperty("fire").GetInt32() != 0) btn |= (int)InputButtons.Attack;
                if (a.GetProperty("jump").GetInt32() != 0) btn |= (int)InputButtons.Jump;
                if (a.GetProperty("crouch").GetInt32() != 0) btn |= (int)InputButtons.Crouch;
                if (a.GetProperty("use").GetInt32() != 0) btn |= (int)InputButtons.Use;
                _ufaButtons = btn;
                _ufaImpulse = a.GetProperty("next_weapon").GetInt32() != 0 ? 10 : (a.GetProperty("reload").GetInt32() != 0 ? 20 : 0);
                float dyaw = (float)a.GetProperty("dyaw").GetDouble();     // deg, + = left (ccw)
                float dpitch = (float)a.GetProperty("dpitch").GetDouble(); // deg, + = up
                NVec3 va = LocalServerPlayer.ViewAngles;
                _ufaAng0 = new NVec3(va.X, va.Y, 0f);
                // Quake angles: x + = down, y + = left (ccw)
                float px = Math.Clamp(va.X - dpitch, -89f, 89f);
                _ufaAng1 = new NVec3(px, va.Y + dyaw, 0f);
                _ufaT0 = now; _ufaTarget = now + n * VortexArena.Engine.Simulation.SimulationLoop.TicRate;
                _ufaRunning = true; _ufaFirstTick = true;
                UfaSnapshotBaselines();
                break;
            }
            Send(new { error = "unknown cmd " + cmd });
        }
    }

    private void UfaSnapshotBaselines()
    {
        var me = LocalServerPlayer!;
        _ufaPrevMyHp = me.Health; _ufaPrevMyAlive = !me.IsDead && me.Health > 0f;
        _ufaPrevHp.Clear(); _ufaPrevAlive.Clear();
        foreach (var p in _serverWorld!.Clients.PlayersSnapshot)
        {
            if (ReferenceEquals(p, me)) continue;
            _ufaPrevHp[p.Index] = p.Health; _ufaPrevAlive[p.Index] = !p.IsDead && p.Health > 0f;
        }
    }

    // Called from SampleInput. Returns true (and the command) while a step is running.
    private bool UfaSample(out InputCommand cmd)
    {
        cmd = default;
        if (!UfaOn || !_ufaRunning || _serverWorld is null) return false;
        const float tic = VortexArena.Engine.Simulation.SimulationLoop.TicRate;
        float prog = (_serverWorld.Simulation.Time - _ufaT0 + tic) / Math.Max(1e-6f, _ufaTarget - _ufaT0);
        prog = Math.Clamp(prog, 0f, 1f);
        NVec3 ang = NVec3.Lerp(_ufaAng0, _ufaAng1, prog);
        _viewAngles = ang;
        int impulse = _ufaFirstTick ? _ufaImpulse : 0;
        int buttons = _ufaButtons;
        if (!_ufaFirstTick) buttons &= ~(int)InputButtons.Jump;   // jump is a press
        _ufaFirstTick = false;
        cmd = new InputCommand
        {
            ViewAngles = ang, Forward = _ufaFwd, Side = _ufaSide,
            Up = (buttons & (int)InputButtons.Jump) != 0 ? 1f : ((buttons & (int)InputButtons.Crouch) != 0 ? -1f : 0f),
            Buttons = buttons, Impulse = impulse, DeltaTime = _inputDeltaTime,
        };
        return true;
    }

    // ---- observation ----------------------------------------------------------------------------------------
    private Dictionary<string, object?> UfaObservation(bool isStep)
    {
        var w = _serverWorld!;
        var me = LocalServerPlayer!;
        float simNow = w.Simulation.Time;
        bool alive = !me.IsDead && me.Health > 0f;
        var evs = new List<Dictionary<string, object?>>(_ufaEvents);
        _ufaEvents.Clear();
        if (isStep && !_ufaPrevMyAlive && alive) evs.Add(Ev("respawn", "agent", "agent", 0f, ""));
        var actors = new List<object>();
        NVec3 eye = me.Origin + me.ViewOfs;
        foreach (var p in w.Clients.PlayersSnapshot)
        {
            if (ReferenceEquals(p, me)) continue;
            bool a = !p.IsDead && p.Health > 0f && !p.IsObserver;
            float chest = 0.5f * (p.Mins.Z + p.Maxs.Z);
            NVec3 tgt = p.Origin + new NVec3(0, 0, chest);
            bool? los = null;
            try
            {
                var tr = w.Services.Trace.Trace(eye, NVec3.Zero, NVec3.Zero, tgt, MoveFilter.WorldOnly, me);
                los = tr.Fraction >= 1f && !tr.StartSolid;
            }
            catch { los = null; }
            actors.Add(new Dictionary<string, object?>
            {
                ["id"] = $"actor{p.Index}",
                ["kind"] = p.IsBot ? "bot" : "player",
                ["team"] = p.Team <= 0 ? null : (object)(int)p.Team,
                ["pos"] = new[] { p.Origin.X, p.Origin.Y, p.Origin.Z },
                ["hp"] = Math.Max(0f, p.Health),
                ["alive"] = a, ["hostile"] = true, ["los"] = los,
            });
        }
        Weapon? wep = me.ActiveWeaponId >= 0 ? Weapons.ById(me.ActiveWeaponId) : null;
        float ammo = 0f;
        bool hasAmmo = wep != null && wep.AmmoType != ResourceType.None;
        if (hasAmmo) ammo = Resources.GetResource(me, wep!.AmmoType);
        NVec3 va = me.ViewAngles;
        float yaw = va.Y; while (yaw > 180f) yaw -= 360f; while (yaw <= -180f) yaw += 360f;
        float horizFov = 90f;
        try { float f = (float)Api.Cvars.GetFloat("fov"); if (f >= 30f) horizFov = f; } catch { }
        float vfov = (float)(2.0 * Math.Atan(Math.Tan(horizFov * Math.PI / 360.0) / (16.0 / 9.0)) * 180.0 / Math.PI);
        bool ended = w.Match?.MatchEnded ?? false;
        var self = new Dictionary<string, object?>
        {
            ["pos"] = new[] { me.Origin.X, me.Origin.Y, me.Origin.Z },
            ["yaw_deg"] = yaw, ["pitch_deg"] = -va.X,
            ["vel"] = new[] { me.Velocity.X, me.Velocity.Y, me.Velocity.Z },
            ["hp"] = Math.Max(0f, me.Health), ["hp_max"] = me.MaxHealth > 0 ? me.MaxHealth : 100f,
            ["armor"] = Resources.GetResource(me, ResourceType.Armor),
            ["weapon"] = wep?.NetName, ["ammo_mag"] = null, ["ammo_reserve"] = hasAmmo ? (object)ammo : null,
            ["alive"] = alive, ["crouched"] = me.IsDucked, ["fov_deg"] = vfov,
        };
        var extra = new Dictionary<string, object?>
        {
            ["map"] = w.MapName ?? "", ["eye_height_now"] = me.ViewOfs.Z, ["sim_time"] = simNow, ["on_ground"] = me.OnGround,
            ["frags"] = me.Frags, ["kills_total"] = _ufaKillsTotal, ["other_kills_total"] = _ufaOtherKills, ["deaths_total"] = _ufaDeathsTotal,
            ["shots"] = _ufaShots, ["hits"] = _ufaHits, ["damage_dealt_total"] = _ufaDmgDealt,
            ["units"] = "quake_units", ["horiz_fov"] = horizFov,
            ["is_observer"] = me.IsObserver, ["match_ended"] = ended,
            ["match_live"] = (_client is not null && _client.HasMatchState && !_client.MatchWarmup && _client.LatestServerTime >= _client.MatchStartTime),
            ["match_warmup"] = (_client is not null && _client.MatchWarmup),
            ["server_frozen"] = (_client is not null && _client.HasMatchState && !_client.MatchWarmup && _client.LatestServerTime < _client.MatchStartTime),
            ["players"] = w.Clients.PlayersSnapshot.Length,
        };
        return new Dictionary<string, object?>
        {
            ["tick"] = _ufaTick, ["game_time_s"] = simNow - _ufaResetTime,
            ["self"] = self, ["actors"] = actors, ["events"] = evs,
            ["episode"] = new Dictionary<string, object?> { ["done"] = ended, ["reason"] = ended ? "match_ended" : null },
            ["extra"] = extra,
        };
    }
}
