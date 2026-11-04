// UFA T1 hook for Red Planet Rampage v0.5.3 (Unity 2022.2.15f1, Mono, Mirror). Loaded by the
// player through an extra entry in the WORKING COPY's RuntimeInitializeOnLoads.json and
// ScriptingAssemblies.json, so Assembly-CSharp.dll stays byte identical to the release. Without
// the environment variable UFA_PORT every entry point returns at once and the game runs as shipped.
//
// Boot follows the shipped menu path by calling the same methods its buttons call: a player joins
// through PlayerInputManager on a virtual keyboard and mouse, MatchHasAI is switched on (the "AI"
// button), MainMenuController.StartLobby and ChangeScene start the local match. The three HCU bots
// fill the empty slots as shipped. One episode is one shooting round.
//
// Lockstep: Time.captureDeltaTime = 1/60, one control step is 8 frames (133.3 ms of game time), and
// the main thread blocks in a PlayerLoop callback between steps. The input reaches the game through
// its own InputManager surface: moveInput, the fire, jump (onSelect) and crouch delegates that a
// real key press raises, and PlayerMovement.aimAngle, which PlayerMovement.Update applies.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using Mirror;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.LowLevel;
using UnityEngine.PlayerLoop;
using UnityEngine.SceneManagement;

public static class UfaBoot
{
    public static void Init()
    {
        string port = Environment.GetEnvironmentVariable("UFA_PORT");
        if (string.IsNullOrEmpty(port)) return;           // disarmed: the game runs as shipped
        UfaHook.Start(int.Parse(port, CultureInfo.InvariantCulture));
    }
}

public struct UfaEarlyTag { }

public static class UfaHook
{
    const int FramesPerStep = 8;
    const float FrameDt = 1f / 60f;
    const float LoadDt = 0.01f;
    const float FrozenDt = 1e-7f;
    const int SettleFrames = 12;
    const int PathFrames = 40;
    const int BootTimeoutFrames = 18000;
    const BindingFlags Any = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;

    static TcpListener listener;
    static TcpClient client;
    static NetworkStream stream;
    static StreamReader reader;
    static bool dead, connected, cold = true;

    enum Phase { Idle, Stepping, BootMenu, BootLobby, Align, Loading, Settle }
    static Phase phase = Phase.Idle;
    static int framesLeft, settle, seed, waited;
    static long frameN, sixty, loadedAt = -1, loadStart, loadFrames;
    static bool pendingStepReply, spawnsSent, reloadSameMap;
    static string map = "CraterTown";
    static string lastError;

    // current action
    static int aMove, aTurn, aPitch, aFire, aJump, aCrouch;
    static double aLookYaw, aLookPitch;                   // contract 1.1 look, canonical degrees for the step
    static int lastFire, lastCrouch;
    static bool firstFrame;

    // episode state
    static long tick, f0;
    static double t0;
    static bool episodeLive, alive, doneFlag;
    static string doneReason;
    static readonly List<string> evs = new List<string>();
    static int shots, hits, kills, chipsGot, noAmmo;
    static float dmgDealt;

    // game references, renewed on every load of the arena
    static PlayerManager me;
    static InputManager im;
    static PlayerMovement mv;
    static Rigidbody body;
    static HealthController hc;
    static GunController gun;
    static PlayerIdentity ident;
    static Camera cam;
    static Vector3 lastPos, lastEye;
    static float lastYaw, lastPitch;
    static float standEye = -1f;
    static readonly List<PlayerManager> bots = new List<PlayerManager>();
    static readonly Dictionary<PlayerManager, HealthController> botHc = new Dictionary<PlayerManager, HealthController>();

    static readonly MethodInfo mSetMove = typeof(InputManager).GetProperty("moveInput", Any).GetSetMethod(true);
    static readonly FieldInfo fAim = typeof(PlayerMovement).GetField("aimAngle", Any);

