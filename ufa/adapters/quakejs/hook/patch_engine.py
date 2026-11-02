#!/usr/bin/env python3
"""Build a hooked WORKING COPY of the prebuilt QuakeJS dedicated server.

Usage: patch_engine.py <pristine ioq3ded.js> <out.js>

Exact string edits on the generated JavaScript, each asserted to match once, plus the
prefix and suffix beside this file. The pristine download is only read.

The edits:
  1. _Sys_Milliseconds reads UFA.ms, the virtual clock, instead of process.hrtime.
  2. SYSC.FS_Startup uses UFA.installManifest. The stock path fetches a manifest from the
     content server, requires the Quake III demo installers by checksum and shows their EULA.
     This path contacts no server, installs no Quake III file and never reaches the prompt.
  3. emscripten_set_main_loop hands the frame function to the host, so frames run on request.
  4. _srand takes the run's seed, and _time and _clock follow the virtual clock, so the engine
     side rand() used by botlib repeats between runs.
  5. The WebSocket message handler accepts the current ws package, which has no flags argument.

Usage for the browser client, used only by the screenshot:
    patch_engine.py --client <pristine ioquake3.js> <out.js>
Only SYSC.FS_Startup changes there: the paks come from the local view server, no content server
is contacted, no Quake III file is installed and the EULA prompt is never reached.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

EDITS = [
    ("function _Sys_Milliseconds() {\n",
     "function _Sys_Milliseconds() {\n  \t\treturn UFA.ms;\n", "virtual clock"),
    ("FS_Startup:function (callback) {\n  \t\t\tSYSC.UpdateManifest(function (err) {",
     "FS_Startup:function (callback) {\n"
     "  \t\t\treturn UFA.installManifest(Browser.safeCallback(callback));\n"
     "  \t\t\tSYSC.UpdateManifest(function (err) {", "local manifest, no content server"),
    ("function _emscripten_set_main_loop(func, fps, simulateInfiniteLoop) {\n",
     "function _emscripten_set_main_loop(func, fps, simulateInfiniteLoop) {\n"
     "      Module['noExitRuntime'] = true;\n"
     "      UFA.frame = function () { Runtime.dynCall('v', func); };\n"
     "      return;\n", "manual frames"),
    ("function _srand(seed) {\n      HEAP32[((___rand_seed)>>2)]=seed\n",
     "function _srand(seed) {\n      HEAP32[((___rand_seed)>>2)]=UFA.seed\n", "seeded engine rand"),
    ("function _time(ptr) {\n      var ret = Math.floor(Date.now()/1000);",
     "function _time(ptr) {\n      var ret = 1000000000 + Math.floor(UFA.ms/1000);", "virtual time()"),
    ("return Math.floor((Date.now() - _clock.start) * (1000000/1000));",
     "return UFA.ms * 1000;", "virtual clock()"),
    ("if (!flags.binary) {\n                return;\n              }\n              handleMessage(",
     "handleMessage(", "ws package without flags"),
]


CLIENT_FS = """FS_Startup:function (callback) {
  			var done = Browser.safeCallback(callback);
  			var home = Pointer_stringify(_Cvar_VariableString(allocate(intArrayFromString('fs_homepath'), 'i8', ALLOC_STACK)));
  			function set(name, value) {
  				var sp = Runtime.stackSave();
  				_Cvar_Set(allocate(intArrayFromString(name), 'i8', ALLOC_STACK), allocate(intArrayFromString(value), 'i8', ALLOC_STACK));
  				Runtime.stackRestore(sp);
  			}
  			function mk(p) { try { FS.mkdir(p, 0777); } catch (e) {} }
  			mk(home + '/baseoa'); mk(home + '/baseoa/vm');
  			var manifest = UFA.paks.map(function (n) { return 'baseoa/' + n + '@0@0'; }).join(' ');
  			if (UFA.loaded) { set('fs_manifest', manifest); return done(); }
  			var names = UFA.paks.concat(UFA.vms.map(function (n) { return 'vm/' + n; })).concat(['ufa_view.cfg']);
  			(function next(i) {
  				if (i >= names.length) { UFA.loaded = true; set('fs_manifest', manifest); return done(); }
  				fetch('/files/' + names[i]).then(function (r) { return r.arrayBuffer(); }).then(function (b) {
  					FS.writeFile(home + '/baseoa/' + names[i], new Uint8Array(b), { encoding: 'binary', flags: 'w', canOwn: true });
  					next(i + 1);
  				});
  			})(0);
  			return;
  			SYSC.UpdateManifest(function (err) {"""


def client(src, out):
    s = open(src, encoding="utf-8", errors="surrogateescape", newline="").read().replace("\r\n", "\n")
    find = "FS_Startup:function (callback) {\n  \t\t\tSYSC.UpdateManifest(function (err) {"
    if s.count(find) != 1:
        sys.exit("FIND-COUNT client")
    with open(out, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(s.replace(find, CLIENT_FS, 1))
    print("wrote", out)


def main():
    if sys.argv[1] == "--client":
        return client(sys.argv[2], sys.argv[3])
    src, out = sys.argv[1], sys.argv[2]
    s = open(src, encoding="utf-8", errors="surrogateescape", newline="").read().replace("\r\n", "\n")
    for find, repl, desc in EDITS:
        n = s.count(find)
        if n != 1:
            sys.exit("FIND-COUNT %d for %s" % (n, desc))
        s = s.replace(find, repl, 1)
    pre = open(os.path.join(HERE, "host_prefix.js"), encoding="utf-8").read()
    suf = open(os.path.join(HERE, "host_suffix.js"), encoding="utf-8").read()
    with open(out, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(pre + s + "\n" + suf)
    print("wrote", out, len(s))


if __name__ == "__main__":
    main()
