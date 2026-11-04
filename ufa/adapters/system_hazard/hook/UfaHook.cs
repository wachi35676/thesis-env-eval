// UFA T1 hook for System Hazard (Unity 2017.3.1f1, Mono, .NET 3.5 profile). Loaded by a one call
// patch at the top of GameManager.Awake in the WORKING COPY's Assembly-CSharp.dll. UfaShim replaces
// the game's calls to Input, Time.time, PlayerPrefs and persistentDataPath and forwards to the
// engine unless the hook is armed. Without the environment variable UFA_PORT nothing is armed and
// the game plays as shipped.
//
// Lockstep: Time.captureFramerate = 60, one control step is 8 frames (133.3 ms of game time), and
// the main thread blocks in LateUpdate between steps. Input reaches the game's own inputManeger,
// LaserGun and OpenDoorButton through UfaShim, so their code runs unmodified.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

public static class UfaBoot
{
    static bool started;

    public static void Init()
    {
        if (started) return;
        string port = Environment.GetEnvironmentVariable("UFA_PORT");
        if (string.IsNullOrEmpty(port)) return;           // disarmed: the game runs as shipped
        started = true;
        UfaShim.Arm(Environment.GetEnvironmentVariable("UFA_DATA"));
        var go = new GameObject("UfaHook");
        UnityEngine.Object.DontDestroyOnLoad(go);
        go.AddComponent<UfaHook>().Listen(int.Parse(port, CultureInfo.InvariantCulture));
    }
}

// Same names and signatures as the engine calls it replaces. The patcher matches on them.
public static class UfaShim
{
    static bool armed;
    static string dataPath;
    public static float axisH, axisV, mouseX, mouseY;
    public static bool fire, crouch, crouchDown, crouchUp, jumpDown, reloadDown;
    public static int useFrames;                          // frames left of the use press
    public static long frames;                            // game frames since the episode's load
    static readonly Dictionary<string, object> prefs = new Dictionary<string, object>();

    public static void Arm(string data) { armed = true; dataPath = data; }

    public static void ClearPresses() { crouchDown = crouchUp = jumpDown = reloadDown = false; }

    public static void ClearAll()
    {
        ClearPresses();
        axisH = axisV = mouseX = mouseY = 0f;
        fire = crouch = false;
        useFrames = 0;
    }

    // ---------------------------------------------------------------- Input
    public static float GetAxis(string n) { return armed ? Axis(n) : Input.GetAxis(n); }
    public static float GetAxisRaw(string n) { return armed ? Axis(n) : Input.GetAxisRaw(n); }

    static float Axis(string n)
    {
        switch (n)
        {
            case "Horizontal": return axisH;
            case "Vertical": return axisV;
            case "Mouse X": return mouseX;
            case "Mouse Y": return mouseY;
        }
        return 0f;
    }

    public static bool GetButton(string n)
    {
        if (!armed) return Input.GetButton(n);
        return n == "Fire1" ? fire : n == "Walk" ? crouch : false;
    }

    public static bool GetButtonDown(string n)
    {
        if (!armed) return Input.GetButtonDown(n);
        switch (n)
        {
            case "Jump": return jumpDown;
            case "Reload": return reloadDown;
            case "Walk": return crouchDown;
            case "ActiveDoor":
            case "Recovery": return useFrames > 0;
        }
        return false;
    }

    public static bool GetButtonUp(string n)
    {
        if (!armed) return Input.GetButtonUp(n);
        return n == "Walk" && crouchUp;
    }

    public static bool GetKey(KeyCode k) { return !armed && Input.GetKey(k); }
    public static bool GetKeyDown(KeyCode k) { return !armed && Input.GetKeyDown(k); }
    public static bool GetKeyUp(KeyCode k) { return !armed && Input.GetKeyUp(k); }
    public static bool GetKey(string k) { return !armed && Input.GetKey(k); }
    public static bool GetKeyDown(string k) { return !armed && Input.GetKeyDown(k); }
    public static bool GetKeyUp(string k) { return !armed && Input.GetKeyUp(k); }
    public static bool GetMouseButton(int b) { return !armed && Input.GetMouseButton(b); }
    public static bool GetMouseButtonDown(int b) { return !armed && Input.GetMouseButtonDown(b); }
    public static bool GetMouseButtonUp(int b) { return !armed && Input.GetMouseButtonUp(b); }
    public static bool get_anyKey() { return !armed && Input.anyKey; }
    public static bool get_anyKeyDown() { return !armed && Input.anyKeyDown; }

