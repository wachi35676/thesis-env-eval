// UFA T1 hook for "2 slowa do ojca dyr". Compiled into the game's working copy.
// Armed only when the environment variable UFA_HOOK=1 is set. When it is unset,
// every UfaHook entry point falls through to the game's own XNA call.
// It reads game state and feeds the game's own input path. It changes no rule.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using Microsoft.Xna.Framework;
using Microsoft.Xna.Framework.Graphics;
using Microsoft.Xna.Framework.Input;

// FNA keeps GamerServices in a separate stub; the game only names the namespace.
namespace Microsoft.Xna.Framework.GamerServices { internal class UfaGamerServicesNamespaceStub { } }

namespace WindowsGame20110420
{
    static class UfaHook
    {
        public static readonly bool Enabled = Environment.GetEnvironmentVariable("UFA_HOOK") == "1";

        const int W = 640, H = 360;
        const int TicksPerStep = 8;              // 8 ticks of 1/60 s = 133.3 ms
        static readonly TimeSpan Dt = TimeSpan.FromTicks(166667);   // XNA's default TargetElapsedTime
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        static TimeSpan total = TimeSpan.Zero;
        static int ticks;
        static Keys[] keys = new Keys[0];
        static int mdx, mdy;
        static bool lb;
        static bool ended;
        static string reason = "";
        static string map = "";
        static List<string> events = new List<string>();
        static List<Player> giftOwners = new List<Player>();

        // ---------------------------------------------------- input path
        public static KeyboardState GetKeyboard()
        {
            if (!Enabled) return Keyboard.GetState();
            return new KeyboardState(keys);
        }

        public static MouseState GetMouse()
        {
            if (!Enabled) return Mouse.GetState();
            return new MouseState(W / 2 + mdx, H / 2 + mdy, 0,
                lb ? ButtonState.Pressed : ButtonState.Released, ButtonState.Released,
                ButtonState.Released, ButtonState.Released, ButtonState.Released);
        }

        public static void SetMouse(int x, int y)
        {
            if (!Enabled) Mouse.SetPosition(x, y);
        }

        public static string Path(string p)
        {
            return Enabled ? p.Replace('\\', '/') : p;
        }

        // ---------------------------------------------------- game event sites
        static int Id(Player p)
        {
            if (Program.game == null || Program.game.play == null) return -1;
            return Program.game.play.players.IndexOf(p);   // 0 is the agent, the list only grows
        }

        static void Ev(string type, int src, int tgt, double amount, string detail)
        {
            events.Add("[\"" + type + "\"," + ticks + "," + src + "," + tgt + ","
                + amount.ToString("R", Inv) + ",\"" + detail + "\"]");
        }

        public static void OnShot(Player shooter, Player target)
        {
            if (!Enabled) return;
            if (shooter == Program.game.play.playerOne)
                Ev("weapon_fired", 0, target == null ? -1 : Id(target), 0, target == null ? "miss" : "on_target");
        }

        // Called from Player.subLife just after life was decremented.
        public static void OnHit(Player victim, Player shooter)
        {
            if (!Enabled) return;
            Player one = Program.game.play.playerOne;
            int v = Id(victim), s = Id(shooter);
            bool dead = victim.life == 0;
            if (shooter == one)
            {
                Ev("hit", 0, v, 1, "agent_shot");
                Ev("damage_dealt", 0, v, 1, "agent_shot");
                if (dead) Ev("kill", 0, v, 1, "agent_kill");
            }
            else if (victim == one)
            {
                Ev("damage_taken", s, 0, 1, "enemy_attack");
                if (dead) Ev("death", s, 0, 1, "killed_by_enemy");
            }
            else
            {
                // The game's hunters hit whoever stands in their line, thieves included.
                Ev("hit", s, v, 1, "friendly_fire_enemy_on_enemy");
                if (dead) Ev("kill", s, v, 1, "friendly_fire_enemy_on_enemy");
            }
        }

        public static void OnEnd(bool win, string why)
        {
            if (!Enabled) return;
            ended = true;
            reason = win ? "win" : (why == "You Die" ? "death" : "gift_stolen");
            Ev("round_end", -1, -1, 0, reason);
        }

