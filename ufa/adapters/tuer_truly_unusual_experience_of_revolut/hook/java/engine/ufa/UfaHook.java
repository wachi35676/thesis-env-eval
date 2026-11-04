package engine.ufa;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.lang.reflect.Field;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.EnumSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Random;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import com.ardor3d.framework.NativeCanvas;
import com.ardor3d.input.ButtonState;
import com.ardor3d.input.Key;
import com.ardor3d.input.KeyEvent;
import com.ardor3d.input.KeyState;
import com.ardor3d.input.KeyboardWrapper;
import com.ardor3d.input.MouseButton;
import com.ardor3d.input.MouseState;
import com.ardor3d.input.MouseWrapper;
import com.ardor3d.math.type.ReadOnlyVector3;
import com.ardor3d.renderer.Camera;
import com.ardor3d.scenegraph.Mesh;
import com.ardor3d.scenegraph.extension.CameraNode;

import engine.data.EnemyData;
import engine.data.Level;
import engine.data.PlayerData;
import engine.statemachine.GameOverState;
import engine.statemachine.GameState;
import engine.statemachine.GameStatistics;
import engine.statemachine.MainMenuState;
import engine.statemachine.MissionStatus;
import engine.statemachine.ScenegraphState;
import engine.statemachine.TransitionTriggerAction;
import engine.taskmanagement.TaskManager;
import engine.weaponry.Weapon;
import se.hiflyer.fettle.StateMachine;

/**
 * UFA T1 hook for TUER. Compiled into an overlay jar placed ahead of tuer.jar on the
 * classpath of a WORKING COPY. It is inert unless the environment variable UFA_PORT is set.
 *
 * Armed, the game's main loop becomes lockstep on a virtual clock: the System.nanoTime read
 * in ApplicativeTimer and the Ardor3D main timer are replaced, each frame is exactly 1/60 s,
 * and a control step is 8 frames. Input goes through the game's own path: synthetic key and
 * mouse events are queued where the NEWT wrappers queue them, so the shipped LogicalLayer
 * triggers, first person control and player state machine do all the work.
 */
public final class UfaHook {

    public static final boolean ON = System.getenv("UFA_PORT") != null;

    private static final long TICK_NS = 16666667L;
    private static final long LOAD_NS = 50000000L;
    private static final int TICKS_PER_STEP = 8;
    /** mouse units per tick: 4 gives 9.167 deg per step, 12 gives 27.5 deg per step at 0.005 rad per unit */
    private static final int MOUSE_SLOW = 4, MOUSE_FAST = 12;
    private static final double PITCH_LIMIT_DEG = 85.0;

    private enum Mode { BOOT, IDLE, GOTO_OVER, LOADING, PREROLL, STEP, DRAW }

    private static long vnow = 1000000000L;
    private static long frameNs = LOAD_NS;
    private static Mode mode = Mode.BOOT;
    private static int settle = 0, stepLeft = 0;

    private static StateMachine<ScenegraphState, String> sm;
    private static MainMenuState mainMenu;
    private static GameState game;
    private static GameOverState gameOver;
    private static TaskManager tasks;
    private static NativeCanvas canvas;

    private static ServerSocket server;
    private static BufferedReader in;
    private static BufferedWriter out;
    private static final java.util.concurrent.LinkedBlockingQueue<Socket> pending = new java.util.concurrent.LinkedBlockingQueue<>();
    private static boolean sessionLive = false;

    private static final String LEVEL = envOr("UFA_LEVEL", "1");
    private static final int DRAW_EVERY = Integer.parseInt(envOr("UFA_DRAW_EVERY", "1"));
    private static boolean prerollOn = !"0".equals(envOr("UFA_PREROLL", "1"));
    private static long seed = 0;

    private static long tick = 0;
    private static int frameCounter = 0;
    private static final StringBuilder events = new StringBuilder();
    private static boolean firstEvent = true;
    private static int enemyShots = 0, shots = 0, hits = 0;
    private static boolean objectiveDone = false, overReported = false;
    private static GameStatistics lastStats = null;