    // ---------------------------------------------------------------- clock
    // Time.time as frames over 60, so a float comparison such as the gun's nextTimeToFire does not
    // depend on how long the process has been running.
    public static float get_time() { return armed ? (float)(frames / 60.0) : Time.time; }

    // ---------------------------------------------------------------- persistence
    // Armed runs keep PlayerPrefs in memory and the save file inside the working copy.
    public static string get_persistentDataPath()
    {
        return armed && dataPath != null ? dataPath : Application.persistentDataPath;
    }

    public static int GetInt(string k, int d) { if (!armed) return PlayerPrefs.GetInt(k, d); object v; return prefs.TryGetValue(k, out v) ? (int)v : d; }
    public static int GetInt(string k) { return GetInt(k, 0); }
    public static void SetInt(string k, int v) { if (armed) prefs[k] = v; else PlayerPrefs.SetInt(k, v); }
    public static float GetFloat(string k, float d) { if (!armed) return PlayerPrefs.GetFloat(k, d); object v; return prefs.TryGetValue(k, out v) ? (float)v : d; }
    public static float GetFloat(string k) { return GetFloat(k, 0f); }
    public static void SetFloat(string k, float v) { if (armed) prefs[k] = v; else PlayerPrefs.SetFloat(k, v); }
    public static string GetString(string k, string d) { if (!armed) return PlayerPrefs.GetString(k, d); object v; return prefs.TryGetValue(k, out v) ? (string)v : d; }
    public static string GetString(string k) { return GetString(k, ""); }
    public static void SetString(string k, string v) { if (armed) prefs[k] = v; else PlayerPrefs.SetString(k, v); }
    public static bool HasKey(string k) { return armed ? prefs.ContainsKey(k) : PlayerPrefs.HasKey(k); }
    public static void DeleteKey(string k) { if (armed) prefs.Remove(k); else PlayerPrefs.DeleteKey(k); }
    public static void DeleteAll() { if (armed) prefs.Clear(); else PlayerPrefs.DeleteAll(); }
    public static void Save() { if (!armed) PlayerPrefs.Save(); }
}

public class UfaHook : MonoBehaviour
{
    const int FramesPerStep = 8;
    const int CaptureFps = 60;
    const int GameScene = 4;                              // GamePlay in the build settings
    const int MaxLoadFrames = 1800;
    const int SettleFrames = 6;
    const float RenderAspect = 16f / 9f;
    const BindingFlags Any = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public;

    TcpListener listener;
    TcpClient client;
    NetworkStream stream;
    StreamReader reader;
    bool dead, connected;

    enum Phase { Idle, Stepping, Align, Loading }
    Phase phase = Phase.Idle;
    int framesLeft, loadFrames, seed;
    long frameN;
    bool lastCrouch;

    long tick;
    float t0;
    bool episodeLive, doneFlag;
    string doneReason;
    readonly List<string> evs = new List<string>();

    // game references, renewed on every load of GamePlay
    bool sceneReady;
    PlayerBehaviour player;
    CharacterController body;
    inputManeger input;
    LaserGun gun;
    CameraBehaviour camBeh;
    Camera eyeCam;
    Camera[] cams = new Camera[0];
    float sensitivity = 3f;
    float lastEnergy, lastAmmo;
    int lastPacks, lastMags, shots, kills, hits;

    class Tr
    {
        public Component c;
        public string id, kind;
        public float last;
        public Collider body;
    }
    readonly List<Tr> enemies = new List<Tr>();

    LevelManager levelMgr;
    static readonly FieldInfo fIsLoading = typeof(LevelManager).GetField("isLoading", Any);
    static readonly MethodInfo mFadeIn = typeof(LevelManager).GetMethod("FadeIn", Any);
    static readonly MethodInfo mScene = typeof(LevelManager).GetMethod("UpdateSceneState", Any);
    static readonly FieldInfo fSens = typeof(inputManeger).GetField("sensitivity", Any);