        // ---------------------------------------------------- main loop
        public static void Run()
        {
            CultureInfo.DefaultThreadCurrentCulture = Inv;
            System.Threading.Thread.CurrentThread.CurrentCulture = Inv;
            Program.screenWidth = W;
            Program.screenHeight = H;
            int port = int.Parse(Environment.GetEnvironmentVariable("UFA_PORT"));
            using (Program.game = new Game1())
            {
                Program.game.RunOneFrame();     // Initialize and LoadContent, then one frame of the menu
                var srv = new TcpListener(IPAddress.Loopback, port);
                srv.Start();
                Console.WriteLine("UFA ready on " + port);
                using (TcpClient c = srv.AcceptTcpClient())
                {
                    c.NoDelay = true;
                    srv.Stop();
                    var st = c.GetStream();
                    var rd = new StreamReader(st, new UTF8Encoding(false));
                    var wr = new StreamWriter(st, new UTF8Encoding(false));
                    wr.NewLine = "\n";
                    string line;
                    while ((line = rd.ReadLine()) != null)
                    {
                        string[] a = line.Trim().TrimStart('[').TrimEnd(']').Split(',');
                        string cmd = a[0].Trim('"', ' ');
                        if (cmd == "close") break;
                        string reply;
                        try { reply = Handle(cmd, a); }
                        catch (Exception e)
                        {
                            reply = "{\"error\":\"" + e.GetType().Name + ": "
                                + e.Message.Replace("\"", "'").Replace("\\", "/").Replace("\n", " ") + "\"}";
                            Console.WriteLine(e.ToString());
                        }
                        wr.WriteLine(reply);
                        wr.Flush();
                    }
                }
            }
        }

        static string Handle(string cmd, string[] a)
        {
            switch (cmd)
            {
                case "reset":
                    Reset(int.Parse(a[1].Trim(), Inv), int.Parse(a[2].Trim(), Inv),
                          a[3].Trim(' ', '"'), int.Parse(a[4].Trim(), Inv));
                    return State();
                case "step":
                    Step(int.Parse(a[1].Trim(), Inv), int.Parse(a[2].Trim(), Inv),
                         int.Parse(a[3].Trim(), Inv), int.Parse(a[4].Trim(), Inv));
                    return State();
                case "shot":
                    return Shot(a[1].Trim(' ', '"'));
                case "ping":
                    return "{\"ok\":true}";
            }
            return "{\"error\":\"unknown command\"}";
        }

        // Starts a round through the same calls the game's menus make, so no mode is authored.
        static void Reset(int seed, int mode, string level, int area)
        {
            Common.random = new Random(seed);
            Program.random = Common.random;
            events.Clear();
            ended = false; reason = "";
            total = TimeSpan.Zero; ticks = 0;
            keys = new Keys[0]; mdx = mdy = 0; lb = false;
            Game1 g = Program.game;
            if (mode == 1)
            {
                // ComponentMenuMain.startArcadeGame -> ArcadeStatePlay.active, skipping the story cards.
                new ArcadeStatePlay((uint)area).active();
                map = "data/level1.xml";
            }
            else
            {
                // ComponentPreSurvival.start
                g.Components.Clear();
                g.play = new ComponentPlay(g, level);
                g.Components.Add(g.play);
                g.Components.Add(new ComponentPlay2d());
                g.Components.Add(new EnemysGenerator(g));
                g.Components.Add(new GameModeSurvival(g, area));
                map = level;
            }
            giftOwners.Clear();
            foreach (Gift gf in g.play.gifts) giftOwners.Add(gf.owner);
            Ev("round_start", -1, -1, 0, map);
        }

