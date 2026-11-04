package com.main;

import java.awt.event.KeyEvent;
import java.awt.event.MouseWheelEvent;
import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.lang.reflect.Proxy;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Random;

import javax.imageio.ImageIO;
import javax.sound.sampled.Clip;

import com.CubicMesh;
import com.DPoint3D;
import com.DrawObject;
import com.Monster;
import com.Point3D;
import com.scene.Block;
import com.scene.Scene;
import com.scene.Weapon;

/**
 * UFA hook (T1) for LinkinLand. Inert unless the environment variable UFA_HOOK_PORT is set.
 *
 * When armed the game shows no loader dialog and starts no Engine thread. This class owns
 * the main thread, listens on 127.0.0.1:port and runs the game's own MainFrame.up() in
 * LOCKSTEP: one engine frame is the game's fixed 50 ms (Engine.dt), and a control step
 * advances 2, 3, 3, 2, 3, 3 ... frames, so three control steps are exactly 400 ms.
 *
 * Protocol, one line per command and one JSON line per reply:
 *   reset SEED
 *   step MOVE TURN PITCH FIRE JUMP CROUCH RELOAD NEXTWEAPON RENDER [DYAW DPITCH]
 *             DYAW DPITCH (contract 1.1 look, degrees, + = left / up) replace TURN and PITCH
 *             and are spread evenly over the step's 2 or 3 engine frames, as turns are
 *   draw      render the current frame into the game window
 *   shot PATH render and write the game frame, with its LIFE and AMMO panel, as PNG (Linux path)
 *   close
 */
public final class Ufa {

	public static final String PORT = System.getenv("UFA_HOOK_PORT");
	public static final boolean ACTIVE = PORT != null;
	public static final String MAP = envOr("UFA_MAP", "arena");
	public static final int LEVEL = Integer.parseInt(envOr("UFA_LEVEL", "0"));

	private static final double DEG = Math.PI / 180.0;
	private static final double[] TURN_DEG = {0.0, 9.2, -9.2, 27.5, -27.5};
	private static final double[] PITCH_DEG = {0.0, 9.2, -9.2};
	private static final double PITCH_LIMIT = 80.0 * DEG;
	private static final int FRAME_MS = com.Engine.dt;
	/** FireThread sleeps 1000 ms between rounds of an automatic weapon. */
	private static final int AUTO_FRAMES = 1000 / FRAME_MS;

	private static Random rng = new Random(0);
	private static StringBuilder ev = new StringBuilder();
	private static boolean evFirst = true;
	private static int tick = 0;
	private static long steps = 0;
	private static boolean skipDraw = true;
	private static boolean dead = false;

	private static MainFrame mf;
	private static List<DrawObject> objects = new ArrayList<DrawObject>();
	private static IdentityHashMap<DrawObject, Integer> ids = new IdentityHashMap<DrawObject, Integer>();
	private static double[][] walls = new double[0][];

	private static int prevMove = 0;
	private static boolean prevCrouch = false;
	private static boolean prevFire = false;
	private static boolean firing = false;
	private static int nextShot = 0;

	private Ufa() {}

	private static String envOr(String k, String d) {
		String v = System.getenv(k);
		return v == null ? d : v;
	}

	// ---------------------------------------------------------------- called from game code

	/** Replaces Math.random in the simulation when armed, so an episode is seeded. */
	public static double random() {
		return ACTIVE ? rng.nextDouble() : Math.random();
	}

	/** The shipped game needs an audio device; armed, every clip is a silent stub. */
	public static Clip nullClip() {
		return (Clip) Proxy.newProxyInstance(Clip.class.getClassLoader(), new Class<?>[] {Clip.class},
				(p, m, a) -> {
					Class<?> r = m.getReturnType();
					if (r == boolean.class) { return Boolean.FALSE; }
					if (r == int.class) { return Integer.valueOf(0); }
					if (r == long.class) { return Long.valueOf(0L); }
					if (r == float.class) { return Float.valueOf(0f); }
					return null;
				});
	}

	/** Prefilter for the per block collision and height tests. It only skips blocks those
	 *  tests cannot match. It works in the same view frame as buildTransformedPolygon, which
	 *  is pitched: the collision polygon moves with the camera pitch, a shipped quirk, so a
	 *  world space box would be wrong. The player square has half diagonal 177, and the
	 *  height test is a point in polygon test. UFA_NOFILTER=1 turns it off for a proof run. */
	static final double MARGIN_BODY = 200.0;
	static final double MARGIN_POINT = 8.0;
	private static final boolean FILTER = ACTIVE && System.getenv("UFA_NOFILTER") == null;

