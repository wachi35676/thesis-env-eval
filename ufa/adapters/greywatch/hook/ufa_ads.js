/* UFA aim down sights for Greywatch (uid R40000), opt in key ``ads_on_aim``.
 * NOT part of the page. The adapter evaluates this over CDP after __ufa.boot,
 * and only when the launch config sets ads_on_aim, so the served tree, the
 * hook manifest and ufa_hook.js are untouched and the default path is the
 * frozen one.
 *
 * It wraps the input update that ufa_hook.js installed. That wrapper sets
 * i.ads = false on every tick. This one runs after it and holds the game's own
 * ADS input (the right mouse button every human player has, InputManager.ts
 * line 767) on the ticks of a step whose action carries ads = true. With
 * ads absent or false it writes false, which is what the frozen hook wrote, so
 * a step without the flag is unchanged.
 *
 * Three exclusions, each a shipped rule a human meets the same way:
 *  - a bolt left shut by an aimed shot (Player.boltHeld) is only worked when the
 *    ADS button comes up (Player.ts lines 1916 to 1927), so ADS is released on
 *    those ticks, as a human releases it to work the bolt;
 *  - in a vehicle the ADS input means a gunner zoom (Game.ts line 5880); this
 *    change is for the body on foot only, so it is not held there;
 *  - nothing is held while the body is dead.
 * Returns "ok" when wired, or a reason string the adapter raises on.
 */
(function () {
  var U = window.__ufa;
  if (!U || !U.g || !U.g.input || !U.g.player) return "no_hook";
  if (typeof U.g.input.update !== "function") return "no_input_update";
  if (U.adsWired) return "ok";
  var g = U.g, i = g.input, p = g.player, inner = i.update;
  i.update = function () {
    var r = inner.apply(i, arguments);
    var a = U.act;
    i.ads = !!(a && a.ads === true) && !g.driving && !!p.alive && !p.boltHeld;
    return r;
  };
  U.adsWired = true;
  return "ok";
})()
