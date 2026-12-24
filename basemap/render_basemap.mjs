// Render OpenFreeMap "Positron" to two PNGs matching render_map.py's Web Mercator canvas:
//   base.png   - land/water/boundaries, no labels, no roads
//   labels.png - place labels only, transparent background
//   labels.json - with the "labeljson" option, instead of both PNGs: the labels MapLibre placed
//                 (after collision checks), for render_map.py to draw itself with FreeType hinting
// Usage: node render_basemap.mjs <west> <north> <W> <H> <outdir> <zoom> <pixelRatio> [minimal] [labeljson]
//          [labelscale=X] [hide=<country name to leave unlabeled, default United States>]
//          [drop=<label layers to leave out, comma-separated>]
//   zoom may be fractional; world width in output px = 512 * 2^zoom * pixelRatio.
import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const [west, north, W, H, outdir, zoomArg, prArg, ...extra] = process.argv.slice(2);
const MINIMAL = extra.includes('minimal');       // infographic: land, water, borders, state names only
const LABEL_SCALE = +(extra.find(a => a.startsWith('labelscale='))?.split('=')[1] ?? 1);
const LABEL_JSON = extra.includes('labeljson');
// label layers to leave out, e.g. drop=label_state,label_town
const DROP = extra.find(a => a.startsWith('drop='))?.slice(5).split(',') ?? [];
const HIDE = extra.find(a => a.startsWith('hide='))?.slice(5) ?? 'United States';   // the map's own country

// Value of a zoom-dependent size expression ("interpolate" linear/exponential, "step") at zoom z.
function atZoom(v, z) {
  if (typeof v === 'number') return v;
  if (v[0] === 'step') {
    let out = v[2];
    for (let i = 3; i < v.length; i += 2) if (z >= v[i]) out = v[i + 1];
    return out;
  }
  const base = v[1][0] === 'exponential' ? v[1][1] : 1;
  const stops = v.slice(3);
  if (z <= stops[0]) return stops[1];
  for (let i = 2; i < stops.length; i += 2) {
    if (z <= stops[i]) {
      const [z0, a, z1, b] = [stops[i - 2], stops[i - 1], stops[i], stops[i + 1]];
      const t = base === 1 ? (z - z0) / (z1 - z0) : (base ** (z - z0) - 1) / (base ** (z1 - z0) - 1);
      return a + (b - a) * t;
    }
  }
  return stops[stops.length - 1];
}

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

// No label for the map's own country (e.g. "United States"): the name sits in the middle of the grid.
for (const l of style.layers.filter(l => l.id.startsWith('label_country'))) {
  l.filter = ['all', l.filter, ['!=', ['coalesce', ['get', 'name_en'], ['get', 'name']], HIDE]];
}

async function renderPass(name, keep) {
  const s = structuredClone(style);
  for (const l of s.layers) {
    const visible = keep(l);
    l.layout = { ...(l.layout || {}), visibility: visible ? 'visible' : 'none' };
    // Place the most important places first (rank 1 = biggest). Positron sets no order, so MapLibre went
    // by tile order and Bridgeport's dot could block "New York".
    if (LABELS.includes(l.id)) l.layout['symbol-sort-key'] = ['get', 'rank'];
    if (name === 'labels' && LABEL_JSON && l.type === 'symbol') {
      // Simple layout rules that the Python side can reproduce: one line, fixed size, no letter
      // spacing, regular or bold only. MapLibre still decides which labels fit and where.
      const lay = l.layout;
      lay['text-size'] = atZoom(lay['text-size'] ?? 16, ZOOM) * LABEL_SCALE;
      lay['text-max-width'] = 100;
      lay['text-letter-spacing'] = 0;
      lay['text-font'] = [(lay['text-font'] || ['Noto Sans Regular'])[0].replace('Italic', 'Regular')];
      lay['text-field'] = ['coalesce', ['get', 'name_en'], ['get', 'name']];
      if (lay['icon-image']) lay['icon-image'] = atZoom(lay['icon-image'], ZOOM) || '';
    } else if (name === 'labels' && l.type === 'symbol') {
      // bigger, crisper text for a large poster-style image
      l.paint = { ...(l.paint || {}), 'text-halo-width': 1.6 };
      // English names only, as on the detailed maps: Positron adds a second line in the local script (e.g. Hangul)
      l.layout = { ...l.layout, 'text-field': ['coalesce', ['get', 'name_en'], ['get', 'name']] };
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
      if (name === 'labels' && LABEL_JSON) {
        const found = await page.evaluate(({ lon, lat, ids }) => new Promise(res => {
          window.map.jumpTo({ center: [lon, lat] });
          window.map.once('idle', () => res(window.map.queryRenderedFeatures({ layers: ids }).map(f => ({
            layer: f.layer.id, text: f.properties.name_en || f.properties.name,
            lonlat: f.geometry.type === 'Point' ? f.geometry.coordinates : null }))));
          window.map.triggerRepaint();
        }), { lon, lat, ids: LABELS.filter(id => s.layers.some(l => l.id === id)) });
        for (const f of found) {
          if (!f.lonlat || !f.text) continue;
          const [flon, flat] = f.lonlat;
          const fs_ = Math.sin(flat * Math.PI / 180);
          const x = (flon + 180) / 360 * world - x0;
          const y = (0.5 - Math.log((1 + fs_) / (1 - fs_)) / (4 * Math.PI)) * world - y0;
          const key = `${f.layer}|${f.text}|${Math.round(x / 4)}|${Math.round(y / 4)}`;
          if (!collected.has(key)) collected.set(key, { layer: f.layer, text: f.text, x, y });
        }
        process.stdout.write('.');
        continue;
      }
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
  if (name === 'labels' && LABEL_JSON) {
    // per-layer rules in output px, so the drawing side needs nothing else from the style
    const layers = {};
    for (const l of s.layers.filter(l => LABELS.includes(l.id))) {
      const lay = l.layout;
      layers[l.id] = { size: lay['text-size'] * PR, font: lay['text-font'][0], anchor: lay['text-anchor'] || 'center',
        offset: (lay['text-offset'] || [0, 0]).map(v => v * lay['text-size'] * PR),
        icon: lay['icon-image'] ? 11 * (lay['icon-size'] ?? 1) * PR : 0,
        uppercase: lay['text-transform'] === 'uppercase', color: l.paint?.['text-color'] ?? '#000' };
    }
    const doc = { layers, labels: [...collected.values()] };
    fs.writeFileSync(path.join(outdir, 'labels.json'), JSON.stringify(doc, null, 1));
    console.log(`labels.json: ${doc.labels.length} labels`);
  }
}
const collected = new Map();

fs.mkdirSync(outdir, { recursive: true });
const MINIMAL_BASE = ['background', 'water', 'boundary_2', 'boundary_3', 'boundary_disputed'];
if (!LABEL_JSON) await renderPass('base', l => MINIMAL ? MINIMAL_BASE.includes(l.id) : !BASE_DROP.test(l.id));
await renderPass('labels', l => !DROP.includes(l.id) && (MINIMAL ? l.id === 'label_state' : LABELS.includes(l.id)));
await browser.close();
