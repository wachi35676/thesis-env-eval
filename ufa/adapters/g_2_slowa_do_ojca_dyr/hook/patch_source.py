"""Apply the guarded hook attachment points to a COPY of the game source (argv[1])."""
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
GLOBAL = [("Keyboard.GetState()", "UfaHook.GetKeyboard()"),
          ("Mouse.GetState()", "UfaHook.GetMouse()"),
          ("Mouse.SetPosition(", "UfaHook.SetMouse(")]
PATCHES = {
    "Program.cs": [("FormSetup form = new FormSetup();",
                    "if (UfaHook.Enabled) { UfaHook.Run(); return; }\n"
                    "            FormSetup form = new FormSetup();")],
    "Arena.cs": [("            xmlDoc.Load(levelFilename);",
                  "            xmlDoc.Load(UfaHook.Path(levelFilename));")],
    "Player.cs": [("Player p = Program.game.play.getPlayerShotedBy(this);",
                   "Player p = Program.game.play.getPlayerShotedBy(this); UfaHook.OnShot(this, p);"),
                  ("                life--;", "                life--; UfaHook.OnHit(this, killer);")],
    "GameMode.cs": [("                win = true;", "                win = true; UfaHook.OnEnd(true, \"win\");"),
                    ("                whyLost = why;", "                whyLost = why; UfaHook.OnEnd(false, why);")],
    "Game1.cs": [("        public void startMainMenu()",
                  "        public void UfaUpdate(GameTime gt) { Update(gt); }\n"
                  "        public void UfaDraw(GameTime gt) { Draw(gt); }\n\n"
                  "        public void startMainMenu()")],
}
for f in sorted(root.glob("*.cs")):
    if f.name == "UfaHook.cs":
        continue
    s = f.read_bytes().decode("utf-8-sig")
    for a, b in GLOBAL:
        s = s.replace(a, b)
    for a, b in PATCHES.get(f.name, []):
        n = s.count(a)
        if n != 1:
            sys.exit(f"{f.name}: expected one match of {a!r}, found {n}")
        s = s.replace(a, b)
    f.write_bytes(s.encode("utf-8"))
print("patched")
