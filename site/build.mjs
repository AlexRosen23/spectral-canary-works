// Builds the public page: node site/build.mjs
// Plain files, no packages. Writes site/dist, checks it, then writes the Build Output that `cf deploy --prebuilt` uploads
// from .cloudflare/: one assets-only Worker (no server code) on Cloudflare's free plan. The app itself is not published.
import { createHash } from 'node:crypto';
import { cp, mkdir, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { extname, join, relative } from 'node:path';

const HERE = import.meta.dirname, SRC = join(HERE, 'src'), DIST = join(HERE, 'dist'), OUT = join(HERE, '..', '.cloudflare', 'output', 'v0');
const ORIGIN = 'https://spectral-canary.alextrosen.dev', BUY = 'https://alextrosen.dev/services/';
const WORKER = {
  name: 'spectral-canary', // https://spectral-canary.alextrosen.dev
  compatibilityDate: '2026-11-01',
  assets: { htmlHandling: 'auto-trailing-slash', notFoundHandling: '404-page' },
  workersDev: false, // only the alextrosen.dev address, attached once in Cloudflare (Workers custom domain)
  previewUrls: false,
};
const walk = async (dir) => (await readdir(dir, { recursive: true, withFileTypes: true })).filter((f) => f.isFile() && f.name !== '.DS_Store').map((f) => join(f.parentPath, f.name));

await rm(DIST, { recursive: true, force: true });
await cp(join(HERE, 'static'), DIST, { recursive: true });

// Every source file gets its content's hash in its name, so browsers never keep an old one.
const named = new Map();
const add = async (file, text) => {
  const name = relative(SRC, file), body = text ?? (await readFile(file)), ext = extname(name);
  const out = `assets/${name.slice(0, -ext.length).replaceAll('/', '-')}-${createHash('sha256').update(body).digest('hex').slice(0, 8)}${ext}`;
  await mkdir(join(DIST, 'assets'), { recursive: true });
  await writeFile(join(DIST, out), body);
  named.set(name, `/${out}`);
};
const sources = await walk(SRC);
for (const f of sources.filter((f) => !/\.(css|js)$/.test(f))) await add(f);
await add(join(SRC, 'canary.js'));
await add(join(SRC, 'home.js'), (await readFile(join(SRC, 'home.js'), 'utf8')).replace("'./canary.js'", `'.${named.get('canary.js').replace('/assets', '')}'`));
await add(join(SRC, 'site.css'), (await readFile(join(SRC, 'site.css'), 'utf8')).replace(/url\((fonts\/[^)]+)\)/g, (_, f) => `url(${named.get(f)})`));

const attr = (s) => s.replaceAll('"', '&quot;');
for (const f of await walk(join(HERE, 'pages'))) {
  const page = await readFile(f, 'utf8'), path = `/${relative(join(HERE, 'pages'), f).replace('index.html', '')}`;
  const [meta, body] = page.split('<!--HEAD-->');
  const title = /<title>(.*)<\/title>/.exec(meta)[1], about = /name="description" content="(.*)">/.exec(meta)[1];
  const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
${meta.trim()}
${path === '/404.html' ? '' : `<link rel="canonical" href="${ORIGIN}${path}">\n<meta property="og:url" content="${ORIGIN}${path}">\n`}<meta property="og:title" content="${attr(title)}">
<meta property="og:description" content="${attr(about)}">
<meta property="og:type" content="website">
<meta property="og:image" content="${ORIGIN}/share.jpg">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="It passed every test. Would you ship it? A very large yellow canary">
<meta name="twitter:card" content="summary_large_image">
<meta name="theme-color" content="#ffffff">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="stylesheet" href="site.css">
</head>
<body>
<a class="skip" href="#main">Skip to the page</a>
<header class="bar wide"><a class="brand" href="/">Spectral Canary Works</a><nav aria-label="Pages"><a href="https://alextrosen.dev/services/">Services</a><a href="/about/">About</a></nav></header>
${body.trim()}
<footer><div class="wide">© 2026 Alex T. Rosen · <a href="/how-it-works/">How it works</a> · <a href="/about/">About, privacy and terms</a> · <a href="https://alextrosen.dev/">More from Alex</a></div></footer>
</body>
</html>
`.replaceAll('__BUY__', BUY).replace(/(src|href)="((?:shots\/)?[\w-]+\.(?:jpg|js|css))"/g, (_, a, name) => { if (!named.has(name)) throw new Error(`${f} uses ${name}, which is not in src`); return `${a}="${named.get(name)}"`; });
  await mkdir(join(DIST, path === '/404.html' ? '.' : path), { recursive: true });
  await writeFile(join(DIST, relative(join(HERE, 'pages'), f)), html);
}

const files = await walk(DIST), problems = [];
for (const need of ['index.html', 'about/index.html', '404.html', '_headers', 'robots.txt', 'share.jpg', 'licenses.txt']) if (!files.includes(join(DIST, need))) problems.push(`missing ${need}`);
for (const f of files) {
  const text = await readFile(f, 'latin1');
  if (f.endsWith('.html')) for (const [, link] of text.matchAll(/(?:src|href)="(\/[^"#]*)(?:#[^"]*)?"/g)) if (!files.includes(join(DIST, link.endsWith('/') ? `${link}index.html` : link))) problems.push(`${f} points to ${link}, which is not there`);
  if (text.includes(homedir())) problems.push(`home folder path in ${f}`);
  if (/\.(pdf|zip|py|sqlite)$/.test(f)) problems.push(`not for the site: ${f}`);
}
if (problems.length) { console.error(`Not ready to deploy:\n  ${problems.join('\n  ')}`); process.exit(1); }
await rm(OUT, { recursive: true, force: true });
await mkdir(join(OUT, 'workers', 'default'), { recursive: true });
await cp(DIST, join(OUT, 'workers', 'default', 'assets'), { recursive: true });
await writeFile(join(OUT, 'config.json'), JSON.stringify({ buildContext: { isPreview: false, mode: 'production' } }) + '\n');
await writeFile(join(OUT, 'workers', 'default', 'worker.config.json'), JSON.stringify(WORKER) + '\n');
console.log(`${files.length} files ready for Worker "${WORKER.name}"`);