    public static void Start(int port)
    {
        Application.runInBackground = true;
        Time.captureDeltaTime = FrameDt;
        ForceRate();
        AudioListener.pause = true;
        AudioListener.volume = 0f;
        Application.logMessageReceived += OnLog;
        SceneManager.sceneLoaded += OnSceneLoaded;

        var loop = PlayerLoop.GetCurrentPlayerLoop();
        var subs = loop.subSystemList;
        for (int i = 0; i < subs.Length; i++)
        {
            if (subs[i].type != typeof(EarlyUpdate)) continue;
            var list = new List<PlayerLoopSystem>(subs[i].subSystemList);
            list.Add(new PlayerLoopSystem { type = typeof(UfaEarlyTag), updateDelegate = OnEarly });
            subs[i].subSystemList = list.ToArray();
        }
        loop.subSystemList = subs;
        PlayerLoop.SetPlayerLoop(loop);

        listener = new TcpListener(IPAddress.Loopback, port);
        listener.Start();
    }

    static void ForceRate()
    {
        Application.targetFrameRate = -1;
        QualitySettings.vSyncCount = 0;
    }

    static void OnLog(string msg, string stack, LogType type)
    {
        if (type != LogType.Exception && type != LogType.Error) return;
        lastError = Trunc(msg, 200);
        if (episodeLive) Ev("error", null, null, null, Trunc(msg, 160));
    }

    static string Trunc(string s, int n) { return s == null || s.Length <= n ? s : s.Substring(0, n); }

    // ------------------------------------------------------------- frame driver

    static void OnEarly()
    {
        if (dead) return;
        frameN++;
        if (Mathf.Abs(Time.deltaTime - FrameDt) < 1e-4f) sixty++;
        try
        {
            if (!connected)
            {
                client = listener.AcceptTcpClient();
                client.NoDelay = true;
                client.ReceiveTimeout = 900000;
                stream = client.GetStream();
                reader = new StreamReader(stream, new UTF8Encoding(false));
                connected = true;
                Reply("{\"ok\":true,\"hello\":\"red_planet_rampage\",\"frame_dt\":" + F(FrameDt) + ",\"frames_per_step\":" + FramesPerStep + "}");
                phase = Phase.Idle;
            }
            switch (phase)
            {
                case Phase.Stepping:
                    ApplyFrame();
                    if (--framesLeft == 0) phase = Phase.Idle;
                    return;
                case Phase.BootMenu:
                    if (++waited > BootTimeoutFrames) { Fail("menu never became ready"); break; }
                    if (TryJoin()) { phase = Phase.BootLobby; waited = 0; }
                    return;
                case Phase.BootLobby:
                    if (++waited > BootTimeoutFrames) { Fail("lobby never became ready"); break; }
                    if (TryLobby()) { phase = Phase.Loading; waited = 0; }
                    return;
                case Phase.Align:
                    // Physics runs at 100 Hz against 60 frames per second, a 3 frame cycle. A load
                    // takes a wall-clock dependent number of frames, so during a load each frame
                    // is exactly one 0.01 s physics step, which leaves the phase of that cycle
                    // alone. Every episode therefore starts on one phase.
                    if (sixty % 3 == 0 && !NetworkServer.isLoadingScene)
                    {
                        loadStart = frameN;
                        Time.captureDeltaTime = LoadDt;
                        episodeLive = false;
                        reloadSameMap = SceneManager.GetActiveScene().name == map;
                        spawnsSent = false;
                        NetworkManager.singleton.ServerChangeScene(map);
                        phase = Phase.Loading;
                        waited = 0;
                    }
                    return;
                case Phase.Loading:
                    if (++waited > BootTimeoutFrames) { Fail("arena never became ready: " + lastError); break; }
                    // An asynchronous load and the spawns after it take a wall-clock dependent
                    // number of frames. They get next to no game time, so the clock and every body
                    // stand at the same values afterwards.
                    if (NetworkServer.isLoadingScene || loadedAt >= loadStart) Time.captureDeltaTime = FrozenDt;
                    PumpSpawns();
                    if (ArenaReady())
                    {
                        settle = PathFrames + SettleFrames;
                        phase = Phase.Settle;
                        loadFrames = frameN - loadedAt;
                    }
                    return;
                case Phase.Settle:
                    // Path requests of the bots finish in frames, whatever the frames' length.
                    if (settle == SettleFrames) Time.captureDeltaTime = LoadDt;
                    if (--settle > 0) return;
                    Time.captureDeltaTime = FrameDt;
                    ForceRate();
                    BeginEpisode();
                    phase = Phase.Idle;
                    Reply(ObsJson());
                    break;
                case Phase.Idle:
                    if (pendingStepReply)
                    {
                        pendingStepReply = false;
                        ForceRate();
                        Reply(ObsJson());
                    }
                    break;
            }
            ReadCommands();
        }
        catch (Exception e)
        {
            Debug.LogWarning("UFA hook stopping: " + e);
            try { Reply("{\"error\":" + Q(Trunc(e.ToString(), 400)) + "}"); } catch (Exception) { }
            dead = true;
            Application.Quit();
        }
    }

