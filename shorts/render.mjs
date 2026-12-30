// node render.mjs --gallery out.jpg     every map prop on one picture
// node render.mjs out.mp4 [part parts]   renders one part of the film
// node render.mjs --posts dir           the news posts of work/posts.json
// node render.mjs --stills dir 1.0 2.5   saves single frames to look at
import { spawn } from 'node:child_process';
import { createReadStream, mkdirSync, readFileSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { dirname, extname, join, normalize } from 'node:path';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';

const root = dirname(fileURLToPath(import.meta.url));
const types = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.png': 'image/png', '.jpg': 'image/jpeg', '.ttf': 'font/ttf' };
const server = createServer((q, r) => {
  const file = join(root, normalize(decodeURIComponent(new URL(q.url, 'http://x').pathname)));
  try { if (!statSync(file).isFile()) throw 0; } catch { return r.writeHead(404).end(); }
  r.writeHead(200, { 'content-type': types[extname(file)] ?? 'application/octet-stream' }); createReadStream(file).pipe(r);
}).listen(0, '127.0.0.1');
await once(server, 'listening');

const browser = await puppeteer.launch({
  executablePath: process.env.CHROME ?? '/usr/bin/google-chrome', protocolTimeout: 600000,
  args: ['--no-sandbox', `--use-angle=${process.env.ANGLE ?? 'swiftshader'}`, '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--hide-scrollbars', '--force-color-profile=srgb'],
});
let failed = null;
const mode = process.argv[2];
try {
  const page = await browser.newPage();
  await page.setViewport({ width: 1080, height: mode === '--posts' ? 1350 : 1920 });
  page.on('pageerror', (e) => { failed = e; });
  page.on('console', (m) => m.type() === 'error' && console.error('page:', m.text()));
  await page.goto(`http://127.0.0.1:${server.address().port}/engine/${{ '--gallery': 'gallery', '--posts': 'post' }[mode] ?? 'index'}.html`);
  while (!(await page.evaluate(() => window.ready))) { if (failed) throw failed; await new Promise((r) => setTimeout(r, 200)); }
  const shot = async (t, extra = {}) => { await page.evaluate((t) => window.seek(t), t); if (failed) throw failed; return page.screenshot({ type: 'jpeg', quality: 96, optimizeForSpeed: true, ...extra }); };
  if (mode === '--posts') {
    mkdirSync(process.argv[3], { recursive: true });
    for (const [i, name] of (await page.evaluate(() => window.names)).entries()) { await page.evaluate((i) => window.show(i), i); if (failed) throw failed; await page.screenshot({ path: join(process.argv[3], name), type: 'jpeg', quality: 95 }); }
  } else if (mode === '--gallery') await page.screenshot({ path: process.argv[3], fullPage: true, type: 'jpeg', quality: 92 });
  else if (mode === '--stills') {
    const [dir, ...times] = process.argv.slice(3);
    mkdirSync(dir, { recursive: true });
    for (const t of times) { const a = Date.now(); await shot(+t, { path: join(dir, `${(+t).toFixed(2).padStart(6, '0')}.jpg`) }); console.log(t, Date.now() - a, 'ms'); }
  } else {
    const [out, part = 0, parts = 1] = process.argv.slice(2);
    const { fps, duration } = JSON.parse(readFileSync(join(root, 'work/plan.json')));
    const total = Math.ceil(duration * fps), from = Math.floor((total * part) / parts), to = Math.floor((total * (+part + 1)) / parts);
    const ff = spawn('ffmpeg', ['-v', 'error', '-y', '-f', 'image2pipe', '-c:v', 'mjpeg', '-framerate', String(fps), '-i', '-', '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p',
      '-c:v', 'libx264', '-preset', 'medium', '-crf', '17', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', out], { stdio: ['pipe', 'inherit', 'inherit'] });
    for (let f = from; f < to; f++) {
      if (!ff.stdin.write(await shot(f / fps))) await once(ff.stdin, 'drain');
      if ((f - from) % 60 === 0) console.log(`frame ${f - from}/${to - from}`);
    }
    ff.stdin.end();
    const [code] = await once(ff, 'close');
    if (code) throw new Error(`ffmpeg exit ${code}`);
  }
} finally { await browser.close(); server.close(); }
