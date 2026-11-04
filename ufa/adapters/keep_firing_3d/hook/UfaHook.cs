// UFA T1 hook for Keep Firing 3D (Unity 6000.0.66f2, Mono). Loaded by the player through an
// extra entry in the WORKING COPY's RuntimeInitializeOnLoads.json and ScriptingAssemblies.json,
// so Assembly-CSharp.dll stays byte identical to the release. Without the environment variable
// UFA_PORT every entry point returns at once and the game plays as shipped.
//
// Lockstep: Time.captureDeltaTime = 1/60, one control step is 8 frames (133.3 ms of game time),
// and the main thread blocks in a PlayerLoop callback between steps. Input is replayed per frame
// by mirroring UserControl.Update (which is disabled, since batchmode has no keyboard) and by
// writing FPSView.look, which FPSView.Update then applies itself.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using UnityEngine;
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
    const int GameScene = 1;
    const int SettleFrames = 6;
    const int MaxSettleFrames = 240;
    const BindingFlags Any = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;

    static TcpListener listener;
    static TcpClient client;
    static NetworkStream stream;
    static StreamReader reader;
    static bool dead, connected;

    enum Phase { Idle, Stepping, Align, Loading }
    static Phase phase = Phase.Idle;
    static int framesLeft, settle, seed;
    static long frameN;
    static bool pendingStepReply;

    // current action
    static int aMove, aTurn, aPitch, aFire, aJump;
    static bool firstFrame;
    static bool aHasLook;
    static float aLookYaw, aLookPitch;                // canonical degrees for the whole step

    // episode counters
    static long tick;
    static float clock0, fclock0, uclock0, rclock0;   // engine clocks at episode start
    static bool episodeLive, alive, doneFlag;
    static string doneReason;
    static readonly List<string> evs = new List<string>();

    // game references, renewed on every load of the Game scene
    static Player player;
    static StatsContainer pStats;
    static Health pHealth;
    static UserControl ctl;
    static Movement_Basic pMove;
    static Rigidbody pRb;
    static Transform viewRel, correctionView;
    static Weapon gun;
    static FPSView fps;
    static LayerMask hitLayer;
    static EnemyManager enemyMgr;
    static Camera[] cams = new Camera[0];
    static Vector3 lastPos;
    static Vector2 look;
    static int lastEnemyCount;
    static int nextId, shots, kills, selfDestructs;
    static readonly HashSet<Enemy> wired = new HashSet<Enemy>();
    static readonly Dictionary<Enemy, int> ids = new Dictionary<Enemy, int>();
    static readonly Dictionary<Enemy, Health> eHealth = new Dictionary<Enemy, Health>();
    static readonly Dictionary<Enemy, StatsContainer> eStats = new Dictionary<Enemy, StatsContainer>();
    static readonly Dictionary<Enemy, Rigidbody> eRb = new Dictionary<Enemy, Rigidbody>();

    static readonly FieldInfo fPlayerStats = typeof(Player).GetField("stats", Any);
    static readonly FieldInfo fHealthStats = typeof(Health).GetField("stats", Any);
    static readonly FieldInfo fCtlMove = typeof(UserControl).GetField("movement", Any);
    static readonly FieldInfo fCtlView = typeof(UserControl).GetField("viewRelativeDirection", Any);
    static readonly FieldInfo fCtlGun = typeof(UserControl).GetField("gun", Any);
    static readonly FieldInfo fCtlFc = typeof(UserControl).GetField("firepointCorrection", Any);
    static readonly FieldInfo fCtlDir = typeof(UserControl).GetField("controlDirection", Any);
    static readonly FieldInfo fMoveRb = typeof(Movement_Basic).GetField("rb", Any);
    static readonly FieldInfo fFcView = typeof(FirepointCorrection).GetField("correctionView", Any);
    static readonly FieldInfo fFcMask = typeof(FirepointCorrection).GetField("hitlayer", Any);
    static readonly FieldInfo fFpsLook = typeof(FPSView).GetField("look", Any);
    static readonly FieldInfo fEnemyHealth = typeof(Enemy).GetField("health", Any);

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
        if (episodeLive) Ev("error", null, null, null, Trunc(msg, 160));
    }

    static string Trunc(string s, int n) { return s == null || s.Length <= n ? s : s.Substring(0, n); }

    // ------------------------------------------------------------- frame driver

    static void OnEarly()
    {
        if (dead) return;
        frameN++;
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
                Reply("{\"ok\":true,\"hello\":\"keep_firing_3d\",\"frame_dt\":" + F(FrameDt) + ",\"frames_per_step\":" + FramesPerStep + "}");
            }
            switch (phase)
            {
                case Phase.Stepping:
                    ApplyFrame();
                    if (--framesLeft == 0) phase = Phase.Idle;
                    return;
                case Phase.Align:
                    // Physics runs at 50 Hz against 60 frames per second, a 6 frame cycle. A load
                    // that starts on the same point of that cycle gives every episode one phase.
                    if (frameN % 6 == 0)
                    {
                        episodeLive = false;
                        SceneManager.LoadScene(GameScene, LoadSceneMode.Single);
                        settle = MaxSettleFrames;
                        phase = Phase.Loading;
                    }
                    return;
                case Phase.Loading:
                    // The body spawns about 2.5 units above the floor. The episode starts once it
                    // has landed, because a jump needs the charge that the landing gives it.
                    if (--settle > 0 && (settle > MaxSettleFrames - SettleFrames || player == null || !pMove.IsGrounded)) return;
                    if (player == null) { settle = SettleFrames; return; }
                    ForceRate();
                    BeginEpisode();
                    phase = Phase.Idle;
                    Reply(ObsJson());
                    break;
                case Phase.Idle:
                    if (episodeLive && pendingStepReply)
                    {
                        pendingStepReply = false;
                        ForceRate();
                        WireNewEnemies();
                        Reply(ObsJson());
                    }
                    break;
            }
            ReadCommands();
        }
        catch (Exception e)
        {
            Debug.LogWarning("UFA hook stopping: " + e);
            dead = true;
            Application.Quit();
        }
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
                phase = Phase.Align;
                return;
            }
            if (cmd == "step")
            {
                if (!episodeLive) { Reply("{\"error\":\"step before reset\"}"); continue; }
                int[] a = JInts(line, "a");
                aMove = a[0]; aTurn = a[1]; aPitch = a[2]; aFire = a[3]; aJump = a[4];
                float[] lk = JFloats(line, "lk");
                aHasLook = lk != null && lk.Length == 2;
                aLookYaw = aHasLook ? lk[0] : 0f; aLookPitch = aHasLook ? lk[1] : 0f;
                framesLeft = FramesPerStep - 1;
                firstFrame = true;
                pendingStepReply = true;
                phase = Phase.Stepping;
                ApplyFrame();
                return;
            }
            if (cmd == "screenshot") { Reply(Shot(JStr(line, "path"), (int)JNum(line, "w"), (int)JNum(line, "h"))); continue; }
            if (cmd == "bounds") { Reply(BoundsJson()); continue; }
            if (cmd == "ping") { Reply("{\"ok\":true,\"frame\":" + frameN + ",\"scene\":\"" + SceneManager.GetActiveScene().name + "\",\"gfx\":\"" + SystemInfo.graphicsDeviceType + "\"}"); continue; }
            if (cmd == "close") { Reply("{\"ok\":true}"); dead = true; Application.Quit(); return; }
            Reply("{\"error\":\"unknown cmd\"}");
        }
    }

    static void Reply(string s)
    {
        byte[] b = Encoding.UTF8.GetBytes(s + "\n");
        stream.Write(b, 0, b.Length);
    }

    // ------------------------------------------------------------- input, one frame

    static void ApplyFrame()
    {
        tick++;
        WireNewEnemies();
        if (!alive || player == null) return;
        float yawStep = 0f;
        switch (aTurn)
        {
            case 1: yawStep = -9.2f; break;
            case 2: yawStep = 9.2f; break;
            case 3: yawStep = -27.5f; break;
            case 4: yawStep = 27.5f; break;
        }
        float pitchStep = aPitch == 1 ? -9.2f : aPitch == 2 ? 9.2f : 0f;
        look.y += yawStep / FramesPerStep;
        look.x = Mathf.Clamp(look.x + pitchStep / FramesPerStep, -90f, 90f);
        if (aHasLook)
        {
            // canonical +dyaw turns left (view yaw decreases), +dpitch looks up (view pitch decreases);
            // one eighth of the step per frame, never the whole step in one frame
            look.y -= aLookYaw / FramesPerStep;
            look.x = Mathf.Clamp(look.x - aLookPitch / FramesPerStep, -90f, 90f);
        }
        fFpsLook.SetValue(fps, look);

        // the body of UserControl.Update with the key tests replaced by the action
        Vector3 c = Vector3.zero;
        if (aMove == 1) c = Vector3.forward;
        else if (aMove == 2) c = Vector3.back;
        else if (aMove == 3) c = Vector3.left;
        else if (aMove == 4) c = Vector3.right;
        fCtlDir.SetValue(ctl, c);
        pMove.MoveDirection = viewRel.TransformDirection(c);
        if (aJump != 0 && firstFrame) pMove.JumpWithCount();
        firstFrame = false;
        if (aFire != 0 && gun.ReadyToPerform) gun.PerformAttack();
    }

    // ------------------------------------------------------------- scene and events

    static void OnSceneLoaded(Scene s, LoadSceneMode m)
    {
        if (s.buildIndex != GameScene) return;
        UnityEngine.Random.InitState(seed);
        player = UnityEngine.Object.FindFirstObjectByType<Player>();
        pStats = (StatsContainer)fPlayerStats.GetValue(player);
        pHealth = player.Health;
        ctl = UnityEngine.Object.FindFirstObjectByType<UserControl>();
        ctl.enabled = false;
        pMove = (Movement_Basic)fCtlMove.GetValue(ctl);
        pRb = (Rigidbody)fMoveRb.GetValue(pMove);
        viewRel = (Transform)fCtlView.GetValue(ctl);
        gun = (Weapon)fCtlGun.GetValue(ctl);
        var fc = (FirepointCorrection)fCtlFc.GetValue(ctl);
        correctionView = (Transform)fFcView.GetValue(fc);
        hitLayer = (LayerMask)fFcMask.GetValue(fc);
        fps = UnityEngine.Object.FindFirstObjectByType<FPSView>();
        enemyMgr = UnityEngine.Object.FindFirstObjectByType<EnemyManager>();
        look = (Vector2)fFpsLook.GetValue(fps);
        cams = UnityEngine.Object.FindObjectsByType<Camera>(FindObjectsInactive.Exclude, FindObjectsSortMode.None);
        Array.Sort(cams, (a, b) => a.depth.CompareTo(b.depth));
        foreach (var cam in cams) cam.enabled = false;    // rendered on demand by Shot
        pHealth.onHurt += PlayerHurt;
        pHealth.OnDie += PlayerDied;
        gun.onAttack += Fired;
        PlayManager.i.ProgressionManager.level.onLeveling += Leveled;
        wired.Clear(); ids.Clear(); eHealth.Clear(); eStats.Clear(); eRb.Clear();
        lastEnemyCount = -1;
    }

    static void BeginEpisode()
    {
        clock0 = Time.time; fclock0 = Time.fixedTime; uclock0 = Time.unscaledTime; rclock0 = Time.realtimeSinceStartup;
        tick = 0; nextId = 1; shots = 0; kills = 0; selfDestructs = 0;
        alive = true; doneFlag = false; doneReason = null;
        episodeLive = true; pendingStepReply = false;
        evs.Clear();
        lastPos = pRb.position;
        ids.Clear();
        Ev("round_start", null, null, null, "seed " + seed);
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

    static void PlayerHurt(float amount)
    {
        if (episodeLive && amount > 0) Ev("damage_taken", null, "self", amount, null);
    }

    static void PlayerDied()
    {
        if (!episodeLive) return;
        alive = false; doneFlag = true; doneReason = "death";
        Ev("death", null, "self", null, null);
        Ev("round_end", null, null, null, "death");
    }

    static void Fired()
    {
        if (!episodeLive) return;
        shots++;
        Ev("weapon_fired", "self", null, null, "gun");
    }

    static void Leveled(float cur, float prev)
    {
        if (episodeLive) Ev("objective", "self", null, cur, "level_up");
    }

    static void WireNewEnemies()
    {
        if (enemyMgr == null) return;
        var set = enemyMgr.Enemies;
        if (set.Count == lastEnemyCount) return;
        lastEnemyCount = set.Count;
        foreach (Enemy e in set)
        {
            if (!wired.Add(e)) continue;
            Enemy en = e;
            Health h = (Health)fEnemyHealth.GetValue(en);
            eHealth[en] = h;
            eStats[en] = (StatsContainer)fHealthStats.GetValue(h);
            Rigidbody rb = en.GetComponentInChildren<Rigidbody>(true);
            eRb[en] = rb != null ? rb : en.GetComponentInParent<Rigidbody>(true);
            h.onHurt += a => EnemyHurt(en, a);
            h.OnDie += () => EnemyDied(en);
        }
    }

    static int IdOf(Enemy e)
    {
        int v;
        if (!ids.TryGetValue(e, out v)) { v = nextId++; ids[e] = v; }
        return v;
    }

    static void EnemyHurt(Enemy e, float amount)
    {
        if (!episodeLive || amount <= 0) return;
        string t = "e" + IdOf(e);
        Ev("hit", "self", t, amount, null);
        Ev("damage_dealt", "self", t, amount, null);
    }

    static void EnemyDied(Enemy e)
    {
        if (!episodeLive || !alive) return;
        if (EnemyHp(e) <= 0f) { kills++; Ev("kill", "self", "e" + IdOf(e), null, e.gameObject.name); }
        else selfDestructs++;                             // Caster_Ext_DieOnCast: no one killed it
    }

    static float EnemyHp(Enemy e)
    {
        StatsContainer s = eStats[e];
        var cur = StatRef.i.survival.currentHealth;
        return s.Contain(cur) ? s.Get(cur) : 0f;
    }

    // ------------------------------------------------------------- observation

    static string ObsJson()
    {
        var sb = new StringBuilder(2048);
        sb.Append("{\"tick\":").Append(tick);
        // game clock read from the engine: Time.time advances by captureDeltaTime per frame and by 0 when
        // timeScale is 0. Time.fixedTime is the physics clock. unscaled and real are diagnostics only.
        sb.Append(",\"clock\":").Append(F(Time.time - clock0)).Append(",\"fclock\":").Append(F(Time.fixedTime - fclock0));
        sb.Append(",\"uclock\":").Append(F(Time.unscaledTime - uclock0)).Append(",\"rclock\":").Append(F(Time.realtimeSinceStartup - rclock0));
        var stat = StatRef.i;
        Vector3 pos = pRb != null ? pRb.position : lastPos;
        Vector3 vel = (alive && pRb != null) ? pRb.linearVelocity : Vector3.zero;
        lastPos = pos;
        float hp = pStats.Get(stat.survival.currentHealth);
        float hpMax = pStats.Contain(stat.survival.maxHealth) ? pStats.Get(stat.survival.maxHealth)
            : player != null && player.FinalStats != null && player.FinalStats.Contain(stat.survival.maxHealth) ? player.FinalStats.Get(stat.survival.maxHealth) : -1f;
        Camera cam = cams.Length > 0 ? cams[0] : null;
        sb.Append(",\"pos\":").Append(V(pos)).Append(",\"vel\":").Append(V(vel));
        sb.Append(",\"look\":[").Append(F(look.x)).Append(',').Append(F(look.y)).Append(']');
        sb.Append(",\"hp\":").Append(F(hp)).Append(",\"hp_max\":").Append(F(hpMax));
        sb.Append(",\"alive\":").Append(alive ? "true" : "false");
        sb.Append(",\"grounded\":").Append(pMove != null && pMove.IsGrounded ? "true" : "false");
        sb.Append(",\"fov\":").Append(cam != null ? F(cam.fieldOfView) : "null");
        sb.Append(",\"aspect\":").Append(cam != null ? F(cam.aspect) : "null");
        Vector3 eye = correctionView != null ? correctionView.position : pos;
        sb.Append(",\"eye\":").Append(V(eye));

        // new activations get the next id in a stable order
        var fresh = new List<Enemy>();
        var active = new List<Enemy>();
        foreach (Enemy e in enemyMgr.Enemies)
        {
            if (e == null) continue;
            Health h;
            if (!e.gameObject.activeInHierarchy || !eHealth.TryGetValue(e, out h) || !h.gameObject.activeInHierarchy)
            {
                ids.Remove(e);
                continue;
            }
            active.Add(e);
            if (!ids.ContainsKey(e)) fresh.Add(e);
        }
        fresh.Sort((a, b) =>
        {
            Vector3 pa = eRb[a].position, pb = eRb[b].position;
            int c = pa.x.CompareTo(pb.x);
            return c != 0 ? c : pa.z.CompareTo(pb.z);
        });
        foreach (Enemy e in fresh) IdOf(e);
        active.Sort((a, b) => ids[a].CompareTo(ids[b]));

        sb.Append(",\"actors\":[");
        bool first = true;
        foreach (Enemy e in active)
        {
            Vector3 p = eRb[e].position;
            if (!first) sb.Append(',');
            first = false;
            sb.Append("{\"id\":\"e").Append(ids[e]).Append("\",\"name\":").Append(Q(e.gameObject.name));
            sb.Append(",\"pos\":").Append(V(p)).Append(",\"hp\":").Append(F(EnemyHp(e)));
            sb.Append(",\"los\":").Append(Los(eye, p) ? "true" : "false").Append('}');
        }
        sb.Append(']');

        sb.Append(",\"events\":[").Append(string.Join(",", evs.ToArray())).Append(']');
        evs.Clear();
        sb.Append(",\"done\":").Append(doneFlag ? "true" : "false");
        sb.Append(",\"reason\":").Append(doneReason == null ? "null" : Q(doneReason));
        var pm = PlayManager.i.ProgressionManager;
        sb.Append(",\"extra\":{\"score\":").Append(pm.score.CurrentScore);
        sb.Append(",\"level\":").Append(pm.level.CurrentLevel);
        sb.Append(",\"combo\":").Append(pm.score.combo.CurrentCombo);
        sb.Append(",\"kills_game\":").Append(enemyMgr.killCount);
        sb.Append(",\"kills_agent\":").Append(kills);
        sb.Append(",\"self_destructs\":").Append(selfDestructs);
        sb.Append(",\"shots\":").Append(shots);
        sb.Append(",\"alive_time\":").Append(F(player != null ? player.AliveTime : 0f));
        sb.Append(",\"damage_stat\":").Append(F(pStats.Contain(stat.combat.damage) ? pStats.Get(stat.combat.damage) : 0f));
        sb.Append("}}");
        return sb.ToString();
    }

    // diagnostics: position and collider bounds of every active enemy, for measuring target_height
    static string BoundsJson()
    {
        var sb = new StringBuilder("{\"enemies\":[");
        bool first = true;
        foreach (Enemy e in enemyMgr.Enemies)
        {
            if (e == null || !e.gameObject.activeInHierarchy || !eRb.ContainsKey(e)) continue;
            if (!first) sb.Append(',');
            first = false;
            sb.Append("{\"name\":").Append(Q(e.gameObject.name)).Append(",\"pos\":").Append(V(eRb[e].position)).Append(",\"cols\":[");
            bool f2 = true;
            foreach (Collider c in e.GetComponentsInChildren<Collider>())
            {
                if (!f2) sb.Append(',');
                f2 = false;
                sb.Append("{\"hurt\":").Append(HurtboxCache.i.Dictionary.ContainsKey(c.gameObject) ? "true" : "false");
                sb.Append(",\"trig\":").Append(c.isTrigger ? "true" : "false");
                sb.Append(",\"c\":").Append(V(c.bounds.center)).Append(",\"x\":").Append(V(c.bounds.extents)).Append('}');
            }
            sb.Append("]}");
        }
        return sb.Append("]}").ToString();
    }

    static bool Los(Vector3 eye, Vector3 target)
    {
        Vector3 d = target - eye;
        float dist = d.magnitude;
        RaycastHit hit;
        if (dist < 1e-3f) return true;
        if (!Physics.Raycast(eye, d / dist, out hit, dist, hitLayer)) return true;
        return HurtboxCache.i.Dictionary.ContainsKey(hit.collider.gameObject);
    }

    // ------------------------------------------------------------- screenshot

    static string Shot(string path, int w, int h)
    {
        if (SystemInfo.graphicsDeviceType == UnityEngine.Rendering.GraphicsDeviceType.Null)
            return "{\"ok\":false,\"error\":\"no graphics device\"}";
        var rt = new RenderTexture(w, h, 24, RenderTextureFormat.ARGB32);
        var canvases = UnityEngine.Object.FindObjectsByType<Canvas>(FindObjectsSortMode.None);
        var modes = new RenderMode[canvases.Length];
        var uiCam = cams[cams.Length - 1];
        int uiMask = uiCam.cullingMask;
        uiCam.cullingMask = uiMask | (1 << LayerMask.NameToLayer("UI"));
        for (int i = 0; i < canvases.Length; i++)
        {
            modes[i] = canvases[i].renderMode;
            if (modes[i] == RenderMode.ScreenSpaceOverlay && canvases[i].isRootCanvas)
            {
                canvases[i].renderMode = RenderMode.ScreenSpaceCamera;
                canvases[i].worldCamera = uiCam;
                canvases[i].planeDistance = 0.5f;
            }
        }
        Canvas.ForceUpdateCanvases();
        foreach (var c in cams)
        {
            RenderTexture prev = c.targetTexture;
            c.targetTexture = rt;
            c.Render();
            c.targetTexture = prev;
        }
        var old = RenderTexture.active;
        RenderTexture.active = rt;
        var tex = new Texture2D(w, h, TextureFormat.RGB24, false);
        tex.ReadPixels(new Rect(0, 0, w, h), 0, 0);
        tex.Apply();
        RenderTexture.active = old;
        File.WriteAllBytes(path, ImageConversion.EncodeToPNG(tex));
        UnityEngine.Object.Destroy(tex);
        rt.Release();
        uiCam.cullingMask = uiMask;
        for (int i = 0; i < canvases.Length; i++) canvases[i].renderMode = modes[i];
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
        for (i++; line[i] != '"'; i++)
        {
            if (line[i] == '\\') i++;
            sb.Append(line[i]);
        }
        return sb.ToString();
    }

    static double JNum(string line, string key)
    {
        int i = ValueAt(line, key);
        int j = i;
        while (j < line.Length && (char.IsDigit(line[j]) || line[j] == '-' || line[j] == '.')) j++;
        return double.Parse(line.Substring(i, j - i), CultureInfo.InvariantCulture);
    }

    static float[] JFloats(string line, string key)
    {
        int i = ValueAt(line, key);
        if (i < 0 || line[i] != '[') return null;
        int j = line.IndexOf(']', i);
        string[] p = line.Substring(i + 1, j - i - 1).Split(',');
        var r = new float[p.Length];
        for (int k = 0; k < p.Length; k++) r[k] = float.Parse(p[k].Trim(), CultureInfo.InvariantCulture);
        return r;
    }

    static int[] JInts(string line, string key)
    {
        int i = ValueAt(line, key);
        int j = line.IndexOf(']', i);
        string[] p = line.Substring(i + 1, j - i - 1).Split(',');
        var r = new int[p.Length];
        for (int k = 0; k < p.Length; k++) r[k] = int.Parse(p[k].Trim(), CultureInfo.InvariantCulture);
        return r;
    }
}
