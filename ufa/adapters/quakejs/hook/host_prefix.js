// UFA host, prepended to a WORKING COPY of QuakeJS build/ioq3ded.js (see patch_engine.py).
// Sets the Emscripten Module options before the generated code reads them.
// Nothing here runs unless the file is built by patch_engine.py; the pristine build is untouched.
var UFA = {
	ms: 0,                 // the virtual clock read by _Sys_Milliseconds
	frame: null,           // Sys_Frame, captured from emscripten_set_main_loop
	stateBuf: '',
	itemBuf: '',
	state: null,
	items: '{"items":[]}',
	ready: false,
	stepMs: 19             // one engine frame on the virtual clock
};
(function () {
	// Every source of randomness the JS side can reach is pinned to the seed.
	var seed = parseInt(process.env.UFA_SEED || '1', 10) >>> 0;
	var s = (Math.imul(seed, 2654435761) + 12345) >>> 0;
	UFA.seed = seed;
	Math.random = function () {
		s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
		return s / 4294967296;
	};
})();
UFA.onPrint = function (line) {
	if (line.indexOf('@UFA') === 0) {
		var kind = line.charAt(4), more = line.charAt(5), body = line.slice(7);
		if (kind === 'R') { UFA.ready = true; return; }
		if (kind === 'S') {
			UFA.stateBuf += body;
			if (more === '0') { UFA.state = UFA.stateBuf; UFA.stateBuf = ''; }
		} else if (kind === 'I') {
			UFA.itemBuf += body;
			if (more === '0') { UFA.items = UFA.itemBuf; UFA.itemBuf = ''; }
		}
		return;
	}
	if (process.env.UFA_QUIET !== '1') { process.stdout.write(line + '\n'); }
};
var ioq3ded = {
	noInitialRun: true,
	TOTAL_MEMORY: 536870912,
	print: UFA.onPrint,
	printErr: UFA.onPrint          // con_tty writes the console to stderr
};