    public void Listen(int port)
    {
        Application.runInBackground = true;
        Application.targetFrameRate = -1;
        QualitySettings.vSyncCount = 0;
        Time.captureFramerate = CaptureFps;
        AudioListener.pause = true;
        AudioListener.volume = 0f;
        Debug.unityLogger.filterLogType = LogType.Warning;  // the game logs on every frame
        Application.logMessageReceived += OnLog;
        SceneManager.sceneLoaded += OnSceneLoaded;
        listener = new TcpListener(IPAddress.Loopback, port);
        listener.Start();
    }

    void OnLog(string msg, string stack, LogType type)
    {
        if (type == LogType.Exception && episodeLive) Ev("error", null, null, null, Trunc(msg, 160));
    }

    static string Trunc(string s, int n) { return s == null || s.Length <= n ? s : s.Substring(0, n); }

    // ------------------------------------------------------------- frame driver

    void LateUpdate()
    {
        if (dead) return;
        frameN++;
        UfaShim.frames++;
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
                Reply("{\"ok\":true,\"hello\":\"system_hazard\",\"unity\":\"" + Application.unityVersion
                      + "\",\"frames_per_step\":" + FramesPerStep + "}");
            }
            switch (phase)
            {
                case Phase.Stepping:
                    PollFrame();
                    UfaShim.ClearPresses();
                    if (UfaShim.useFrames > 0) UfaShim.useFrames--;
                    tick++;
                    if (--framesLeft > 0) return;
                    phase = Phase.Idle;
                    Reply(ObsJson());
                    break;
                case Phase.Align:
                    // Physics runs at 50 Hz against 60 frames per second, a 6 frame cycle. A load
                    // that starts on the same point of that cycle gives every episode one phase.
                    if (frameN % 6 != 0) return;
                    StartLoad();
                    return;
                case Phase.Loading:
                    if (!Loaded()) return;
                    BeginEpisode();
                    phase = Phase.Idle;
                    Reply(ObsJson());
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

    void ReadCommands()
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
                if (doneFlag) { Reply(ObsJson()); continue; }    // the game stays frozen at its end
                SetInput(JInts(line, "a"), line.Contains("\"look\"") ? JFloats(line, "look") : null);
                framesLeft = FramesPerStep;
                phase = Phase.Stepping;
                return;
            }
            if (cmd == "screenshot") { Reply(Shot(JStr(line, "path"), (int)JNum(line, "w"), (int)JNum(line, "h"))); continue; }
            if (cmd == "grid") { Reply(Grid(JFloats(line, "b"))); continue; }
            if (cmd == "audit") { Reply(Audit()); continue; }
            if (cmd == "scan") { Reply(Scan()); continue; }
            if (cmd == "ping") { Reply("{\"ok\":true,\"frame\":" + frameN + ",\"scene\":\"" + SceneManager.GetActiveScene().name + "\",\"gfx\":\"" + SystemInfo.graphicsDeviceType + "\"}"); continue; }
            if (cmd == "close") { Reply("{\"ok\":true}"); dead = true; Application.Quit(); return; }
            Reply("{\"error\":\"unknown cmd\"}");
        }
    }

    void Reply(string s)
    {
        byte[] b = Encoding.UTF8.GetBytes(s + "\n");
        stream.Write(b, 0, b.Length);
    }

    // a = move, turn, pitch, fire, jump, crouch, reload, use
    // look = optional (dyaw_deg, dpitch_deg), canonical signs: positive yaw turns left, positive pitch
    // looks up. Applied as a rate: the same per frame axis value for all 8 frames of the step, which
    // the game's inputManeger multiplies by its sensitivity once per frame, so the camera target
    // moves look/8 each frame and never the whole step in one frame. While look is set the discrete
    // turn and pitch are ignored.
    void SetInput(int[] a, float[] look)
    {
        float yaw = 0f;
        switch (a[1])
        {
            case 1: yaw = -9.2f; break;
            case 2: yaw = 9.2f; break;
            case 3: yaw = -27.5f; break;
            case 4: yaw = 27.5f; break;
        }
        float pitch = a[2] == 1 ? 9.2f : a[2] == 2 ? -9.2f : 0f;
        if (look != null && look.Length >= 2)
        {
            yaw = -look[0];                                   // Unity yaw is clockwise, canonical is counter-clockwise
            pitch = look[1];
        }
        // the game multiplies the mouse axes by its own sensitivity once per frame
        UfaShim.mouseX = yaw / FramesPerStep / sensitivity;
        UfaShim.mouseY = pitch / FramesPerStep / sensitivity;
        UfaShim.axisV = a[0] == 1 ? 1f : a[0] == 2 ? -1f : 0f;
        UfaShim.axisH = a[0] == 3 ? -1f : a[0] == 4 ? 1f : 0f;
        UfaShim.fire = a[3] != 0;
        UfaShim.jumpDown = a[4] != 0;
        bool c = a[5] != 0;
        UfaShim.crouch = c;
        UfaShim.crouchDown = c && !lastCrouch;
        UfaShim.crouchUp = !c && lastCrouch;
        lastCrouch = c;
        UfaShim.reloadDown = a[6] != 0;
        // two frames, because OpenDoorButton reads it in OnTriggerStay, which runs in the physics
        // step, and one frame in six has no physics step
        UfaShim.useFrames = a[7] != 0 ? 2 : 0;
    }

    // ------------------------------------------------------------- episode

    void StartLoad()
    {
        episodeLive = false;
        sceneReady = false;
        UfaShim.ClearAll();
        lastCrouch = false;
        // Whatever the last episode left pending (the boot's fade to the title screen, the fade to
        // the end screen after a death) is cancelled, as a new load replaces it.
        levelMgr = FindObjectOfType<LevelManager>();
        if (levelMgr != null)
        {
            levelMgr.StopAllCoroutines();
            fIsLoading.SetValue(levelMgr, false);
        }
        Time.timeScale = 1f;
        UfaShim.frames = 0;
        UnityEngine.Random.InitState(seed);
        SceneManager.LoadScene(GameScene, LoadSceneMode.Single);
        loadFrames = 0;
        phase = Phase.Loading;
    }

    bool Loaded()
    {
        if (!sceneReady) return false;
        loadFrames++;
        if (loadFrames > MaxLoadFrames) return true;
        // The shipped Tutorial object holds inputManeger disabled for its first 8.2 s of game time.
        return input != null && input.enabled && loadFrames >= SettleFrames && body.isGrounded;
    }

    void OnSceneLoaded(Scene s, LoadSceneMode m)
    {
        if (s.buildIndex != GameScene) return;
        UnityEngine.Random.InitState(seed);
        player = FindObjectOfType<PlayerBehaviour>();
        body = player.GetComponent<CharacterController>();
        input = player.GetComponent<inputManeger>();
        if (input == null) input = player.GetComponentInChildren<inputManeger>(true);
        sensitivity = (float)fSens.GetValue(input);
        camBeh = player.GetComponentInChildren<CameraBehaviour>(true);
        eyeCam = player.cameraAim;
        gun = player.laser;
        var list = new List<Camera>(Camera.allCameras);
        list.Sort((a, b) => a.depth.CompareTo(b.depth));
        cams = list.ToArray();
        foreach (Camera c in cams)
        {
            c.aspect = RenderAspect;                      // batchmode has no window to take it from
            c.enabled = false;                            // rendered on demand by Shot
        }

        // No camera renders, so an Animator left on a renderer based culling mode would stop.
        foreach (Animator an in Resources.FindObjectsOfTypeAll<Animator>())
            if (an.gameObject.scene.IsValid()) an.cullingMode = AnimatorCullingMode.AlwaysAnimate;

        enemies.Clear();
        Track<EnemyBehaviour>("walker");
        Track<FasterEnemyBehaviour>("dog");
        Track<RangeEnemyBehaviour>("ranged");
        Track<BossBehaviour>("boss");
        Track<BossTurret>("turret");
        enemies.Sort((a, b) =>
        {
            Vector3 p = a.c.transform.position, q = b.c.transform.position;
            int k = p.x.CompareTo(q.x);
            if (k != 0) return k;
            k = p.z.CompareTo(q.z);
            return k != 0 ? k : string.CompareOrdinal(a.kind, b.kind);
        });
        for (int i = 0; i < enemies.Count; i++) enemies[i].id = "e" + (i + 1);

        if (levelMgr != null)
        {
            mScene.Invoke(levelMgr, null);
            mFadeIn.Invoke(levelMgr, null);
        }
        sceneReady = true;
    }

    void Track<T>(string kind) where T : Component
    {
        foreach (T c in Resources.FindObjectsOfTypeAll<T>())
        {
            if (!c.gameObject.scene.IsValid()) continue;
            var t = new Tr { c = c, kind = kind };
            foreach (Collider k in c.GetComponentsInChildren<Collider>(true))
                if (!k.isTrigger) { t.body = k; break; }
            t.last = Hp(c);
            enemies.Add(t);
        }
    }

    static float Hp(Component c)
    {
        if (c == null) return 0f;
        var a = c as EnemyBehaviour; if (a != null) return a.energy;
        var b = c as FasterEnemyBehaviour; if (b != null) return b.energy;
        var d = c as RangeEnemyBehaviour; if (d != null) return d.energy;
        var e = c as BossBehaviour; if (e != null) return e.energy;
        var f = c as BossTurret; if (f != null) return f.energy;
        return 0f;
    }

    void BeginEpisode()
    {
        tick = 0; shots = 0; kills = 0; hits = 0;
        doneFlag = false; doneReason = null;
        episodeLive = true;
        evs.Clear();
        t0 = Time.time;
        lastEnergy = player.energy;
        lastAmmo = gun.ammo;
        lastPacks = player.energyPackCount;
        lastMags = gun.magazine;
        foreach (Tr t in enemies) t.last = Hp(t.c);
        if (Environment.GetEnvironmentVariable("UFA_ARMED_START") == "1")
        {
            // Off by default, see ADAPTER.md: the same calls as a magazine pickup, a reload and an
            // energy pack pickup.
            gun.MagazineReload(1);
            gun.Reload();
            player.PackEnergy(1);
            lastAmmo = gun.ammo;
            lastMags = gun.magazine;
            lastPacks = player.energyPackCount;
        }
        Ev("round_start", null, null, null, "seed " + seed);
    }

    // Events derive from the game's own state, read after every frame. Only LaserGun.Shot lowers an
    // enemy's energy and only a shot spends ammo, so each is the agent's. With run and lantern not
    // mapped, a drop in the player's energy can only come from a hit by an enemy.
    void PollFrame()
    {
        if (player == null) return;
        if (gun.ammo < lastAmmo - 1e-4f) { shots++; Ev("weapon_fired", "self", null, null, "laser_gun"); }
        lastAmmo = gun.ammo;

        foreach (Tr t in enemies)
        {
            float hp = Hp(t.c);
            if (hp < t.last - 1e-4f)
            {
                float d = t.last - hp;
                hits++;
                Ev("hit", "self", t.id, d, t.kind);
                Ev("damage_dealt", "self", t.id, d, t.kind);
                if (hp <= 0f) { kills++; Ev("kill", "self", t.id, null, t.kind); }
            }
            t.last = hp;
        }

        float en = player.energy;
        if (en < lastEnergy - 1e-4f) Ev("damage_taken", "enemy", "self", lastEnergy - en, null);
        lastEnergy = en;

        if (player.energyPackCount > lastPacks) Ev("pickup", "self", null, player.energyPackCount - lastPacks, "energy_pack");
        lastPacks = player.energyPackCount;
        if (gun.magazine > lastMags) Ev("pickup", "self", null, gun.magazine - lastMags, "magazine");
        lastMags = gun.magazine;

        if (doneFlag) return;
        if (player.death)
        {
            doneFlag = true; doneReason = "death";
            Ev("death", null, "self", null, null);
            Ev("round_end", null, null, null, "death");
        }
        else if (levelMgr != null && (bool)fIsLoading.GetValue(levelMgr))
        {
            doneFlag = true; doneReason = "level_complete";
            Ev("objective", "self", null, null, "reached the exit of the level");
            Ev("round_end", null, null, null, "level_complete");
        }
    }

    void Ev(string type, string src, string tgt, float? amount, string detail)
    {
        var sb = new StringBuilder("{\"type\":\"").Append(type).Append("\",\"tick\":").Append(tick / FramesPerStep);
        sb.Append(",\"source\":").Append(src == null ? "null" : Q(src));
        sb.Append(",\"target\":").Append(tgt == null ? "null" : Q(tgt));
        sb.Append(",\"amount\":").Append(amount.HasValue ? F(amount.Value) : "null");
        sb.Append(",\"detail\":").Append(detail == null ? "null" : Q(detail)).Append('}');
        evs.Add(sb.ToString());
    }

    // ------------------------------------------------------------- observation

    string ObsJson()
    {
        var sb = new StringBuilder(4096);
        sb.Append("{\"tick\":").Append(tick / FramesPerStep);
        sb.Append(",\"frames\":").Append(tick);
        sb.Append(",\"t\":").Append(F(Time.time - t0));
        Transform eye = eyeCam.transform;
        Vector3 pos = player.transform.position;
        Bounds bb = body.bounds;
        float feet = bb.min.y;
        sb.Append(",\"pos\":").Append(V(pos)).Append(",\"vel\":").Append(V(body.velocity));
        sb.Append(",\"fwd\":").Append(V(eye.forward)).Append(",\"body_fwd\":").Append(V(player.transform.forward));
        sb.Append(",\"eye\":").Append(V(eye.position));
        sb.Append(",\"feet\":").Append(F(feet));
        sb.Append(",\"hp\":").Append(F(player.energy)).Append(",\"hp_max\":").Append(F(player.maxEnergy));
        sb.Append(",\"ammo\":").Append(F(gun.ammo)).Append(",\"mags\":").Append(gun.magazine);
        sb.Append(",\"alive\":").Append(player.death ? "false" : "true");
        sb.Append(",\"crouched\":").Append(player.stealthy ? "true" : "false");
        sb.Append(",\"grounded\":").Append(body.isGrounded ? "true" : "false");
        sb.Append(",\"fov\":").Append(F(eyeCam.fieldOfView)).Append(",\"aspect\":").Append(F(eyeCam.aspect));

        sb.Append(",\"actors\":[");
        bool first = true;
        foreach (Tr t in enemies)
        {
            if (t.c == null || !t.c.gameObject.activeInHierarchy) continue;
            float hp = Hp(t.c);
            if (hp <= 0f) continue;
            Vector3 p = t.c.transform.position;
            Vector3 centre = t.body != null && t.body.enabled ? t.body.bounds.center : p + Vector3.up;
            if (!first) sb.Append(',');
            first = false;
            sb.Append("{\"id\":\"").Append(t.id).Append("\",\"kind\":\"").Append(t.kind);
            sb.Append("\",\"pos\":").Append(V(p)).Append(",\"centre\":").Append(V(centre));
            sb.Append(",\"aim_height\":").Append(F(centre.y - p.y));
            sb.Append(",\"hp\":").Append(F(hp));
            sb.Append(",\"los\":").Append(Los(eye.position, centre, t) ? "true" : "false").Append('}');
        }
        sb.Append(']');

        sb.Append(",\"events\":[").Append(string.Join(",", evs.ToArray())).Append(']');
        evs.Clear();
        sb.Append(",\"done\":").Append(doneFlag ? "true" : "false");
        sb.Append(",\"reason\":").Append(doneReason == null ? "null" : Q(doneReason));
        sb.Append(",\"extra\":{\"energy_packs\":").Append(player.energyPackCount);
        sb.Append(",\"shots\":").Append(shots).Append(",\"hits\":").Append(hits).Append(",\"kills_agent\":").Append(kills);
        sb.Append(",\"stamina_lantern\":").Append(player.lantern != null && player.lantern.switchOn ? "true" : "false");
        sb.Append(",\"scene\":").Append(Q(SceneManager.GetActiveScene().name));
        sb.Append("}}");
        return sb.ToString();
    }

    // Debug only: counts of scene objects whose clock is not scaled game time. Not used in steps.
    string Audit()
    {
        int anim = 0, animUnscaled = 0, ps = 0, psUnscaled = 0;
        foreach (Animator an in Resources.FindObjectsOfTypeAll<Animator>())
        {
            if (!an.gameObject.scene.IsValid()) continue;
            anim++;
            if (an.updateMode == AnimatorUpdateMode.UnscaledTime) animUnscaled++;
        }
        foreach (ParticleSystem p in Resources.FindObjectsOfTypeAll<ParticleSystem>())
        {
            if (!p.gameObject.scene.IsValid()) continue;
            ps++;
            if (p.main.useUnscaledTime) psUnscaled++;
        }
        var types = new List<string>();
        foreach (MonoBehaviour m in Resources.FindObjectsOfTypeAll<MonoBehaviour>())
        {
            if (m == null || !m.gameObject.scene.IsValid()) continue;
            string n = m.GetType().Name;
            if ((n.StartsWith("Cinemachine") || n.StartsWith("PostProcessing") || n == "AutoMoveAndRotate") && !types.Contains(n)) types.Add(n);
        }
        var sb = new StringBuilder("{\"animators\":" + anim + ",\"animators_unscaled\":" + animUnscaled);
        sb.Append(",\"particle_systems\":" + ps + ",\"particle_unscaled\":" + psUnscaled);
        sb.Append(",\"timeScale\":" + F(Time.timeScale) + ",\"captureFramerate\":" + Time.captureFramerate);
        sb.Append(",\"deltaTime\":" + F(Time.deltaTime) + ",\"unscaledDeltaTime\":" + F(Time.unscaledDeltaTime));
        sb.Append(",\"time\":" + F(Time.time) + ",\"unscaledTime\":" + F(Time.unscaledTime));
        sb.Append(",\"realtimeSinceStartup\":" + F(Time.realtimeSinceStartup) + ",\"types\":[");
        for (int i = 0; i < types.Count; i++) { if (i > 0) sb.Append(','); sb.Append(Q(types[i])); }
        sb.Append("],\"bodies\":[");
        bool f1 = true;
        foreach (Tr t in enemies)
        {
            if (t.c == null || t.body == null) continue;
            Bounds b = t.body.bounds; float py = t.c.transform.position.y;
            if (!f1) sb.Append(','); f1 = false;
            sb.Append("{\"id\":" + Q(t.id) + ",\"kind\":" + Q(t.kind) + ",\"type\":" + Q(t.body.GetType().Name));
            sb.Append(",\"min_dy\":" + F(b.min.y - py) + ",\"max_dy\":" + F(b.max.y - py) + ",\"centre_dy\":" + F(b.center.y - py) + "}");
        }
        sb.Append("],\"colliders\":[");
        bool f2 = true;
        foreach (Tr t in enemies)
        {
            if (t.c == null) continue;
            float py = t.c.transform.position.y;
            foreach (Collider k in t.c.GetComponentsInChildren<Collider>(true))
            {
                Bounds b = k.bounds;
                if (!f2) sb.Append(','); f2 = false;
                sb.Append("{\"id\":" + Q(t.id) + ",\"kind\":" + Q(t.kind) + ",\"obj\":" + Q(k.gameObject.name));
                sb.Append(",\"tag\":" + Q(k.gameObject.tag) + ",\"type\":" + Q(k.GetType().Name));
                sb.Append(",\"trigger\":" + (k.isTrigger ? "true" : "false") + ",\"enabled\":" + (k.enabled ? "true" : "false"));
                sb.Append(",\"active\":" + (k.gameObject.activeInHierarchy ? "true" : "false") + ",\"layer\":" + k.gameObject.layer);
                sb.Append(",\"min_dy\":" + F(b.min.y - py) + ",\"max_dy\":" + F(b.max.y - py) + ",\"centre_dy\":" + F(b.center.y - py) + "}");
            }
        }
        sb.Append("],\"guns\":" + CountGuns() + "}");
        return sb.ToString();
    }

    static int CountGuns()
    {
        int n = 0;
        foreach (Gun g in Resources.FindObjectsOfTypeAll<Gun>())
            if (g.gameObject.scene.IsValid() && g.gameObject.activeInHierarchy && g.enabled) n++;
        return n;
    }

    // Every object the level is built from, for the survey and for scripted runs. Not used in steps.
    string Scan()
    {
        var sb = new StringBuilder("{\"items\":[");
        ScanOf<EnergyPack>(sb); ScanOf<GunMagazine>(sb); ScanOf<OpenDoor>(sb); ScanOf<OpenDoorButton>(sb);
        ScanOf<BlockedDoor>(sb); ScanOf<FinalDoor>(sb); ScanOf<FinishLevel>(sb); ScanOf<Tutorial>(sb);
        ScanOf<Break>(sb); ScanOf<extintor>(sb);
        if (sb[sb.Length - 1] == ',') sb.Length--;
        sb.Append("],\"gun\":{\"damage\":").Append(gun.damage).Append(",\"range\":").Append(F(gun.range));
        sb.Append(",\"fireRate\":").Append(F(gun.fireRate)).Append(",\"maxAmmo\":").Append(F(gun.maxAmmo)).Append("}");
        sb.Append(",\"player\":{\"walk\":").Append(F(player.walk)).Append(",\"run\":").Append(F(player.run));
        sb.Append(",\"speed\":").Append(F(player.speed)).Append(",\"height\":").Append(F(body.height)).Append(",\"radius\":").Append(F(body.radius));
        sb.Append(",\"center_y\":").Append(F(body.center.y)).Append(",\"smooth\":").Append(F(camBeh.smooth)).Append(",\"max_angle\":").Append(F(camBeh.maxAngle)).Append("}}");
        return sb.ToString();
    }

    // Top down free space at one floor height, one character per cell, for scripted runs.
    // b = x0, x1, z0, z1, y of the floor, cell size
    string Grid(float[] b)
    {
        var sb = new StringBuilder("{\"rows\":[");
        int mask = Physics.DefaultRaycastLayers & ~(1 << player.gameObject.layer);
        for (float z = b[2]; z < b[3]; z += b[5])
        {
            sb.Append(z > b[2] ? ",\"" : "\"");
            for (float x = b[0]; x < b[1]; x += b[5])
            {
                var lo = new Vector3(x, b[4] + 0.75f, z);
                var hi = new Vector3(x, b[4] + 1.5f, z);
                bool blocked = Physics.CheckCapsule(lo, hi, 0.4f, mask, QueryTriggerInteraction.Ignore);
                bool floor = Physics.Raycast(new Vector3(x, b[4] + 0.7f, z), Vector3.down, 1.4f, mask, QueryTriggerInteraction.Ignore);
                sb.Append(blocked ? '#' : floor ? '.' : ' ');
            }
            sb.Append('"');
        }
        return sb.Append("]}").ToString();
    }

    static void ScanOf<T>(StringBuilder sb) where T : Component
    {
        foreach (T c in Resources.FindObjectsOfTypeAll<T>())
        {
            if (!c.gameObject.scene.IsValid()) continue;
            var col = c.GetComponent<Collider>();
            sb.Append("{\"type\":\"").Append(typeof(T).Name).Append("\",\"name\":").Append(Q(c.gameObject.name));
            sb.Append(",\"pos\":").Append(V(col != null ? col.bounds.center : c.transform.position));
            sb.Append(",\"size\":").Append(col != null ? V(col.bounds.size) : "null");
            sb.Append(",\"active\":").Append(c.gameObject.activeInHierarchy ? "true" : "false").Append("},");
        }
    }

    // The same query as LaserGun.Shot, except that invisible trigger volumes do not block sight.
    static bool Los(Vector3 eye, Vector3 target, Tr t)
    {
        Vector3 d = target - eye;
        float dist = d.magnitude;
        RaycastHit hit;
        if (dist < 1e-3f) return true;
        if (!Physics.Raycast(eye, d / dist, out hit, dist, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore)) return true;
        Transform h = hit.transform, c = t.c.transform;
        return h == c || h.IsChildOf(c) || c.IsChildOf(h);
    }

    // ------------------------------------------------------------- screenshot

    string Shot(string path, int w, int h)
    {
        if (SystemInfo.graphicsDeviceType == UnityEngine.Rendering.GraphicsDeviceType.Null)
            return "{\"ok\":false,\"error\":\"no graphics device\"}";
        var rt = new RenderTexture(w, h, 24, RenderTextureFormat.ARGB32);
        foreach (Camera c in cams)
        {
            if (c == null) continue;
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
        Destroy(tex);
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