	static boolean far(Game g, Block b, int px, int py, double m) {
		if (!FILTER) {
			return false;
		}
		Point3D[] p = b.getMesh().points;
		Point3D a = p[0];
		Point3D c = p[2];
		double hx = 0.5 * (c.x - a.x);
		double hy = 0.5 * (c.y - a.y);
		double r = m + Math.sqrt(hx * hx + hy * hy);
		double x = a.x + hx - px;
		double y = a.y + hy - py;
		double vx = g.viewDirectionCos * x + g.viewDirectionSin * y;
		if (vx > r || vx < -r) {
			return true;
		}
		double vy = g.sightLatDirectionCos * (g.viewDirectionCos * y - g.viewDirectionSin * x)
				+ g.sightLatDirectionSin * (a.z - g.MOVZ);
		return vy > r || vy < -r;
	}

	static boolean skipDraw() {
		return ACTIVE && skipDraw;
	}

	static void damageTaken(DrawObject monster) {
		if (ACTIVE) {
			event("damage_taken", idOf(monster), "\"self\"", 1, "\"monster_reach\"");
		}
	}

	static void pickup(DrawObject dro, String what) {
		if (ACTIVE) {
			event("pickup", "\"self\"", idOf(dro), 1, "\"" + what + "\"");
		}
	}

	/** After GameStatistics.checkKilled: the shot's nearest object has been resolved. */
	static void shotHit(DrawObject dro) {
		if (!ACTIVE) {
			return;
		}
		if (dro instanceof Monster) {
			event("hit", "\"self\"", idOf(dro), 1, "\"monster\"");
			event("damage_dealt", "\"self\"", idOf(dro), 1, "\"monster\"");
			if (!dro.isVisible()) {
				event("kill", "\"self\"", idOf(dro), 1, "\"monster\"");
			}
		} else {
			event("hit", "\"self\"", idOf(dro), 1, "\"object_destroyed_" + dro.getIndex() + "\"");
		}
	}

	public static void respawned(Monster m) {
		if (ACTIVE) {
			event("respawn", "null", idOf(m), 1, "\"monster_resurrection\"");
		}
	}

	static void onGameOver() {
		if (!dead) {
			dead = true;
			event("death", "null", "\"self\"", 1, "null");
		}
	}

	private static String idOf(DrawObject d) {
		Integer i = ids.get(d);
		return i == null ? "null" : i.toString();
	}

	private static void event(String type, String src, String tgt, double amount, String detail) {
		if (!evFirst) {
			ev.append(',');
		}
		evFirst = false;
		ev.append("[\"").append(type).append("\",").append(tick).append(',').append(src).append(',')
				.append(tgt).append(',').append(amount).append(',').append(detail).append(']');
	}

	// ---------------------------------------------------------------- server