    static void Fail(string why)
    {
        Reply("{\"error\":" + Q(why) + "}");
        phase = Phase.Idle;
    }

    static void ReadCommands()
    {
        while (true)
        {
            string line = reader.ReadLine();
            if (line == null) { dead = true; Application.Quit(); return; }
            string cmd = JStr(line, "cmd");
            if (cmd == "reset")
            {
                seed = (int)JNum(line, "seed");
                string m = JStr(line, "map");
                if (!string.IsNullOrEmpty(m)) map = m;
                episodeLive = false;
                pendingStepReply = false;
                waited = 0;
                if (cold) { phase = Phase.BootMenu; cold = false; }
                else phase = Phase.Align;
                return;
            }
            if (cmd == "step")
            {
                if (!episodeLive) { Reply("{\"error\":\"step before reset\"}"); continue; }
                int[] a = JInts(line, "a");
                aMove = a[0]; aTurn = a[1]; aPitch = a[2]; aFire = a[3]; aJump = a[4]; aCrouch = a[5];
                aLookYaw = JNum(line, "ly"); aLookPitch = JNum(line, "lp");
                framesLeft = FramesPerStep - 1;
                firstFrame = true;
                pendingStepReply = true;
                phase = Phase.Stepping;
                ApplyFrame();
                return;
            }
            if (cmd == "screenshot") { Reply(Shot(JStr(line, "path"), (int)JNum(line, "w"), (int)JNum(line, "h"))); continue; }
            if (cmd == "ping")
            {
                Reply("{\"ok\":true,\"frame\":" + frameN + ",\"time\":" + Time.timeAsDouble.ToString("R", CultureInfo.InvariantCulture)
                      + ",\"unscaled\":" + Time.unscaledTimeAsDouble.ToString("R", CultureInfo.InvariantCulture)
                      + ",\"net_local\":" + NetworkTime.localTime.ToString("R", CultureInfo.InvariantCulture)
                      + ",\"realtime\":" + Time.realtimeSinceStartupAsDouble.ToString("R", CultureInfo.InvariantCulture)
                      + ",\"fixed_dt\":" + F(Time.fixedDeltaTime) + ",\"time_scale\":" + F(Time.timeScale)
                      + ",\"scene\":" + Q(SceneManager.GetActiveScene().name) + ",\"gfx\":" + Q(SystemInfo.graphicsDeviceType.ToString())
                      + ",\"transport\":" + Q(Transport.active != null ? Transport.active.GetType().Name : "none")
                      + ",\"steam\":" + (SteamManager.IsSteamActive ? "true" : "false") + "}");
                continue;
            }
            if (cmd == "close") { Reply("{\"ok\":true}"); dead = true; Application.Quit(); return; }
            Reply("{\"error\":\"unknown cmd\"}");
        }
    }

    static void Reply(string s)
    {
        byte[] b = Encoding.UTF8.GetBytes(s + "\n");
        stream.Write(b, 0, b.Length);
    }

    // ------------------------------------------------------------- the shipped menu path

    static bool TryJoin()
    {
        var picm = PlayerInputManagerController.Singleton;
        var pim = PlayerInputManager.instance;
        var mmc = UnityEngine.Object.FindAnyObjectByType<MainMenuController>();
        if (picm == null || pim == null || mmc == null || NetworkManager.singleton == null) return false;
        if (waited < 30) return false;                    // MainMenuController.Start has run by then
        if (picm.LocalPlayerInputs.Count == 0)
        {
            if (waited == 30)
            {
                // virtual devices: no window exists, so nothing real can ever feed them
                InputDevice kb = InputSystem.AddDevice<Keyboard>("UfaKeyboard");
                InputDevice ms = InputSystem.AddDevice<Mouse>("UfaMouse");
                if (!pim.joiningEnabled) pim.EnableJoining();
                pim.JoinPlayer(-1, -1, "MouseAndKeyboard", new[] { kb, ms });
            }
            return false;
        }
        return picm.LocalPlayerInputs[0].playerInput != null && waited > 40;
    }

