// Render OpenFreeMap "Positron" to two PNGs matching render_map.py's Web Mercator canvas:
//   base.png   - land/water/boundaries, no labels, no roads
//   labels.png - place labels only, transparent background
// Usage: node render_basemap.mjs <west> <north> <W> <H> <outdir> <zoom> <pixelRatio>
//   zoom may be fractional; world width in output px = 512 * 2^zoom * pixelRatio.
import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const [west, north, W, H, outdir, zoomArg, prArg, ...extra] = process.argv.slice(2);
const MOTORWAYS = extra.includes('motorways');   // faint Interstates/freeways for context
const MINIMAL = extra.includes('minimal');       // infographic: land, water, borders, state names only
const LABEL_SCALE = +(extra.find(a => a.startsWith('labelscale='))?.split('=')[1] ?? 1);

// Multiply a text-size value; zoom interpolations must stay top-level, so scale their stops.
function scaleSize(v, k) {
  if (typeof v === 'number') return v * k;
  if (Array.isArray(v) && (v[0] === 'interpolate' || v[0] === 'step')) {
    const head = v[0] === 'interpolate' ? 3 : 2;
    return [...v.slice(0, head), ...v.slice(head).map((x, i) =>
      (v[0] === 'interpolate' ? i % 2 === 1 : i % 2 === 0) ? scaleSize(x, k) : x)];
  }
  return ['*', k, v];
}
const ZOOM = +(zoomArg ?? 6), PR = +(prArg ?? 2);   // pixelRatio scales labels and line widths
const CSS = 1600;                                    // chunk size in CSS px
const CHUNK = Math.round(CSS * PR);                              // device px per chunk (keeps under GL limits)

const LABELS = ['label_city', 'label_city_capital', 'label_town', 'label_state',
  'label_country_1', 'label_country_2', 'label_country_3', 'water_name_point_label'];
const BASE_DROP = /^(highway|tunnel|railway|aeroway|road_|building|airport|waterway_line_label|water_name|label_)/;

const html = `<!doctype html><html><head>
<link rel="stylesheet" href="/dist/maplibre-gl.css">
<script type="module">import * as m from '/dist/maplibre-gl.mjs'; window.maplibregl = m.default || m; window.ready = true;</script>
<style>html,body{margin:0;background:transparent}#m{width:${CSS}px;height:${CSS}px}</style>
</head><body><div id="m"></div></body></html>`;

delete process.env.WAYLAND_DISPLAY; delete process.env.DISPLAY;  // force headless GL (SwiftShader)
const browser = await chromium.launch({ args: ['--enable-unsafe-swiftshader'] });
const page = await browser.newPage({ deviceScaleFactor: PR, viewport: { width: CSS, height: CSS } });
page.on('console', m => { if (m.type() === 'error') console.error('page:', m.text()); });
const dist = path.join(here, 'node_modules/maplibre-gl/dist');
await page.route('http://local/**', route => {
  const u = new URL(route.request().url());
  if (u.pathname === '/') return route.fulfill({ body: html, contentType: 'text/html' });
  const f = path.join(dist, path.basename(u.pathname));
  const type = f.endsWith('.css') ? 'text/css' : 'text/javascript';
  return route.fulfill({ body: fs.readFileSync(f), contentType: type });
});
await page.goto('http://local/');
await page.waitForFunction(() => window.ready === true);

const style = await (await fetch('https://tiles.openfreemap.org/styles/positron')).json();
// Positron hides state/province borders below z8; show them (admin_level 4 only) at our zoom.
{
  const b3 = style.layers.find(l => l.id === 'boundary_3');
  delete b3.minzoom;
  b3.filter = ['all', ['==', ['get', 'admin_level'], 4], ['!=', ['get', 'maritime'], 1]];
  b3.paint = { 'line-color': 'hsl(0,0%,66%)', 'line-dasharray': [3, 2], 'line-width': 1.1 };
}

async function renderPass(name, keep) {
  const s = structuredClone(style);
  for (const l of s.layers) {
    const visible = keep(l);
    l.layout = { ...(l.layout || {}), visibility: visible ? 'visible' : 'none' };
    if (name === 'labels' && l.type === 'symbol') {
      // bigger, crisper text for a large poster-style image
      l.paint = { ...(l.paint || {}), 'text-halo-width': 1.6 };
      if (LABEL_SCALE !== 1 && l.layout?.['text-size'] !== undefined) {
        l.layout['text-size'] = scaleSize(l.layout['text-size'], LABEL_SCALE);
      }
    }
  }
  await page.evaluate(({ s, Z }) => new Promise(res => {
    if (window.map) window.map.remove();
    window.map = new maplibregl.Map({ container: 'm', style: s, zoom: Z, center: [0, 0], interactive: false,
      attributionControl: false, canvasContextAttributes: { preserveDrawingBuffer: true }, fadeDuration: 0 });
    window.map.once('idle', res);
  }), { s, Z: ZOOM });

  const world = 512 * 2 ** ZOOM * PR;
  const x0 = (+west + 180) / 360 * world;
  const sn = Math.sin(+north * Math.PI / 180);
  const y0 = (0.5 - Math.log((1 + sn) / (1 - sn)) / (4 * Math.PI)) * world;
  const tiles = [];
  for (let cy = 0; cy < +H; cy += CHUNK) {
    for (let cx = 0; cx < +W; cx += CHUNK) {
      const mx = x0 + cx + CHUNK / 2, my = y0 + cy + CHUNK / 2;
      const lon = mx / world * 360 - 180;
      const lat = Math.atan(Math.sinh(Math.PI * (1 - 2 * my / world))) * 180 / Math.PI;
      const data = await page.evaluate(({ lon, lat }) => new Promise(res => {
        window.map.jumpTo({ center: [lon, lat] });
        window.map.once('idle', () => res(window.map.getCanvas().toDataURL('image/png')));
        window.map.triggerRepaint();
      }), { lon, lat });
      const f = path.join(outdir, `${name}_${cx}_${cy}.png`);
      fs.writeFileSync(f, Buffer.from(data.split(',')[1], 'base64'));
      tiles.push(f);
      process.stdout.write('.');
    }
  }
  console.log(` ${name}: ${tiles.length} chunks`);
}

fs.mkdirSync(outdir, { recursive: true });
if (MOTORWAYS) {
  // one faint grey line for all motorways at every zoom (Positron's own fades out at low zoom)
  const sub = style.layers.find(l => l.id === 'highway_motorway_subtle');
  delete sub.maxzoom;
  sub.paint = { 'line-color': '#b4b4b4', 'line-width': 1.4 };
}
const MINIMAL_BASE = ['background', 'water', 'boundary_2', 'boundary_3', 'boundary_disputed'];
await renderPass('base', l => (MINIMAL ? MINIMAL_BASE.includes(l.id) : !BASE_DROP.test(l.id))
                              || (MOTORWAYS && l.id === 'highway_motorway_subtle'));
await renderPass('labels', l => MINIMAL ? l.id === 'label_state' : LABELS.includes(l.id));
await browser.close();
