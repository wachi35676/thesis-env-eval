// UFA host, appended to the patched build. Boots the server on the virtual clock, then runs the
// lockstep line protocol on 127.0.0.1. The world only advances when a line arrives.
(function () {
	var net = require('net');
	var port = parseInt(process.env.UFA_PORT || '0', 10);
	var manifest = require('fs').readdirSync('home/baseoa').filter(function (n) {
		return /\.pk3$/.test(n);
	}).sort().map(function (n) { return 'baseoa/' + n; });

	function cvarSet(name, value) {
		var sp = Runtime.stackSave();
		_Cvar_Set(allocate(intArrayFromString(name), 'i8', ALLOC_STACK),
		          allocate(intArrayFromString(value), 'i8', ALLOC_STACK));
		Runtime.stackRestore(sp);
	}
	function frame() {
		UFA.ms += UFA.stepMs;
		UFA.frame();
	}
	UFA.installManifest = function (cb) {
		// Local files only: no content server, no installer, no prompt. See ADAPTER.md.
		cvarSet('fs_manifest', manifest.map(function (n) { return n + '@0@0'; }).join(' '));
		cb();
	};

	function step(line) {
		UFA.state = null;
		cvarSet('thesis_line', line);
		for (var guard = 0; UFA.state === null; guard++) {
			if (guard > 2000) { throw new Error('no state after 2000 frames'); }
			frame();
		}
		cvarSet('thesis_line', '');
		return UFA.state;
	}

	function serve() {
		var srv = net.createServer(function (sock) {
			sock.setNoDelay(true);
			var buf = '';
			sock.on('data', function (d) {
				buf += d.toString('latin1');
				var i;
				while ((i = buf.indexOf('\n')) >= 0) {
					var line = buf.slice(0, i);
					buf = buf.slice(i + 1);
					if (line.indexOf('QUIT') === 0) { process.exit(0); }
					if (line.indexOf('ITEMS') === 0) {
						sock.write(UFA.items + '\n');
						continue;
					}
					sock.write(step(line) + '\n');
				}
			});
			sock.on('close', function () { process.exit(0); });
			sock.on('error', function () { process.exit(0); });
		});
		srv.listen(port, process.env.UFA_BIND || '127.0.0.1', function () {
			console.log('UFA host listening on ' + port);
		});
	}

	Module['callMain'](Module['arguments']);

	function boot() {
		if (UFA.ready) { serve(); return; }
		if (UFA.frame) { frame(); }
		setImmediate(boot);
	}
	boot();
})();