        static void Step(int move, int turn, int pitch, int fire)
        {
            switch (move)
            {
                case 1: keys = new[] { Keys.E }; break;
                case 2: keys = new[] { Keys.D }; break;
                case 3: keys = new[] { Keys.S }; break;
                case 4: keys = new[] { Keys.F }; break;
                default: keys = new Keys[0]; break;
            }
            int[] tp = { 0, -2, 2, -6, 6 };      // pixels per tick, 0.01 rad per pixel in the game
            mdx = tp[turn];
            mdy = pitch == 1 ? -2 : (pitch == 2 ? 2 : 0);
            for (int i = 0; i < TicksPerStep && !ended; i++)
            {
                lb = fire != 0 && i < TicksPerStep / 2;  // press and release: the gun is semi-automatic
                total += Dt;
                ticks++;
                FrameworkDispatcher.Update();    // as Game.Tick does: services the audio voices
                Program.game.UfaUpdate(new GameTime(total, Dt));
                DiffGifts();
            }
            mdx = mdy = 0; lb = false;
        }

        static void DiffGifts()
        {
            List<Gift> gs = Program.game.play.gifts;
            for (int i = 0; i < gs.Count && i < giftOwners.Count; i++)
            {
                if (gs[i].owner != giftOwners[i])
                {
                    giftOwners[i] = gs[i].owner;
                    Ev("objective", Id(gs[i].owner), -1, i, "gift_taken");
                }
            }
        }

        static string F(float v) { return v.ToString("R", Inv); }

        static string State()
        {
            ComponentPlay pl = Program.game.play;
            Player me = pl.playerOne;
            var b = new StringBuilder(1024);
            b.Append("{\"ticks\":").Append(ticks);
            b.Append(",\"self\":[").Append(F(me.x)).Append(',').Append(F(me.y)).Append(',').Append(F(me.z))
             .Append(',').Append(F(me.xy)).Append(',').Append(F(me.lz)).Append(',').Append(me.life)
             .Append(',').Append(me.score).Append("],\"actors\":[");
            Vector3 eye = new Vector3(me.x, me.y, me.z);
            for (int i = 1; i < pl.players.Count; i++)
            {
                Player p = pl.players[i];
                bool los = pl.arena.is_clear_way_between(new Vector3(p.x, p.y, p.z), eye);
                if (i > 1) b.Append(',');
                b.Append('[').Append(i).Append(",\"").Append(p.GetType().Name).Append("\",")
                 .Append(F(p.x)).Append(',').Append(F(p.y)).Append(',').Append(F(p.z)).Append(',')
                 .Append(F(p.xy)).Append(',').Append(p.life).Append(',').Append(los ? 1 : 0).Append(']');
            }
            b.Append("],\"gifts\":[");
            for (int i = 0; i < pl.gifts.Count; i++)
            {
                Gift g = pl.gifts[i];
                if (i > 0) b.Append(',');
                b.Append('[').Append(F(g.position.X)).Append(',').Append(F(g.position.Y)).Append(',')
                 .Append(F(g.position.Z)).Append(',').Append(g.owner == null ? -1 : Id(g.owner)).Append(']');
            }
            b.Append("],\"events\":[").Append(string.Join(",", events.ToArray())).Append(']');
            b.Append(",\"ended\":").Append(ended ? "true" : "false");
            b.Append(",\"reason\":\"").Append(reason).Append("\",\"map\":\"").Append(map.Replace('\\', '/')).Append("\"}");
            events.Clear();
            return b.ToString();
        }

        // Renders only here. Update never needs Draw: the game's hit test is pure geometry.
        static string Shot(string path)
        {
            if (ticks == 0) return "{\"error\":\"no frame before the first tick\"}";
            GraphicsDevice gd = Program.game.GraphicsDevice;
            Program.game.UfaDraw(new GameTime(total, Dt));
            int w = gd.PresentationParameters.BackBufferWidth, h = gd.PresentationParameters.BackBufferHeight;
            var px = new Color[w * h];
            gd.GetBackBufferData(px);
            for (int i = 0; i < px.Length; i++) px[i].A = 255;
            using (var t = new Texture2D(gd, w, h))
            using (var fs = File.Create(path))
            {
                t.SetData(px);
                t.SaveAsPng(fs, w, h);
            }
            gd.Present();
            return "{\"ok\":true}";
        }
    }
}