    private static final int[] action = new int[9];
    private static final EnumSet<Key> held = EnumSet.noneOf(Key.class);
    private static int stepTick = 0;
    private static final int PRESS_LATCH_TICKS = 48;
    private static int reloadLatch = 0, weaponLatch = 0;
    /** contract 1.1 look: mouse units per tick for this step, and the sub-unit carry */
    private static boolean lookOn = false;
    private static double lookDxPerTick = 0.0, lookDyPerTick = 0.0, lookCarryX = 0.0, lookCarryY = 0.0;
    private static final double MOUSE_RAD_PER_UNIT = 0.005;
    /** the game's own ApplicativeTimer reading at the reset observation */
    private static double gameT0 = 0.0;

    /** preroll phases: {frames, keys...} */
    private static final List<Object[]> preroll = new ArrayList<>();
    private static int prerollPhase = 0, prerollFrame = 0;

    private UfaHook() { }

    private static String envOr(final String k, final String d) {
        final String v = System.getenv(k);
        return v == null || v.isEmpty() ? d : v;
    }

    // ------------------------------------------------------------- clock
    public static long nanoTime() {
        return ON ? vnow : System.nanoTime();
    }

    static double frameSeconds() {
        return frameNs * 1e-9;
    }

    // ------------------------------------------------------------- binding
    public static void bind(final StateMachine<ScenegraphState, String> stateMachine, final MainMenuState m,
            final GameState g, final GameOverState o, final TaskManager t) {
        sm = stateMachine;
        mainMenu = m;
        game = g;
        gameOver = o;
        tasks = t;
    }

    private static Object field(final Object owner, final Class<?> cls, final String name) {
        try {
            final Field f = cls.getDeclaredField(name);
            f.setAccessible(true);
            return f.get(owner);
        } catch (ReflectiveOperationException e) {
            throw new RuntimeException(e);
        }
    }

    @SuppressWarnings("unchecked")
    private static TransitionTriggerAction<ScenegraphState, String> trigger(final Object owner, final Class<?> c, final String n) {
        return (TransitionTriggerAction<ScenegraphState, String>) field(owner, c, n);
    }

    private static engine.statemachine.ScenegraphTransitionTriggerActionArguments args(final TransitionTriggerAction<?, ?> a) {
        return (engine.statemachine.ScenegraphTransitionTriggerActionArguments) field(a, TransitionTriggerAction.class, "arguments");
    }

    private static ScenegraphState cur() {
        return sm.getCurrentState();
    }

    private static PlayerData player() { return (PlayerData) field(game, GameState.class, "playerData"); }
    private static engine.statemachine.PlayerState playerState() {
        return ((GameState.LogicalPlayer) field(game, GameState.class, "playerWithStateMachine")).getPreviousState();
    }
    private static Level level() { return (Level) field(game, GameState.class, "level"); }
    private static GameStatistics stats() { return (GameStatistics) field(game, GameState.class, "gameStats"); }
    @SuppressWarnings("unchecked")
    private static Map<Mesh, EnemyData> enemies() { return (Map<Mesh, EnemyData>) field(game, GameState.class, "enemiesDataMap"); }

    // ------------------------------------------------------------- game callbacks (armed only)
    public static void playerShot() {
        shots++;
        ev("shot", "\"self\"", "null", "null", "null");
    }

    public static void enemyShot() {
        enemyShots++;
    }

    public static void enemyHit(final EnemyData victim, final String originator) {
        final boolean byPlayer = "player".equals(originator);
        if (byPlayer)
            hits++;
        ev("enemy_hit", q(byPlayer ? "self" : enemyNameToId(originator)), q(enemyId(victim)), "25", victim.isAlive() ? "false" : "true");
    }

    public static void playerHit(final String originator) {
        ev("player_hit", q(enemyNameToId(originator)), "\"self\"", "10", player().isAlive() ? "false" : "true");
    }

    public static void pickup(final String label, final int count) {
        ev("pickup", "\"self\"", q(label), String.valueOf(count), "null");
    }

    private static String enemyNameToId(final String meshName) {
        for (Map.Entry<Mesh, EnemyData> e : enemies().entrySet())
            if (meshName != null && meshName.equals(e.getKey().getName()))
                return enemyId(e.getValue());
        return meshName;
    }

    private static String enemyId(final EnemyData data) {
        final List<Map.Entry<Mesh, EnemyData>> sorted = sortedEnemies();
        for (int i = 0; i < sorted.size(); i++)
            if (sorted.get(i).getValue() == data)
                return "soldier_" + i;
        return "soldier_?";
    }