	static void serve(MainFrame frame, String[] args) throws IOException {
		mf = frame;
		ServerSocket srv = new ServerSocket(Integer.parseInt(PORT), 1, InetAddress.getByName("127.0.0.1"));
		Socket s = srv.accept();
		s.setTcpNoDelay(true);
		BufferedReader in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.US_ASCII));
		OutputStream out = s.getOutputStream();
		String line;
		while ((line = in.readLine()) != null) {
			String[] t = line.trim().split(" ");
			String reply;
			try {
				if ("reset".equals(t[0])) {
					doReset(Long.parseLong(t[1]), args);
					reply = state();
				} else if ("step".equals(t[0])) {
					doStep(t);
					reply = state();
				} else if ("draw".equals(t[0])) {
					mf.ufaDraw();
					reply = "{\"ok\":1}";
				} else if ("shot".equals(t[0])) {
					mf.ufaDraw();
					ImageIO.write(mf.ufaFrame(), "png", new File(line.trim().substring(5)));
					reply = "{\"ok\":1}";
				} else if ("close".equals(t[0])) {
					out.write("{\"ok\":1}\n".getBytes(StandardCharsets.US_ASCII));
					out.flush();
					break;
				} else {
					reply = "{\"error\":\"unknown command\"}";
				}
			} catch (Exception e) {
				e.printStackTrace();
				reply = "{\"error\":\"" + String.valueOf(e).replace('"', ' ').replace('\\', '/') + "\"}";
			}
			out.write((reply + "\n").getBytes(StandardCharsets.US_ASCII));
			out.flush();
		}
		System.exit(0);
	}

	private static void doReset(long seed, String[] args) {
		rng = new Random(seed);
		tick = 0;
		steps = 0;
		dead = false;
		prevMove = 0;
		prevCrouch = false;
		prevFire = false;
		firing = false;
		nextShot = 0;
		ev = new StringBuilder();
		evFirst = true;
		mf.ufaNewGame(args);
		Scene sc = mf.ufaGame().ufaScene();
		objects = new ArrayList<DrawObject>(sc.objects);     // spawn order, stable ids
		ids = new IdentityHashMap<DrawObject, Integer>();
		for (int i = 0; i < objects.size(); i++) {
			ids.put(objects.get(i), Integer.valueOf(i));
		}
		walls = buildWalls(sc);
		event("round_start", "null", "null", 0, "\"" + MAP + "\"");
	}

	/** Bounds of the block meshes that draw solid faces, for the line of sight test. */
	private static double[][] buildWalls(Scene sc) {
		ArrayList<double[]> out = new ArrayList<double[]>();
		if (sc.map != null) {
			for (Block b : sc.map.blocks) {
				if (b == null || (b.getBlock_type() != Block.BLOCK_TYPE_FULL_WALL
						&& b.getBlock_type() != Block.BLOCK_TYPE_GRID)) {
					continue;
				}
				double[] r = {1e18, -1e18, 1e18, -1e18, 1e18, -1e18};
				for (Point3D p : b.getMesh().points) {
					r[0] = Math.min(r[0], p.x);
					r[1] = Math.max(r[1], p.x);
					r[2] = Math.min(r[2], p.y);
					r[3] = Math.max(r[3], p.y);
					r[4] = Math.min(r[4], p.z);
					r[5] = Math.max(r[5], p.z);
				}
				out.add(r);
			}
		}
		return out.toArray(new double[0][]);
	}

	private static void press(int code) {
		mf.keyPressed(new KeyEvent(mf, KeyEvent.KEY_PRESSED, 0L, 0, code, KeyEvent.CHAR_UNDEFINED));
	}

	private static void release(int code) {
		mf.keyReleased(new KeyEvent(mf, KeyEvent.KEY_RELEASED, 0L, 0, code, KeyEvent.CHAR_UNDEFINED));
	}

	private static final int[] MOVE_KEY = {0, KeyEvent.VK_W, KeyEvent.VK_S, KeyEvent.VK_A, KeyEvent.VK_D};

	private static void doStep(String[] t) {
		if (dead) {
			return;                   // the engine stopped at game over
		}
		int move = Integer.parseInt(t[1]);
		int turn = Integer.parseInt(t[2]);
		int pitch = Integer.parseInt(t[3]);
		boolean fire = !"0".equals(t[4]);
		boolean jump = !"0".equals(t[5]);
		boolean crouch = !"0".equals(t[6]);
		boolean reload = !"0".equals(t[7]);
		boolean next = !"0".equals(t[8]);
		skipDraw = "0".equals(t[9]);
		boolean look = t.length >= 12;
		double lookYaw = look ? Double.parseDouble(t[10]) : 0.0;
		double lookPitch = look ? Double.parseDouble(t[11]) : 0.0;

		Game game = mf.ufaGame();
		if (move != prevMove) {
			if (prevMove != 0) {
				release(MOVE_KEY[prevMove]);
			}
			if (move != 0) {
				press(MOVE_KEY[move]);
			}
			prevMove = move;
		}
		if (crouch != prevCrouch) {
			if (crouch) {
				press(KeyEvent.VK_C);
			} else {
				release(KeyEvent.VK_C);
			}
			prevCrouch = crouch;
		}
		if (jump) {
			press(KeyEvent.VK_SPACE);
		}
		if (reload) {
			press(KeyEvent.VK_R);
		}
		if (next) {
			if (game.ufaSelected() + 1 >= game.ufaWeapons().length) {
				press(KeyEvent.VK_1);          // the wheel stops at the end; wrap
			} else {
				mf.mouseWheelMoved(new MouseWheelEvent(mf, MouseWheelEvent.MOUSE_WHEEL,
						0L, 0, 0, 0, 0, false, MouseWheelEvent.WHEEL_UNIT_SCROLL, 1, -1));
			}
		}
		if (fire && !prevFire) {
			firing = true;
			nextShot = tick;
		} else if (!fire) {
			firing = false;           // MainFrame.mouseReleased -> stopFire
		}
		prevFire = fire;

		int frames = (int) ((steps + 1) * 8 / 3 - steps * 8 / 3);
		double dYaw = (look ? lookYaw : TURN_DEG[turn]) * DEG / frames;
		double dPitch = (look ? lookPitch : PITCH_DEG[pitch]) * DEG / frames;
		for (int i = 0; i < frames && !dead; i++) {
			if (firing && tick >= nextShot) {
				// one pass of the FireThread loop, on the game clock
				if (game.ufaFireOnce()) {
					event("weapon_fired", "\"self\"", "null", 1, "\"" + game.getWeapon().getName() + "\"");
					if (game.getWeapon().isAutomaticWeapon()) {
						nextShot = tick + AUTO_FRAMES;
					} else {
						firing = false;
					}
				} else {
					firing = false;
				}
			}
			double s = game.getSightLatDirection();
			double dp = Math.max(-PITCH_LIMIT - s, Math.min(PITCH_LIMIT - s, dPitch));
			mf.ufaLook(dYaw, dp);
			mf.up();
			tick++;
		}
		steps++;
	}

	private static boolean los(double ex, double ey, double ez, double tx, double ty, double tz) {
		double[] o = {ex, ey, ez};
		double[] d = {tx - ex, ty - ey, tz - ez};
		for (double[] w : walls) {
			double t0 = 0.0;
			double t1 = 1.0;
			boolean hit = true;
			for (int a = 0; a < 3 && hit; a++) {
				double lo = w[a * 2];
				double hi = w[a * 2 + 1];
				if (Math.abs(d[a]) < 1e-9) {
					if (o[a] < lo || o[a] > hi) {
						hit = false;
					}
				} else {
					double u = (lo - o[a]) / d[a];
					double v = (hi - o[a]) / d[a];
					t0 = Math.max(t0, Math.min(u, v));
					t1 = Math.min(t1, Math.max(u, v));
					if (t0 > t1) {
						hit = false;
					}
				}
			}
			if (hit) {
				return false;
			}
		}
		return true;
	}

	private static String state() {
		Game g = mf.ufaGame();
		Weapon w = g.getWeapon();
		StringBuilder b = new StringBuilder(4096);
		b.append("{\"tick\":").append(tick)
				.append(",\"x\":").append(g.POSX).append(",\"y\":").append(g.POSY)
				.append(",\"z\":").append(g.ufaZ()).append(",\"eye\":").append(g.MOVZ)
				.append(",\"vd\":").append(g.getViewDirection())
				.append(",\"sl\":").append(g.getSightLatDirection())
				.append(",\"life\":").append(g.getLIFE()).append(",\"life_max\":").append(g.ufaMaxLife())
				.append(",\"weapon\":\"").append(w.getName()).append('"')
				.append(",\"slot\":").append(g.ufaSelected())
				.append(",\"mag\":").append(w.LOADED_AMMO).append(",\"res\":").append(w.AMMO)
				.append(",\"melee\":").append(w.isHitWeapon() ? 1 : 0)
				.append(",\"auto\":").append(w.isAutomaticWeapon() ? 1 : 0)
				.append(",\"crouch\":").append(g.crouch ? 1 : 0)
				.append(",\"dead\":").append(dead ? 1 : 0)
				.append(",\"kills\":").append(g.getGameStatistics().getKilled())
				.append(",\"destroyed\":").append(g.getGameStatistics().getDestroyed_objects())
				.append(",\"shots\":").append(g.getGameStatistics().getTotalShots())
				.append(",\"map\":\"").append(g.map_name).append('"');
		b.append(",\"m\":[");
		StringBuilder items = new StringBuilder();
		boolean first = true;
		boolean firstItem = true;
		int others = 0;
		double eye = g.MOVZ;
		for (int i = 0; i < objects.size(); i++) {
			DrawObject d = objects.get(i);
			CubicMesh cm = (CubicMesh) d.getMeshes()[0];
			if (d instanceof Monster) {
				DPoint3D c = cm.findCentroid();
				double z0 = cm.point000.z;
				boolean see = d.isVisible() && los(g.POSX, g.POSY, eye, c.x, c.y, z0 + cm.getLenDZ() * 0.5);
				if (!first) {
					b.append(',');
				}
				first = false;
				b.append('[').append(i).append(',').append(c.x).append(',').append(c.y).append(',').append(z0)
						.append(',').append(((Monster) d).getLife()).append(',').append(d.isVisible() ? 1 : 0)
						.append(',').append(see ? 1 : 0).append(',').append(d.getIndex())
						.append(',').append(cm.getLenDZ()).append(']');
			} else if (d.getIndex() == DrawObject.AMMO_INDEX || d.getIndex() == DrawObject.FIRST_AID_KIT_INDEX) {
				DPoint3D c = cm.findCentroid();
				if (!firstItem) {
					items.append(',');
				}
				firstItem = false;
				items.append('[').append(i).append(',').append(d.getIndex()).append(',').append(c.x).append(',')
						.append(c.y).append(',').append(cm.point000.z).append(',').append(d.isVisible() ? 1 : 0)
						.append(']');
			} else if (d.isVisible()) {
				others++;
			}
		}
		b.append("],\"it\":[").append(items).append("],\"props\":").append(others);
		b.append(",\"ev\":[").append(ev).append("]}");
		ev = new StringBuilder();
		evFirst = true;
		return b.toString();
	}
}
