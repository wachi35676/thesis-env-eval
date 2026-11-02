// UFA screenshot client. Runs the QuakeJS BROWSER client (a working copy of build/ioquake3.js) in
// headless Chromium with software WebGL, connects it to the lockstep server over the engine's own
// WebSocket transport, and writes one PNG of the real game canvas when asked.
//   node view_client.js <http_port> <server_port> <agent_cn> <out.png> <trigger_file> <log>
// Everything is served from this runtime on 127.0.0.1. No content server is contacted.
var http = require('http'), fs = require('fs'), path = require('path');
var playwright = require('playwright-core');
var httpPort = +process.argv[2], srvPort = +process.argv[3], cn = +process.argv[4];
var out = process.argv[5], trigger = process.argv[6], logPath = process.argv[7];
var root = path.join(__dirname, 'home', 'baseoa');
var paks = fs.readdirSync(root).filter(function (n) { return /\.pk3$/.test(n); }).sort();
var vms = ['qagame.qvm', 'cgame.qvm', 'ui.qvm'];
var logs = fs.createWriteStream(logPath);

var page_html = '<!doctype html><html><head><style>html,body{margin:0;background:#000}' +
	'#viewport-frame{width:800px;height:600px}</style></head><body><div id="viewport-frame"></div>' +
	// Current WebGL compilers refuse three things the 2014 GLSL relies on. This changes the text
	// given to the compiler and is used only by the screenshot client.
	'<script>(function(){var P=WebGLRenderingContext.prototype,o=P.shaderSource;' +
	'P.shaderSource=function(h,src){var seen={};src=src.split("\\n").filter(function(l){' +
	'return !/^\\s*#version/.test(l)&&!/gl_BackColor/.test(l);}).map(function(l){' +
	'var m=l.match(/^\\s*#define\\s+(\\w+)/);if(m){if(seen[m[1]])return "#undef "+m[1]+"\\n"+l;' +
	'seen[m[1]]=1;}return l;}).join("\\n");return o.call(this,h,src);};})();</script>' +
	'<script>var UFA={paks:' + JSON.stringify(paks) + ',vms:' + JSON.stringify(vms) + ',cn:' + cn + '};' +
	'window.onload=function(){ioq3.viewport=document.getElementById("viewport-frame");' +
	'ioq3.elementPointerLock=false;ioq3.callMain(["+set","fs_cdn","127.0.0.1:' + httpPort + '",' +
	'"+set","com_basegame","baseoa","+set","net_enabled","1","+set","s_initsound","0",' +
	'"+set","r_mode","-1","+set","r_customwidth","800","+set","r_customheight","600",' +
	'"+set","com_hunkMegs","128","+set","cl_allowDownload","0","+set","name","ufa_view",' +
	'"+set","cg_drawGun","1","+set","com_introPlayed","1",' +
	'"+connect","127.0.0.1:' + srvPort + '","+exec","ufa_view.cfg"]);};</script>' +
	'<script src="/ioquake3_ufa.js"></script></body></html>';

var srv = http.createServer(function (req, res) {
	var u = req.url.split('?')[0], file = null;
	if (u === '/' || u === '/index.html') {
		res.writeHead(200, { 'Content-Type': 'text/html' });
		return res.end(page_html);
	}
	if (u === '/ioquake3_ufa.js') { file = path.join(__dirname, 'ioquake3_ufa.js'); }
	var m = u.match(/^\/files\/([A-Za-z0-9_.\-\/]+)$/);
	if (m && m[1].indexOf('..') < 0) {
		// strip_glsl.py copies win over the paks: see that file.
		var over = path.join(__dirname, 'viewpaks', m[1]);
		file = fs.existsSync(over) ? over : path.join(root, m[1]);
	}
	if (!file || !fs.existsSync(file)) { res.writeHead(404); return res.end(); }
	res.writeHead(200, { 'Content-Type': 'application/octet-stream' });
	fs.createReadStream(file).pipe(res);
});

srv.listen(httpPort, '127.0.0.1', async function () {
	var browser = await playwright.chromium.launch({
		executablePath: process.env.UFA_CHROME, headless: true,
		args: ['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
			'--ignore-gpu-blocklist', '--mute-audio', '--disable-background-timer-throttling',
			'--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows']
	});
	var page = await browser.newPage({ viewport: { width: 800, height: 600 } });
	page.on('console', function (m) { logs.write(m.text() + '\n'); });
	page.on('pageerror', function (e) { logs.write('PAGEERROR ' + e.message + '\n'); });
	page.on('websocket', function (ws) { logs.write('WS ' + ws.url() + '\n'); });
	await page.goto('http://127.0.0.1:' + httpPort + '/');
	console.log('view page up');
	var t0 = Date.now();
	var timer = setInterval(async function () {
		if (fs.existsSync(trigger)) {
			clearInterval(timer);
			var png = await page.screenshot({ type: 'png' });
			fs.writeFileSync(out, png);
			console.log('view shot written ' + png.length);
			await browser.close();
			process.exit(0);
		}
		if (Date.now() - t0 > 600000) { process.exit(3); }
	}, 200);
});