    private static List<Map.Entry<Mesh, EnemyData>> sortedEnemies() {
        final List<Map.Entry<Mesh, EnemyData>> list = new ArrayList<>(enemies().entrySet());
        list.sort((a, b) -> {
            final ReadOnlyVector3 p = a.getKey().getTranslation(), r = b.getKey().getTranslation();
            final int c = Double.compare(p.getX(), r.getX());
            return c != 0 ? c : Double.compare(p.getZ(), r.getZ());
        });
        return list;
    }

    private static void ev(final String t, final String src, final String tgt, final String amt, final String fatal) {
        if (!firstEvent)
            events.append(',');
        firstEvent = false;
        events.append("{\"t\":\"").append(t).append("\",\"tick\":").append(tick).append(",\"src\":").append(src)
                .append(",\"tgt\":").append(tgt).append(",\"amt\":").append(amt).append(",\"fatal\":").append(fatal)
                .append('}');
    }

    private static String q(final String s) {
        return s == null ? "null" : "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\"";
    }

    // ------------------------------------------------------------- main loop
    public static void beforeFrame(final NativeCanvas c) {
        canvas = c;
        try {
            while (true) {
                switch (mode) {
                case BOOT:
                    openServer();
                    if (cur() == mainMenu && tasks.getTaskCount() == 0 && ++settle > 5) {
                        settle = 0;
                        mode = Mode.IDLE;
                        continue;
                    }
                    advance(LOAD_NS);
                    return;
                case IDLE:
                    handleCommand();
                    continue;
                case GOTO_OVER:
                    if (cur() == gameOver) {
                        toLoadingFromOver();
                        mode = Mode.LOADING;
                    }
                    advance(LOAD_NS);
                    return;
                case LOADING:
                    if (cur() != game) {     // the old episode's last frames must not leak in
                        events.setLength(0);
                        firstEvent = true;
                    }
                    if (cur() == game && tasks.getTaskCount() == 0 && stats() != null && ++settle > 3) {
                        settle = 0;
                        startEpisode();
                        continue;
                    }
                    advance(LOAD_NS);
                    return;
                case PREROLL:
                    prerollFrameInput();
                    advance(TICK_NS);
                    return;
                case STEP:
                    stepInput();
                    advance(TICK_NS);
                    return;
                case DRAW:
                    advance(0L);
                    return;
                default:
                    return;
                }
            }
        } catch (IOException e) {
            System.err.println("[ufa] channel closed: " + e);
            Runtime.getRuntime().halt(0);
        }
    }

    public static boolean drawThisFrame() {
        if (mode == Mode.STEP || mode == Mode.PREROLL)
            return DRAW_EVERY <= 1 || (++frameCounter % DRAW_EVERY) == 0;
        return true;
    }

    public static void afterFrame() {
        try {
            switch (mode) {
            case PREROLL:
                prerollAfterFrame();
                break;
            case STEP:
                tick++;
                watchEnd();
                if (--stepLeft <= 0) {
                    reply(state());
                    mode = Mode.IDLE;
                }
                break;
            case DRAW:
                reply("{\"ok\":true}");
                mode = Mode.IDLE;
                break;
            default:
                break;
            }
        } catch (IOException e) {
            System.err.println("[ufa] channel closed: " + e);
            Runtime.getRuntime().halt(0);
        }
    }

    private static void advance(final long ns) {
        frameNs = ns;
        vnow += ns;
    }

    // ------------------------------------------------------------- commands
    private static void openServer() throws IOException {
        if (server == null) {
            server = new ServerSocket(Integer.parseInt(System.getenv("UFA_PORT")), 16, InetAddress.getByName("127.0.0.1"));
            System.out.println("[ufa] listening");
            final Thread t = new Thread(() -> {
                try {
                    while (true)
                        pending.add(server.accept());
                } catch (IOException e) {
                    System.err.println("[ufa] accept ended: " + e);
                }
            }, "ufa-accept");
            t.setDaemon(true);
            t.start();
        }
    }

    private static final Pattern P_CMD = Pattern.compile("\"cmd\"\\s*:\\s*\"(\\w+)\"");
    private static final Pattern P_SEED = Pattern.compile("\"seed\"\\s*:\\s*(\\d+)");
    private static final Pattern P_ACT = Pattern.compile("\"a\"\\s*:\\s*\\[([0-9, ]+)\\]");
    private static final Pattern P_LOOK = Pattern.compile(
            "\"look\"\\s*:\\s*\\[\\s*([-+0-9.eE]+)\\s*,\\s*([-+0-9.eE]+)\\s*\\]");
    private static final Pattern P_PRE = Pattern.compile("\"preroll\"\\s*:\\s*(\\d)");