    static bool lobbyStarted;
    static bool TryLobby()
    {
        var mmc = UnityEngine.Object.FindAnyObjectByType<MainMenuController>();
        if (mmc == null) return false;
        if (!lobbyStarted)
        {
            lobbyStarted = true;
            SetTransportPort();
            // Mirror paces its flush of RPCs on Time.unscaledTimeAsDouble, which stays on the wall
            // clock under captureDeltaTime. The shipped rate of 60 Hz is one flush per frame at the
            // 60 frames per second of this hook, so the flush now happens on every frame. Without
            // this a shot's RPC lands later in game time the faster the run goes.
            NetworkManager.singleton.sendRate = 1000000;
            NetworkServer.tickRate = 1000000;
            PlayerInputManagerController.Singleton.MatchHasAI = true;      // the AI toggle
            mmc.StartLobby();                                              // Play, local lobby
            return false;
        }
        if (RPRNetworkManager.NumPlayers < 1 || !NetworkClient.isConnected) return false;
        UnityEngine.Random.InitState(seed);
        spawnsSent = true;                                                 // shipped coroutine does it
        loadStart = frameN;
        reloadSameMap = false;
        mmc.ChangeScene(map);                                              // the level card
        return true;
    }

    static void SetTransportPort()
    {
        // Mirror's server binds a socket even for a local host; keep it inside this game's block.
        string env = Environment.GetEnvironmentVariable("UFA_NET_PORT");
        Transport t = Transport.active;
        if (string.IsNullOrEmpty(env) || t == null) return;
        ushort p = ushort.Parse(env, CultureInfo.InvariantCulture);
        foreach (string name in new[] { "Port", "port" })
        {
            FieldInfo fi = t.GetType().GetField(name, Any);
            if (fi != null && fi.FieldType == typeof(ushort)) { fi.SetValue(t, p); return; }
        }
    }

    // A reload of the map the match is already on never leaves the shipped wait in
    // RPRNetworkManager.SendSpawnRequestsAfterSceneLoad, which spins until the active scene's NAME
    // differs from the old one. The hook stops that spin and sends the same messages in the same order.
    static void PumpSpawns()
    {
        if (spawnsSent || !reloadSameMap || NetworkServer.isLoadingScene) return;
        if (UnityEngine.Object.FindAnyObjectByType<PlayerFactory>() == null) return;
        spawnsSent = true;
        NetworkManager.singleton.StopAllCoroutines();
        foreach (PlayerDetails p in RPRNetworkManager.PlayerDetails)
            if (p.type == PlayerType.Local) NetworkClient.Send(new SpawnPlayerMessage(p.id, PlayerType.Local));
        foreach (PlayerDetails p in RPRNetworkManager.PlayerDetails)
            if (p.type == PlayerType.AI) NetworkClient.Send(new SpawnPlayerMessage(p.id, PlayerType.AI));
    }

    static bool ArenaReady()
    {
        MatchController mc = MatchController.Singleton;
        if (mc == null || !mc.IsRoundInProgress || mc.Players == null) return false;
        if (SceneManager.GetActiveScene().name != map) return false;
        if (mc.Players.Count < RPRNetworkManager.NumPlayers || mc.Players.Count < 2) return false;
        foreach (PlayerManager p in mc.Players)
            if (p == null || p.GunController == null || p.GetComponent<HealthController>().Player == null) return false;
        return true;
    }

    // ------------------------------------------------------------- input, one frame