    private static void handleCommand() throws IOException {
        String line = null;
        while (line == null) {
            if (in == null) {   // the WSL relay may open and drop connections before the real one
                final Socket s;
                try {
                    s = pending.take();
                } catch (InterruptedException e) {
                    throw new IOException(e);
                }
                s.setTcpNoDelay(true);
                in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8));
                out = new BufferedWriter(new OutputStreamWriter(s.getOutputStream(), StandardCharsets.UTF_8));
            }
            try {
                line = in.readLine();
            } catch (IOException e) {
                line = null;
            }
            if (line == null) {
                if (sessionLive)
                    throw new IOException("eof");
                in = null;
                out = null;
            }
        }
        sessionLive = true;
        final Matcher m = P_CMD.matcher(line);
        final String cmd = m.find() ? m.group(1) : "";
        switch (cmd) {
        case "ping":
            reply("{\"pong\":true}");
            break;
        case "reset": {
            final Matcher ms = P_SEED.matcher(line);
            seed = ms.find() ? Long.parseLong(ms.group(1)) : 0;
            final Matcher mp = P_PRE.matcher(line);
            if (mp.find())
                prerollOn = !"0".equals(mp.group(1));
            startReset();
            break;
        }
        case "step": {
            final Matcher ma = P_ACT.matcher(line);
            if (!ma.find())
                throw new IOException("bad step " + line);
            final String[] parts = ma.group(1).split(",");
            for (int i = 0; i < action.length; i++)
                action[i] = Integer.parseInt(parts[i].trim());
            final Matcher ml = P_LOOK.matcher(line);
            lookOn = ml.find();
            if (lookOn) {
                // canonical: +dyaw turns left, +dpitch looks up. The shipped control turns left on a
                // negative mouse dx and looks up on a positive dy, 0.005 rad per unit. The step's
                // look is spread evenly over its ticks as a rate (Stage 3H ruling R10).
                lookDxPerTick = -Math.toRadians(Double.parseDouble(ml.group(1))) / MOUSE_RAD_PER_UNIT / TICKS_PER_STEP;
                lookDyPerTick = Math.toRadians(Double.parseDouble(ml.group(2))) / MOUSE_RAD_PER_UNIT / TICKS_PER_STEP;
            }
            stepLeft = TICKS_PER_STEP;
            stepTick = 0;
            mode = Mode.STEP;
            break;
        }
        case "draw":
            mode = Mode.DRAW;
            break;
        case "close":
            reply("{\"bye\":true}");
            Runtime.getRuntime().halt(0);
            break;
        default:
            reply("{\"error\":\"unknown command\"}");
        }
    }

    private static void reply(final String s) throws IOException {
        out.write(s);
        out.write('\n');
        out.flush();
    }

    private static void startReset() {
        setKeys(EnumSet.noneOf(Key.class));
        if (cur() == mainMenu) {
            final TransitionTriggerAction<ScenegraphState, String> a = trigger(mainMenu, MainMenuState.class, "toLoadingDisplayAction");
            args(a).setNextLevelIdentifier(LEVEL);
            a.perform(null, null, -1);
            mode = Mode.LOADING;
        } else if (cur() == gameOver) {
            toLoadingFromOver();
            mode = Mode.LOADING;
        } else {
            final GameStatistics st = stats();
            if (st != null && st.getMissionStatus() == null)
                st.setMissionStatus(MissionStatus.ABORTED);
            final TransitionTriggerAction<ScenegraphState, String> a = trigger(game, GameState.class, "toGameOverTriggerAction");
            args(a).setPreviousLevelIdentifier(LEVEL);
            args(a).setNextLevelIdentifier(null);
            a.perform(null, null, -1);
            mode = Mode.GOTO_OVER;
        }
    }

    private static void toLoadingFromOver() {
        final TransitionTriggerAction<ScenegraphState, String> a = trigger(gameOver, GameOverState.class,
                "toUnloadingDisplayTriggerActionForLoadingDisplay");
        args(a).setNextLevelIdentifier(LEVEL);
        a.perform(null, null, -1);
    }

    private static void startEpisode() throws IOException {
        ((Random) field(game, GameState.class, "random")).setSeed(seed);
        freshWeaponStateMachine();
        tick = 0;
        lookCarryX = 0.0;
        lookCarryY = 0.0;
        reloadLatch = 0;
        weaponLatch = 0;
        enemyShots = 0;
        hits = 0;
        objectiveDone = false;
        overReported = false;
        lastStats = stats();
        preroll.clear();
        if (prerollOn) {
            // shipped inputs only: sidestep over the ammunition box, come back, walk over the
            // two weapons lying ahead, select one, reload it.
            preroll.add(new Object[] { 30, Key.A });
            preroll.add(new Object[] { 24, Key.D });
            preroll.add(new Object[] { 54, Key.W });
            preroll.add(new Object[] { 16, Key.D });   // the second weapon lies one unit to the right
            preroll.add(new Object[] { 16, Key.A });
            preroll.add(new Object[] { 2, Key.M });
            preroll.add(new Object[] { 40 });
            preroll.add(new Object[] { 2, Key.R });
            preroll.add(new Object[] { 60 });
            prerollPhase = 0;
            prerollFrame = 0;
            mode = Mode.PREROLL;
        } else {
            finishReset();
        }
    }

    /**
     * The shipped GameState keeps one LogicalPlayer for its whole life. A death or reset inside a
     * put back leaves it in PUT_BACK with no weapon, a state it never leaves, so the next episode
     * could not select anything. Each episode gets a new one, as the first episode did.
     */
    private static void freshWeaponStateMachine() {
        try {
            final Object lp = field(game, GameState.class, "playerWithStateMachine");
            final Field sm = GameState.LogicalPlayer.class.getDeclaredField("stateMachine");
            sm.setAccessible(true);
            sm.set(lp, new engine.statemachine.PlayerStateMachine(player()));
            for (String n : new String[] { "elapsedTimeSinceLatestTransitionInSeconds", "initialLatestPutBackProgress", "initialEndAttackProgress" }) {
                final Field f = GameState.LogicalPlayer.class.getDeclaredField(n);
                f.setAccessible(true);
                f.setDouble(lp, 0.0);
            }
        } catch (ReflectiveOperationException e) {
            throw new RuntimeException(e);
        }
    }

    private static void finishReset() throws IOException {
        setKeys(EnumSet.noneOf(Key.class));
        tick = 0;
        shots = 0;
        gameT0 = gameClock();
        final String pre = events.toString();
        events.setLength(0);
        firstEvent = true;
        ev("round_start", "null", "null", "null", "null");
        if (!pre.isEmpty())
            events.append(',').append(pre);   // preroll pickups stay visible on the reset obs
        mode = Mode.IDLE;
        reply(state());
    }

    private static void prerollFrameInput() {
        final Object[] ph = preroll.get(prerollPhase);
        final EnumSet<Key> want = EnumSet.noneOf(Key.class);
        for (int i = 1; i < ph.length; i++)
            want.add((Key) ph[i]);
        setKeys(want);
    }

    private static void prerollAfterFrame() throws IOException {
        final Object[] ph = preroll.get(prerollPhase);
        if (++prerollFrame >= (Integer) ph[0]) {
            prerollFrame = 0;
            prerollPhase++;
            if (prerollPhase >= preroll.size())
                finishReset();
        }
    }

    // ------------------------------------------------------------- input through the shipped queue
    private static void setKeys(final EnumSet<Key> want) {
        for (Key k : Key.values()) {
            final boolean w = want.contains(k), h = held.contains(k);
            if (w && !h) {
                KeyboardWrapper._upcomingEvents.add(new KeyEvent(k, KeyState.DOWN, (char) 0));
                held.add(k);
            } else if (!w && h) {
                KeyboardWrapper._upcomingEvents.add(new KeyEvent(k, KeyState.UP, (char) 0));
                held.remove(k);
            }
        }
    }

    private static void mouse(final int dx, final int dy) {
        if (dx != 0 || dy != 0) {
            MouseWrapper._upcomingEvents.add(new MouseState(320, 180, dx, dy, 0,
                    new EnumMap<MouseButton, ButtonState>(MouseButton.class), new EnumMap<MouseButton, Integer>(MouseButton.class)));
        }
    }

    private static void stepInput() {
        final EnumSet<Key> want = EnumSet.noneOf(Key.class);
        switch (action[0]) {
        case 1: want.add(Key.W); break;
        case 2: want.add(Key.S); break;
        case 3: want.add(Key.A); break;
        case 4: want.add(Key.D); break;
        default: break;
        }
        if (action[3] != 0)
            want.add(Key.SPACE);
        // The shipped triggers fire on key release and the weapon state machine takes them only
        // from IDLE, as it does for a human. A press stays latched and is tapped through the same
        // key once the player is idle, or dropped after PRESS_LATCH_TICKS.
        final boolean idle = playerState() == engine.statemachine.PlayerState.IDLE;
        if (stepTick == 0) {
            if (action[6] != 0)
                reloadLatch = PRESS_LATCH_TICKS;
            if (action[8] != 0)
                weaponLatch = PRESS_LATCH_TICKS;
        }
        if (reloadLatch > 0) {
            reloadLatch--;
            if (idle && !held.contains(Key.R))
                want.add(Key.R);
            else if (held.contains(Key.R))
                reloadLatch = 0;    // this frame's release is the press
        }
        if (weaponLatch > 0) {
            weaponLatch--;
            if (idle && !held.contains(Key.M))
                want.add(Key.M);
            else if (held.contains(Key.M))
                weaponLatch = 0;
        }
        setKeys(want);
        int dx = 0;
        switch (action[1]) {
        case 1: dx = -MOUSE_SLOW; break;
        case 2: dx = MOUSE_SLOW; break;
        case 3: dx = -MOUSE_FAST; break;
        case 4: dx = MOUSE_FAST; break;
        default: break;
        }
        int dy = action[2] == 1 ? MOUSE_SLOW : action[2] == 2 ? -MOUSE_SLOW : 0;
        if (dy != 0) {
            final double pitch = Math.toDegrees(Math.asin(clamp(camera().getDirection().getY())));
            final double next = pitch + Math.toDegrees(dy * 0.005);
            if (Math.abs(next) > PITCH_LIMIT_DEG)
                dy = 0;
        }
        if (lookOn) {
            // whole mouse units only; the fraction is carried, so a step realises its look to within
            // half a unit (0.14 deg) and the carry never moves more than half a unit in one tick
            lookCarryX += lookDxPerTick;
            lookCarryY += lookDyPerTick;
            dx = (int) Math.round(lookCarryX);
            dy = (int) Math.round(lookCarryY);
            lookCarryX -= dx;
            lookCarryY -= dy;
            if (dy != 0) {      // clamp to the pitch limit, dropping what would pass it
                final double pitch = Math.toDegrees(Math.asin(clamp(camera().getDirection().getY())));
                final double next = pitch + Math.toDegrees(dy * MOUSE_RAD_PER_UNIT);
                if (next > PITCH_LIMIT_DEG)
                    dy = (int) Math.floor(Math.toRadians(PITCH_LIMIT_DEG - pitch) / MOUSE_RAD_PER_UNIT);
                else if (next < -PITCH_LIMIT_DEG)
                    dy = (int) Math.ceil(Math.toRadians(-PITCH_LIMIT_DEG - pitch) / MOUSE_RAD_PER_UNIT);
                if (Math.abs(next) > PITCH_LIMIT_DEG)
                    lookCarryY = 0.0;
            }
        }
        mouse(dx, dy);
        stepTick++;
    }

    /** elapsed seconds of GameState's own ApplicativeTimer, the clock its projectiles and AI read */
    private static double gameClock() {
        return ((engine.misc.ApplicativeTimer) field(game, GameState.class, "timer")).getElapsedTimeInSeconds();
    }

    private static double clamp(final double v) {
        return Math.max(-1.0, Math.min(1.0, v));
    }

    private static Camera camera() {
        return canvas.getCanvasRenderer().getCamera();
    }

    private static void watchEnd() {
        final GameStatistics st = lastStats;
        if (st == null)
            return;
        if (!objectiveDone && st.getEnemiesCount() > 0 && st.getKilledEnemiesCount() >= st.getEnemiesCount()) {
            objectiveDone = true;
            ev("objective", "null", "\"kill_all_enemies\"", "null", "null");
        }
        final MissionStatus ms = st.getMissionStatus();
        if (!overReported && ms != null && ms != MissionStatus.DECEASED && ms != MissionStatus.ABORTED) {
            overReported = true;
            ev("mission_end", "null", q(ms.name()), "null", "null");
        }
    }

    // ------------------------------------------------------------- state
    private static boolean los(final double x0, final double z0, final double x1, final double z1, final boolean[][] map) {
        final double dist = Math.hypot(x1 - x0, z1 - z0);
        final int n = (int) Math.ceil(dist / 0.1);
        for (int i = 3; i < n - 5; i++) {
            final double t = (double) i / n;
            final int cx = (int) (x0 + (x1 - x0) * t), cz = (int) (z0 + (z1 - z0) * t);
            if (cx >= 0 && cx < map.length && cz >= 0 && cz < map[cx].length && map[cx][cz])
                return false;
        }
        return true;
    }

    private static String fmt(final double d) {
        return String.format(Locale.ROOT, "%.6f", d);
    }

    private static String state() {
        final Camera cam = camera();
        final PlayerData pd = player();
        final Weapon w = (Weapon) field(pd, PlayerData.class, "weaponInUse");
        final ReadOnlyVector3 loc = cam.getLocation(), dir = cam.getDirection();
        final String status = lastStats == null || lastStats.getMissionStatus() == null ? null : lastStats.getMissionStatus().name();
        final StringBuilder b = new StringBuilder(512);
        b.append("{\"tick\":").append(tick);
        b.append(",\"gt\":").append(String.format(Locale.ROOT, "%.9f", gameClock() - gameT0));
        b.append(",\"state\":").append(q(cur().getClass().getSimpleName()));
        b.append(",\"loc\":[").append(fmt(loc.getX())).append(',').append(fmt(loc.getY())).append(',').append(fmt(loc.getZ())).append(']');
        b.append(",\"dir\":[").append(fmt(dir.getX())).append(',').append(fmt(dir.getY())).append(',').append(fmt(dir.getZ())).append(']');
        b.append(",\"hp\":").append(pd.getHealth());
        b.append(",\"fov\":").append(fmt(cam.getFovY()));
        b.append(",\"aspect\":").append(fmt((double) cam.getWidth() / cam.getHeight()));
        b.append(",\"pstate\":").append(q(String.valueOf(playerState())));
        b.append(",\"weapon\":").append(q(w == null ? null : w.getLabel()));
        final boolean disp = pd.isCurrentWeaponAmmunitionCountDisplayable();
        b.append(",\"mag\":").append(disp ? String.valueOf(pd.getAmmunitionCountInPrimaryHandedWeapon()) : "null");
        b.append(",\"reserve\":").append(disp ? String.valueOf(pd.getAmmunitionCountInContainer()) : "null");
        b.append(",\"status\":").append(q(status));
        b.append(",\"killed\":").append(lastStats == null ? 0 : lastStats.getKilledEnemiesCount());
        b.append(",\"enemy_shots\":").append(enemyShots);
        b.append(",\"shots\":").append(shots);
        b.append(",\"hits\":").append(hits);
        final Level lv = level();
        b.append(",\"level\":").append(q(lv == null ? null : lv.getIdentifier()));
        final boolean[][] map = lv == null ? null : lv.getCollisionMap();
        b.append(",\"enemies\":[");
        final List<Map.Entry<Mesh, EnemyData>> list = lv == null ? new ArrayList<>() : sortedEnemies();
        for (int i = 0; i < list.size(); i++) {
            final ReadOnlyVector3 p = list.get(i).getKey().getTranslation();
            final EnemyData d = list.get(i).getValue();
            if (i > 0)
                b.append(',');
            b.append("{\"id\":\"soldier_").append(i).append("\",\"x\":").append(fmt(p.getX())).append(",\"z\":").append(fmt(p.getZ()));
            b.append(",\"y\":").append(fmt(p.getY()));
            final com.ardor3d.bounding.BoundingVolume wb = list.get(i).getKey().getWorldBound();
            if (wb instanceof com.ardor3d.bounding.BoundingBox) {
                final com.ardor3d.bounding.BoundingBox bb = (com.ardor3d.bounding.BoundingBox) wb;
                b.append(",\"cy\":").append(fmt(bb.getCenter().getY())).append(",\"hy\":").append(fmt(bb.getYExtent()));
            }
            b.append(",\"hp\":").append(d.getHealth()).append(",\"alive\":").append(d.isAlive());
            b.append(",\"los\":").append(map == null ? "null" : String.valueOf(los(loc.getX(), loc.getZ(), p.getX(), p.getZ(), map)));
            b.append('}');
        }
        b.append("],\"events\":[").append(events).append("]}");
        events.setLength(0);
        firstEvent = true;
        return b.toString();
    }
}