    static void ApplyFrame()
    {
        tick++;
        if (!alive || me == null || im == null) { firstFrame = false; return; }

        float yawStep = 0f;
        switch (aTurn)
        {
            case 1: yawStep = -9.2f; break;
            case 2: yawStep = 9.2f; break;
            case 3: yawStep = -27.5f; break;
            case 4: yawStep = 27.5f; break;
        }
        float pitchStep = aPitch == 1 ? 9.2f : aPitch == 2 ? -9.2f : 0f;
        // look: a rate. Canonical positive dyaw is a left turn, which lowers the game's clockwise
        // yaw, so the sign flips. One eighth per frame, never the whole step at once (ruling R10).
        yawStep -= (float)aLookYaw;
        pitchStep += (float)aLookPitch;
        if (yawStep != 0f || pitchStep != 0f)
        {
            Vector2 a = (Vector2)fAim.GetValue(mv);
            a.x += yawStep * Mathf.Deg2Rad / FramesPerStep;
            a.y += pitchStep * Mathf.Deg2Rad / FramesPerStep;
            fAim.SetValue(mv, a);                         // PlayerMovement.UpdateRotation clamps it
        }

        Vector2 c = Vector2.zero;
        if (aMove == 1) c = Vector2.up;
        else if (aMove == 2) c = Vector2.down;
        else if (aMove == 3) c = Vector2.left;
        else if (aMove == 4) c = Vector2.right;
        mSetMove.Invoke(im, new object[] { c });

        if (firstFrame)
        {
            firstFrame = false;
            if (aCrouch != lastCrouch)
            {
                lastCrouch = aCrouch;
                im.CrouchActive = aCrouch != 0;
                if (aCrouch != 0) { if (im.onCrouchPerformed != null) im.onCrouchPerformed(default(InputAction.CallbackContext)); }
                else if (im.onCrouchCanceled != null) im.onCrouchCanceled(default(InputAction.CallbackContext));
            }
            if (aJump != 0 && im.onSelect != null) im.onSelect(default(InputAction.CallbackContext));
            if (aFire != lastFire)
            {
                lastFire = aFire;
                if (aFire != 0) { if (im.onFirePerformed != null) im.onFirePerformed(default(InputAction.CallbackContext)); }
                else if (im.onFireCanceled != null) im.onFireCanceled(default(InputAction.CallbackContext));
            }
        }
    }

    // ------------------------------------------------------------- scene and events

    static void OnSceneLoaded(Scene s, LoadSceneMode m)
    {
        if (s.name == "Menu") return;
        loadedAt = frameN;
        // Here and not before the load: MatchController.LateUpdate reads LastRound until the old
        // arena unloads, and the new MatchController.Start must see no rounds to reset the items.
        MatchController.ResetMatch();
        UnityEngine.Random.InitState(seed);               // spawn point shuffle, bot choices
    }

    static void BeginEpisode()
    {
        MatchController mc = MatchController.Singleton;
        me = null;
        bots.Clear(); botHc.Clear();
        foreach (PlayerManager p in mc.Players)
        {
            if (p.inputManager != null) me = p;
            else { bots.Add(p); botHc[p] = p.GetComponent<HealthController>(); }
        }
        bots.Sort((a, b) => a.id.CompareTo(b.id));
        im = me.inputManager;
        mv = me.GetComponent<PlayerMovement>();
        body = mv.Body;
        hc = me.GetComponent<HealthController>();
        gun = me.GunController;
        ident = me.identity;
        cam = im.PlayerCamera;

        // Bones must animate with no camera looking, because hit boxes ride on them.
        foreach (PlayerManager p in mc.Players)
            foreach (Animator an in p.GetComponentsInChildren<Animator>(true))
                an.cullingMode = AnimatorCullingMode.AlwaysAnimate;

        // Cameras only render on request (Shot): rendering is the main cost of a frame.
        foreach (Camera c in UnityEngine.Object.FindObjectsByType<Camera>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
            c.enabled = false;

        tick = 0; f0 = Time.frameCount; t0 = Time.timeAsDouble;
        shots = 0; hits = 0; kills = 0; chipsGot = 0; noAmmo = 0; dmgDealt = 0f;
        alive = true; doneFlag = false; doneReason = null;
        lastFire = 0; lastCrouch = 0; aFire = 0; aCrouch = 0;
        im.CrouchActive = false;
        episodeLive = true; pendingStepReply = false;
        evs.Clear();
        lastPos = body.position;
        lastEye = im.transform.position;
        if (standEye < 0f) standEye = lastEye.y - lastPos.y;
        UnityEngine.Random.InitState(seed * 31 + 7);
        foreach (PlayerManager p in mc.Players) SeedGun(p);

        hc.onDamageTaken += (h, dmg, info) => Damaged(me, h, dmg, info);
        foreach (PlayerManager b in bots)
        {
            PlayerManager bb = b;
            botHc[b].onDamageTaken += (h, dmg, info) => Damaged(bb, h, dmg, info);
        }
        foreach (PlayerManager p in mc.Players) p.onDeath += Died;
        gun.onFireStart += st => { if (episodeLive) { shots++; Ev("weapon_fired", "self", null, null, WeaponName()); } };
        gun.onFireNoAmmo += st => { if (episodeLive) noAmmo++; };
        ident.onChipGain -= ChipGain;
        ident.onChipGain += ChipGain;
        mc.onOutcomeDecided += OutcomeDecided;
        Ev("round_start", null, null, null, "seed " + seed + " map " + map);
    }

    // BulletController and two bullet modifiers hold a System.Random made with the time-based
    // default seed, which sets the spread of every shot. Same generator, seeded from the episode.
    static void SeedGun(PlayerManager p)
    {
        GunController g = p.GunController;
        var list = new List<MonoBehaviour>(g.GetComponentsInChildren<MonoBehaviour>(true));
        if (g.projectile != null) list.Add(g.projectile);
        int k = 0;
        foreach (MonoBehaviour b in list)
            foreach (FieldInfo fi in b.GetType().GetFields(Any))
                if (fi.FieldType == typeof(System.Random))
                    fi.SetValue(b, new System.Random(seed * 1009 + (int)p.id * 97 + k++));
    }

    static string Pid(PlayerManager p)
    {
        if (p == null) return null;
        return p == me ? "self" : "p" + p.id;
    }

    static void Ev(string type, string src, string tgt, float? amount, string detail)
    {
        var sb = new StringBuilder("{\"type\":\"").Append(type).Append("\",\"tick\":").Append(tick);
        sb.Append(",\"source\":").Append(src == null ? "null" : Q(src));
        sb.Append(",\"target\":").Append(tgt == null ? "null" : Q(tgt));
        sb.Append(",\"amount\":").Append(amount.HasValue ? F(amount.Value) : "null");
        sb.Append(",\"detail\":").Append(detail == null ? "null" : Q(detail)).Append('}');
        evs.Add(sb.ToString());
    }

    static void Damaged(PlayerManager victim, HealthController h, float dmg, DamageInfo info)
    {
        if (!episodeLive) return;
        string det = info.damageType.ToString() + (info.isCritical ? " critical" : "");
        PlayerManager src = info.sourcePlayer;
        if (victim == me)
        {
            bool self = src == me || src == null;
            Ev("damage_taken", self ? (src == null ? null : "self") : Pid(src), "self", dmg, self ? det + " self_or_hazard" : det);
        }
        else if (src == me)
        {
            hits++; dmgDealt += dmg;
            Ev("hit", "self", Pid(victim), dmg, det);
            Ev("damage_dealt", "self", Pid(victim), dmg, det);
        }
    }

    static void Died(PlayerManager killer, PlayerManager victim, DamageInfo info)
    {
        if (!episodeLive) return;
        if (victim == me)
        {
            if (!alive) return;
            alive = false; doneFlag = true; doneReason = "death";
            string det = info.damageType.ToString();
            if (killer == me || killer == null) det += " self_or_hazard";
            Ev("death", killer == me ? "self" : Pid(killer), "self", null, det);
            Ev("round_end", null, null, null, "death");
            return;
        }
        if (killer == me)
        {
            kills++;
            // PlayerManager.OnDeath credits the last hitter when a body kills itself.
            string det = info.sourcePlayer == me ? info.damageType.ToString()
                : info.damageType + " credited_last_hit_after_self_or_hazard_death";
            Ev("kill", "self", Pid(victim), null, det);
        }
    }

    static void ChipGain(int amount)
    {
        if (!episodeLive) return;
        chipsGot += amount;
        Ev("pickup", "self", null, amount, "chips");
    }

    static void OutcomeDecided()
    {
        if (!episodeLive || doneFlag) return;
        doneFlag = true;
        Round r = MatchController.Singleton.LastRound;
        string why = r != null && r.Winner.HasValue ? (me != null && r.Winner.Value == me.id ? "won" : "lost") : "timer";
        doneReason = "round_end";
        Ev("round_end", null, null, null, why);
    }

    static string WeaponName()
    {
        if (ident == null) return "gun";
        return ident.Body.id + "+" + ident.Barrel.id + (ident.Extension != null ? "+" + ident.Extension.id : "");
    }

    // ------------------------------------------------------------- observation

    static string ObsJson()
    {
        var sb = new StringBuilder(2048);
        sb.Append("{\"tick\":").Append(Time.frameCount - f0);
        sb.Append(",\"time\":").Append((Time.timeAsDouble - t0).ToString("R", CultureInfo.InvariantCulture));
        bool have = me != null && body != null && im != null;
        Vector3 pos = have ? body.position : lastPos;
        Vector3 vel = have && alive ? body.velocity : Vector3.zero;
        Vector3 eye = have ? im.transform.position : lastEye;
        if (have && mv != null && alive)
        {
            Vector2 a = (Vector2)fAim.GetValue(mv);
            lastYaw = a.x * Mathf.Rad2Deg; lastPitch = a.y * Mathf.Rad2Deg;
        }
        lastPos = pos; lastEye = eye;
        sb.Append(",\"pos\":").Append(V(pos)).Append(",\"vel\":").Append(V(vel)).Append(",\"eye\":").Append(V(eye));
        sb.Append(",\"yaw\":").Append(F(lastYaw)).Append(",\"pitch\":").Append(F(lastPitch));
        sb.Append(",\"hp\":").Append(F(have && hc != null ? hc.CurrentHealth : 0f));
        sb.Append(",\"hp_max\":").Append(hc != null ? hc.MaxHealth : 100);
        sb.Append(",\"alive\":").Append(alive ? "true" : "false");
        sb.Append(",\"crouched\":").Append(have && mv != null && mv.IsCrouching ? "true" : "false");
        sb.Append(",\"fov\":").Append(cam != null ? F(cam.fieldOfView) : "null");
        sb.Append(",\"weapon\":").Append(Q(WeaponName()));
        bool g = gun != null && gun.stats != null;
        sb.Append(",\"ammo\":").Append(g ? gun.stats.Ammo.ToString(CultureInfo.InvariantCulture) : "null");
        sb.Append(",\"mag\":").Append(g ? gun.stats.MagazineSize.ToString(CultureInfo.InvariantCulture) : "null");

        sb.Append(",\"actors\":[");
        bool first = true;
        foreach (PlayerManager b in bots)
        {
            if (b == null) continue;
            if (!first) sb.Append(',');
            first = false;
            Vector3 aim = b.AiAimSpot != null ? b.AiAimSpot.position : b.transform.position;
            sb.Append("{\"id\":").Append(Q("p" + b.id)).Append(",\"pos\":").Append(V(b.transform.position));
            sb.Append(",\"aim\":").Append(V(aim));
            sb.Append(",\"hp\":").Append(F(botHc[b].CurrentHealth));
            sb.Append(",\"alive\":").Append(b.IsAlive ? "true" : "false");
            sb.Append(",\"los\":").Append(Los(eye, aim) ? "true" : "false").Append('}');
        }
        sb.Append(']');

        sb.Append(",\"events\":[").Append(string.Join(",", evs.ToArray())).Append(']');
        evs.Clear();
        sb.Append(",\"done\":").Append(doneFlag ? "true" : "false");
        sb.Append(",\"reason\":").Append(doneReason == null ? "null" : Q(doneReason));
        MatchController mc = MatchController.Singleton;
        sb.Append(",\"extra\":{\"chips\":").Append(ident != null ? ident.Chips : 0);
        sb.Append(",\"chips_gained\":").Append(chipsGot);
        sb.Append(",\"shots\":").Append(shots).Append(",\"hits\":").Append(hits).Append(",\"kills_agent\":").Append(kills);
        sb.Append(",\"damage_dealt_total\":").Append(F(dmgDealt)).Append(",\"dry_fires\":").Append(noAmmo);
        sb.Append(",\"round_elapsed\":").Append(F(mc != null && mc.roundTimer != null ? mc.roundTimer.ElapsedTime : -1f));
        sb.Append(",\"round_length\":").Append(F(MatchRules.Singleton != null ? MatchRules.Current.RoundLength : -1f));
        sb.Append(",\"game_mode\":").Append(Q(MatchRules.Singleton != null ? MatchRules.Current.GameMode.ToString() : "?"));
        sb.Append(",\"scene\":").Append(Q(SceneManager.GetActiveScene().name));
        sb.Append(",\"load_frames\":").Append(loadFrames);
        sb.Append(",\"rng\":").Append(Q(JsonUtility.ToJson(UnityEngine.Random.state).Replace("\"", "")));
        sb.Append(",\"fixed_time\":").Append(F(Time.fixedTime));
        sb.Append(",\"bot_ammo\":\"");
        foreach (PlayerManager b in bots) if (b != null && b.GunController != null && b.GunController.stats != null) sb.Append(b.GunController.stats.Ammo).Append(' ');
        sb.Append('"');
        sb.Append(",\"eye_height_now\":").Append(F(eye.y - pos.y));
        sb.Append(",\"eye_height_stand\":").Append(F(standEye));
        sb.Append(",\"in_air\":").Append(have && mv != null && mv.StateIsAir ? "true" : "false");
        sb.Append("}}");
        return sb.ToString();
    }

    // A ray from the agent's eye to the bot's aim spot on the layers a shot can hit
    // (PlayerManager.HitMask, the mask UpdateAimTarget uses). Bodies of players do not block it:
    // the ray ends inside the target's own hit boxes, and the game's own AI test ignores them too.
    static readonly RaycastHit[] losHits = new RaycastHit[32];
    static bool Los(Vector3 eye, Vector3 target)
    {
        Vector3 d = target - eye;
        float dist = d.magnitude;
        if (dist < 0.2f) return true;
        int n = Physics.RaycastNonAlloc(eye, d / dist, losHits, dist - 0.05f, me != null ? me.HitMask : 9, QueryTriggerInteraction.Ignore);
        for (int i = 0; i < n; i++)
            if (losHits[i].collider.GetComponentInParent<PlayerManager>() == null) return false;
        return true;
    }

    // ------------------------------------------------------------- screenshot

    static string Shot(string path, int w, int h)
    {
        if (SystemInfo.graphicsDeviceType == UnityEngine.Rendering.GraphicsDeviceType.Null)
            return "{\"ok\":false,\"error\":\"no graphics device\"}";
        if (cam == null) return "{\"ok\":false,\"error\":\"no camera\"}";
        var rt = new RenderTexture(w, h, 24, RenderTextureFormat.ARGB32);
        RenderTexture prev = cam.targetTexture;
        bool was = cam.enabled;
        cam.targetTexture = rt;
        cam.enabled = true;
        cam.Render();
        cam.enabled = was;
        cam.targetTexture = prev;
        var old = RenderTexture.active;
        RenderTexture.active = rt;
        var tex = new Texture2D(w, h, TextureFormat.RGB24, false);
        tex.ReadPixels(new Rect(0, 0, w, h), 0, 0);
        tex.Apply();
        RenderTexture.active = old;
        File.WriteAllBytes(path, ImageConversion.EncodeToPNG(tex));
        UnityEngine.Object.Destroy(tex);
        rt.Release();
        return "{\"ok\":true,\"path\":" + Q(path) + "}";
    }

    // ------------------------------------------------------------- tiny json

    static string F(float v) { return v.ToString("R", CultureInfo.InvariantCulture); }
    static string V(Vector3 v) { return "[" + F(v.x) + "," + F(v.y) + "," + F(v.z) + "]"; }

    static string Q(string s)
    {
        var sb = new StringBuilder("\"");
        foreach (char c in s)
        {
            if (c == '"' || c == '\\') sb.Append('\\').Append(c);
            else if (c < 32) sb.Append(' ');
            else sb.Append(c);
        }
        return sb.Append('"').ToString();
    }

    static int ValueAt(string line, string key)
    {
        int i = line.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
        if (i < 0) return -1;
        i = line.IndexOf(':', i) + 1;
        while (line[i] == ' ') i++;
        return i;
    }

    static string JStr(string line, string key)
    {
        int i = ValueAt(line, key);
        if (i < 0 || line[i] != '"') return null;
        var sb = new StringBuilder();
        for (i++; i < line.Length && line[i] != '"'; i++)
        {
            if (line[i] == '\\') i++;
            sb.Append(line[i]);
        }
        return sb.ToString();
    }

    static double JNum(string line, string key)
    {
        int i = ValueAt(line, key);
        if (i < 0) return 0;
        int j = i;
        while (j < line.Length && "+-0123456789.eE".IndexOf(line[j]) >= 0) j++;
        return double.Parse(line.Substring(i, j - i), CultureInfo.InvariantCulture);
    }

    static int[] JInts(string line, string key)
    {
        int i = ValueAt(line, key);
        int j = line.IndexOf(']', i);
        string[] parts = line.Substring(i + 1, j - i - 1).Split(',');
        var r = new int[parts.Length];
        for (int k = 0; k < parts.Length; k++) r[k] = int.Parse(parts[k].Trim(), CultureInfo.InvariantCulture);
        return r;
    }
}
