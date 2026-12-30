// Low-poly models for the map. update(t) is a pure function of the seconds since the prop appeared.
// Local space: +Y up, +Z north (forward for vehicles), footprint about 1x1.
import * as THREE from 'three';

const TAU = Math.PI * 2, clamp = (x) => Math.min(1, Math.max(0, x)), ease = (x) => 1 - (1 - clamp(x)) ** 3;
const random = (seed) => () => ((seed = (seed * 48271) % 2147483647) / 2147483647);
const cache = new Map();
const once = (key, make) => { if (!cache.has(key)) cache.set(key, make()); return cache.get(key); };
const solid = (color, glow = 0) => once(`s${color}/${glow}`, () => new THREE.MeshStandardMaterial({ color, roughness: 0.65, flatShading: true, side: THREE.DoubleSide, emissive: color, emissiveIntensity: glow }));
const flat = (color, opacity = 1) => new THREE.MeshBasicMaterial({ color, transparent: true, opacity, depthWrite: false, side: THREE.DoubleSide });
const cube = new THREE.BoxGeometry(1, 1, 1);
const tube = (top, bottom, sides) => once(`t${top}/${bottom}/${sides}`, () => new THREE.CylinderGeometry(top, bottom, 1, sides));
const ball = (detail) => once(`b${detail}`, () => new THREE.IcosahedronGeometry(1, detail));

function add(parent, geometry, material, [x, y, z], [w, h, d] = [1, 1, 1], [rx, ry, rz] = [0, 0, 0]) {
  const m = new THREE.Mesh(geometry, typeof material === 'object' ? material : solid(material));
  m.position.set(x, y, z); m.scale.set(w, h, d); m.rotation.set(rx, ry, rz); parent.add(m); return m;
}
/** A box standing on height y. */
const box = (g, c, x, y, z, w, h, d, r) => add(g, cube, c, [x, y + h / 2, z], [w, h, d], r);
/** A round post or cone standing on height y. */
const post = (g, c, x, y, z, r, h, { top = 1, sides = 10, turn } = {}) => add(g, tube(top, 1, sides), c, [x, y + h / 2, z], [r, h, r], turn);
/** A beam between two points. */
function beam(g, c, a, b, r = 0.01) {
  const A = new THREE.Vector3(...a), B = new THREE.Vector3(...b), m = add(g, tube(1, 1, 5), c, A.clone().lerp(B, 0.5).toArray(), [r, A.distanceTo(B), r]);
  m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), B.sub(A).normalize()); return m;
}
/** An outline [[x, z], ...] pulled up to height h. */
function slab(g, c, outline, y, h, scale = 1) {
  const s = new THREE.Shape(outline.map(([x, z]) => new THREE.Vector2(x, -z)));
  const geo = new THREE.ExtrudeGeometry(s, { depth: h, bevelEnabled: false }); geo.rotateX(-Math.PI / 2);
  return add(g, geo, c, [0, y, 0], [scale, 1, scale]);
}
const group = (parent, x = 0, y = 0, z = 0) => { const g = new THREE.Group(); g.position.set(x, y, z); parent.add(g); return g; };

// ---------- painted textures ----------
function paint(key, size, draw) {
  return once('p' + key, () => { const c = document.createElement('canvas'); c.width = c.height = size; draw(c.getContext('2d'), size); const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t; });
}
const radial = (key, stops) => paint(key, 128, (c) => { const g = c.createRadialGradient(64, 64, 0, 64, 64, 64); stops.forEach(([at, col]) => g.addColorStop(at, col)); c.fillStyle = g; c.fillRect(0, 0, 128, 128); });
const puffTexture = (tone) => paint('puff' + tone, 128, (c) => {
  const n = random(tone + 11);
  for (let i = 0; i < 26; i++) {
    const a = n() * TAU, r = n() * 34, x = 64 + Math.cos(a) * r, y = 64 + Math.sin(a) * r, s = 14 + n() * 14, v = Math.round(tone + (64 - y) * 0.9 + (64 - x) * 0.5);
    const g = c.createRadialGradient(x, y, 0, x, y, s); g.addColorStop(0, `rgba(${v},${v},${v},.62)`); g.addColorStop(1, `rgba(${v},${v},${v},0)`); c.fillStyle = g; c.fillRect(0, 0, 128, 128);
  }
});
const fireTexture = () => radial('fire', [[0, '#fffbe0'], [0.25, '#ffd24a'], [0.55, '#ff7a1acc'], [0.8, '#d8300c55'], [1, '#d8300c00']]);
function sprite(g, map, size, { glow = false } = {}) {
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map, transparent: true, depthWrite: false, blending: glow ? THREE.AdditiveBlending : THREE.NormalBlending }));
  s.scale.setScalar(size); g.add(s); return s;
}
function shadow(g, w, d = w, x = -0.04, z = 0.04) {
  const m = add(g, once('plane', () => new THREE.PlaneGeometry(1, 1)), once('shadow', () => new THREE.MeshBasicMaterial({ map: radial('shadow', [[0, '#000a'], [0.55, '#0006'], [1, '#0000']]), transparent: true, depthWrite: false })), [x, 0.004, z], [w * 1.35, d * 1.35, 1], [-Math.PI / 2, 0, 0]);
  m.renderOrder = -1; return m;
}
const circle = (inner) => once('ring' + inner, () => new THREE.RingGeometry(inner, 1, 72));
const ground = (g, geometry, material, y = 0.012) => add(g, geometry, material, [0, y, 0], [1, 1, 1], [-Math.PI / 2, 0, 0]);
/** Smoke that keeps rising: every puff has its own age, so any t can be drawn. */
function smoke(g, { count = 9, height = 0.7, size = 0.3, tone = 120, life = 3.2, from = 0, x = 0, z = 0, drift = 0.18 } = {}) {
  const n = random(count * 31 + tone), puffs = Array.from({ length: count }, (_, i) => ({ s: sprite(g, puffTexture(tone + Math.round(n() * 3) * 14), 1), at: i / count, a: n() * TAU, r: n() * 0.09, k: 0.75 + n() * 0.5 }));
  return (t) => puffs.forEach((p) => {
    const age = (t - from) / life - p.at * 0.55, k = age < 0 ? -1 : age % 1;
    p.s.visible = k >= 0; if (k < 0) return;
    p.s.position.set(x + Math.cos(p.a) * p.r * (1 + k) + drift * k, 0.06 + height * k, z + Math.sin(p.a) * p.r + drift * 0.4 * k);
    p.s.scale.setScalar(size * p.k * (0.45 + 0.8 * k)); p.s.material.opacity = Math.min(1, k * 8) * (1 - k ** 3) * 0.95; p.s.material.rotation = p.a + t * 0.12;
  });
}
function flames(g, spots, size = 0.24) {
  const all = spots.flatMap(([x, z], i) => [0, 1, 2].map((j) => ({ s: sprite(g, fireTexture(), size, { glow: true }), x, z, o: i * 0.37 + j / 3 })));
  return (t) => all.forEach((f) => { const k = (t * 1.5 + f.o) % 1; f.s.position.set(f.x + Math.sin((t + f.o) * 7) * 0.012, 0.05 + k * size * 0.9, f.z); f.s.scale.set(size * (1 - 0.6 * k), size * 1.25 * (1 - 0.5 * k), 1); f.s.material.opacity = 0.95 * (1 - k); });
}

// ---------- vehicles ----------
const hull = (l, w) => [[-w, -l * 0.94], [w, -l * 0.94], [w * 1.08, l * 0.45], [w * 0.72, l * 0.78], [0, l], [-w * 0.72, l * 0.78], [-w * 1.08, l * 0.45]];
function wake(g, l, w) {
  const m = add(g, new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, map: paint('wake', 128, (c) => {
    c.lineCap = 'round'; for (let i = 0; i < 40; i++) { const k = i / 40; c.fillStyle = `rgba(255,255,255,${0.5 * (1 - k)})`; for (const s of [-1, 1]) { c.beginPath(); c.arc(64 + s * (10 + k * 44), 6 + k * 118, 4 + k * 7, 0, TAU); c.fill(); } c.fillStyle = `rgba(255,255,255,${0.2 * (1 - k)})`; c.fillRect(52 - k * 10, 6 + k * 118, 24 + k * 20, 4); }
  }) }), [0, 0.006, -l * 1.25], [w * 6, l * 1.6, 1], [-Math.PI / 2, 0, 0]);
  m.rotation.z = Math.PI; m.scale.y *= -1; return m;
}
function ship(g) {
  const s = group(g); shadow(s, 0.36, 1); wake(s, 0.5, 0.1);
  slab(s, 0xb3262b, hull(0.5, 0.095), 0, 0.055); slab(s, 0x23282e, hull(0.5, 0.098), 0.055, 0.035); slab(s, 0x8c3b30, hull(0.47, 0.082), 0.088, 0.006);
  for (const x of [-0.035, 0, 0.035]) box(s, 0xd8d4c8, x, 0.095, 0.08, 0.01, 0.014, 0.56);
  for (const z of [-0.12, 0.04, 0.2, 0.33]) box(s, 0xd8d4c8, 0, 0.095, z, 0.13, 0.018, 0.014);
  post(s, 0xe8e4d8, 0, 0.095, 0.12, 0.008, 0.11);
  box(s, 0xf4f3ee, 0, 0.09, -0.37, 0.15, 0.1, 0.1); box(s, 0xf4f3ee, 0, 0.19, -0.36, 0.19, 0.03, 0.05); box(s, 0x1c2a38, 0, 0.165, -0.317, 0.14, 0.018, 0.006); box(s, 0xd4322f, 0, 0.09, -0.44, 0.06, 0.17, 0.05);
  return (t) => { s.position.set(0, Math.sin(t * 1.7) * 0.006, t * 0.022); s.rotation.z = Math.sin(t * 1.3) * 0.035; };
}
function warship(g) {
  const s = group(g); shadow(s, 0.32, 1); wake(s, 0.5, 0.08);
  slab(s, 0x5d6b77, hull(0.5, 0.075), 0, 0.08); slab(s, 0x8d9ba6, hull(0.48, 0.066), 0.08, 0.008);
  box(s, 0xaeb9c1, 0, 0.088, 0.02, 0.11, 0.07, 0.3); box(s, 0xbfc9cf, 0, 0.158, 0.08, 0.09, 0.05, 0.13); box(s, 0x1c2a38, 0, 0.178, 0.147, 0.075, 0.016, 0.006);
  post(s, 0x6f7c87, 0, 0.2, 0.04, 0.022, 0.17, { top: 0.25, sides: 4 }); box(s, 0xdfe5e8, 0, 0.3, 0.04, 0.09, 0.008, 0.01); box(s, 0x59646e, 0, 0.158, -0.07, 0.05, 0.07, 0.07);
  post(s, 0x76838d, 0, 0.088, 0.29, 0.03, 0.035); beam(s, 0x3a444c, [0, 0.115, 0.31], [0, 0.135, 0.41], 0.007);
  const pad = ground(s, circle(0.86), flat(0xffffff, 0.9), 0.091); pad.position.z = -0.32; pad.scale.setScalar(0.045);
  return (t) => { s.position.set(0, Math.sin(t * 1.5) * 0.005, t * 0.03); s.rotation.z = Math.sin(t * 1.2) * 0.03; };
}
function mine(g, { count = 7, seed = 1 }) {
  const n = random(seed + 5), all = [];
  for (let i = 0; i < count; i++) {
    const a = (i / count) * TAU + n(), r = 0.16 + 0.3 * n(), m = group(g, Math.cos(a) * r, 0.05, Math.sin(a) * r); shadow(m, 0.15).position.y = -0.045;
    add(m, ball(1), 0x20242a, [0, 0, 0], [0.05, 0.05, 0.05]); add(m, tube(1, 1, 12), 0xc8312f, [0, 0, 0], [0.052, 0.012, 0.052]);
    for (let k = 0; k < 11; k++) { const y = 1 - (k / 10) * 1.6, q = Math.sqrt(Math.max(0, 1 - y * y)), b = k * 2.4; beam(m, 0xd0372f, [Math.cos(b) * q * 0.045, y * 0.045, Math.sin(b) * q * 0.045], [Math.cos(b) * q * 0.078, y * 0.078, Math.sin(b) * q * 0.078], 0.007); }
    all.push([m, n() * TAU]);
  }
  return (t) => all.forEach(([m, a]) => { m.position.y = 0.045 + Math.sin(t * 2 + a) * 0.012; m.rotation.set(Math.sin(t + a) * 0.2, a + t * 0.2, 0); });
}
function fighter(parent) {
  const j = group(parent), c = 0xb9c3cb;
  add(j, tube(0.55, 1, 8), c, [0, 0, -0.01], [0.022, 0.22, 0.018], [Math.PI / 2, 0, 0]); add(j, tube(0, 0.55, 8), 0x7d8993, [0, 0, 0.145], [0.022, 0.09, 0.018], [Math.PI / 2, 0, 0]);
  slab(j, 0xa3aeb7, [[-0.018, 0.07], [0.018, 0.07], [0.135, -0.06], [0.135, -0.09], [0.018, -0.08], [-0.018, -0.08], [-0.135, -0.09], [-0.135, -0.06]], -0.004, 0.008);
  slab(j, 0x929ea8, [[0.01, -0.085], [0.065, -0.135], [0.065, -0.15], [-0.065, -0.15], [-0.065, -0.135], [-0.01, -0.085]], -0.003, 0.006);
  for (const x of [-0.024, 0.024]) add(j, cube, 0x75828d, [x, 0.03, -0.105], [0.005, 0.05, 0.045], [-0.35, 0, x * -8]);
  add(j, ball(1), 0x26415c, [0, 0.017, 0.065], [0.011, 0.012, 0.032]);
  j.userData.burn = sprite(j, fireTexture(), 0.05, { glow: true }); j.userData.burn.position.z = -0.145; return j;
}
function jet(g, { count = 3 }) {
  const f = group(g), all = Array.from({ length: count }, (_, i) => { const row = Math.ceil(i / 2), side = i % 2 ? 1 : -1, x = side * row * 0.27, z = 0.12 - row * 0.22, j = fighter(f); j.scale.setScalar(1.25); const s = shadow(f, 0.24, 0.24); return [j, s, x, z, i]; });
  return (t) => { f.position.z = -0.35 + 0.8 * ease(t / 3.5); all.forEach(([j, s, x, z, i]) => { const y = 0.3 + Math.sin(t * 1.6 + i) * 0.015; j.position.set(x, y, z); j.rotation.z = Math.sin(t * 1.1 + i) * 0.12; s.position.set(x - 0.1, 0.006, z + 0.1); j.userData.burn.scale.setScalar(0.07 + 0.02 * Math.sin(t * 40 + i)); }); };
}
function drone(g, { count = 9, seed = 1 }) {
  const n = random(seed + 17), f = group(g), all = [];
  for (let i = 0; i < count; i++) {
    const d = group(f), x = ((i % 3) - 1) * 0.3 + (n() - 0.5) * 0.12, z = (Math.floor(i / 3) - 1) * 0.27 + (n() - 0.5) * 0.12, y = 0.17 + n() * 0.16;
    slab(d, 0xd5d8d2, [[0, 0.11], [0.1, -0.06], [0.1, -0.08], [-0.1, -0.08], [-0.1, -0.06]], 0, 0.009); add(d, tube(0.5, 1, 7), 0x8f958f, [0, 0.008, 0.005], [0.016, 0.2, 0.016], [Math.PI / 2, 0, 0]);
    for (const w of [-0.098, 0.098]) add(d, cube, 0x767d78, [w, 0.012, -0.07], [0.005, 0.04, 0.03]);
    const p = add(d, circle(0.55), flat(0x222222, 0.35), [0, 0.01, -0.1], [0.03, 0.03, 1]);
    all.push([d, shadow(f, 0.15), x, y, z, n() * TAU, p]);
  }
  return (t) => { f.position.z = -0.22 + 0.42 * (1 - Math.exp(-t * 0.5)); all.forEach(([d, s, x, y, z, a]) => { const w = Math.sin(t * 1.4 + a) * 0.018; d.position.set(x + w, y + Math.cos(t * 1.9 + a) * 0.014, z); d.rotation.z = -w * 5; s.position.set(x - 0.06, 0.006, z + 0.06); }); };
}
function missile(g, { count = 4 }) {
  const all = Array.from({ length: count }, (_, i) => {
    const x = (i - (count - 1) / 2) * 0.24, base = group(g, x, 0, -0.1); shadow(base, 0.2); box(base, 0x4c5a3a, 0, 0, 0, 0.12, 0.05, 0.17); box(base, 0x39452c, 0, 0.05, -0.06, 0.09, 0.03, 0.05);
    const m = group(g); post(m, 0xf2f2ee, 0, 0, 0, 0.022, 0.26); post(m, 0xd8322f, 0, 0.26, 0, 0.022, 0.07, { top: 0 }); post(m, 0x2a2f36, 0, 0.17, 0, 0.0225, 0.018);
    for (let k = 0; k < 4; k++) box(m, 0x5b6670, Math.cos((k * TAU) / 4) * 0.028, 0, Math.sin((k * TAU) / 4) * 0.028, 0.03, 0.05, 0.03, [0, 0.78, 0]);
    const fire = sprite(m, fireTexture(), 0.13, { glow: true }); fire.position.y = -0.04;
    const puffs = Array.from({ length: 12 }, () => sprite(g, puffTexture(190), 0.1)); return { m, fire, puffs, x, at: 0.6 + i * 0.28 };
  });
  const path = (k) => [0.05 + 1.15 * k - 0.42 * k * k, -0.1 + 0.95 * k * k];
  return (t) => all.forEach(({ m, fire, puffs, x, at }) => {
    const k = Math.max(0, (t - at) / 1.7) ** 1.35, [y, z] = path(k); m.visible = k < 1.15; m.position.set(x, y, z); m.rotation.x = Math.atan2(1.9 * k, 1.15 - 0.84 * k); fire.visible = k > 0;
    puffs.forEach((p, i) => { const q = (i / 12) * 1.1, age = k - q; p.visible = age > 0; const [py, pz] = path(q); p.position.set(x, py, pz); p.scale.setScalar(0.07 + 0.09 * clamp(age)); p.material.opacity = 0.7 * clamp(1 - age * 0.75); });
  });
}
function tank(g, { count = 3 }) {
  const all = Array.from({ length: count }, (_, i) => {
    const v = group(g, (i - (count - 1) / 2) * 0.32, 0, i % 2 ? 0.12 : -0.08); shadow(v, 0.28, 0.36);
    for (const x of [-0.08, 0.08]) { box(v, 0x23271f, x, 0, 0, 0.045, 0.055, 0.32); for (let k = 0; k < 5; k++) add(v, tube(1, 1, 8), 0x565e45, [x * 1.3, 0.027, -0.12 + k * 0.06], [0.022, 0.006, 0.022], [0, 0, Math.PI / 2]); }
    box(v, 0x75803f, 0, 0.045, 0, 0.17, 0.045, 0.3); box(v, 0x87934b, 0, 0.09, -0.02, 0.13, 0.05, 0.15); post(v, 0x66703a, 0.03, 0.14, -0.04, 0.025, 0.015); beam(v, 0x5a6433, [0, 0.115, 0.05], [0, 0.125, 0.27], 0.011);
    const f = sprite(v, fireTexture(), 0.14, { glow: true }); f.position.set(0, 0.127, 0.31); return [v, f, v.position.z, i];
  });
  return (t) => all.forEach(([v, f, z, i]) => { v.position.z = z + 0.12 * ease(t / 4); const k = (t + 0.4 + i * 0.7) % 2.1; f.visible = t > 0.5 && k < 0.12; });
}

// ---------- people ----------
const SKIN = [0x8d5a3a, 0xc58c62, 0x5e3b26, 0xe0ac86], CLOTHES = [0xd8483e, 0x2f6fb5, 0xe9b43c, 0xf0ede4, 0x3f8f5b, 0x8a4f9e, 0x36404c];
function person(g, x, z, { shirt, skin, legs = 0x2b3038, soldier = false }) {
  const p = group(g, x, 0, z), l = [-0.011, 0.011].map((d) => box(p, legs, d, 0, 0, 0.016, 0.05, 0.02));
  box(p, shirt, 0, 0.048, 0, 0.048, 0.055, 0.028); add(p, ball(1), skin, [0, 0.122, 0], [0.018, 0.02, 0.018]);
  if (soldier) { add(p, ball(1), 0x46502c, [0, 0.13, 0], [0.023, 0.017, 0.025]); beam(p, 0x191c1f, [0.03, 0.06, -0.02], [-0.02, 0.09, 0.045], 0.005); }
  return { p, l, x, z };
}
function people(g, { count, seed = 1 }, soldier) {
  const n = random(seed + 23), f = group(g), all = []; count ??= soldier ? 8 : 26; const dark = shadow(f, 0.95, 0.65); dark.material = dark.material.clone(); dark.material.opacity = 0.45;
  for (let i = 0; i < count; i++) {
    const x = soldier ? ((i % 4) - 1.5) * 0.17 : (n() - 0.5) * 0.8, z = soldier ? (Math.floor(i / 4) - 0.5) * 0.24 : (n() - 0.5) * 0.5;
    const q = person(f, x, z, soldier ? { shirt: 0x6d7a41, legs: 0x4c562f, skin: 0xb9855d, soldier } : { shirt: CLOTHES[Math.floor(n() * 7)], skin: SKIN[Math.floor(n() * 4)] });
    if (!soldier && i % 4 === 0) box(q.p, 0x9b6b3f, 0.036, 0.03, 0, 0.022, 0.032, 0.03);
    q.p.scale.setScalar(soldier ? 1.9 : 1.55 + n() * 0.35); q.a = soldier ? (i % 2) * Math.PI : n() * TAU; all.push(q);
  }
  return (t) => { f.position.z = 0.05 * t * Math.exp(-t * 0.12); all.forEach(({ p, l, a }) => { const s = Math.sin(t * 7 + a); p.position.y = Math.abs(s) * 0.006; l[0].position.z = s * 0.011; l[1].position.z = -s * 0.011; }); };
}

// ---------- events ----------
function explosion(g, { seed = 1 }) {
  const n = random(seed + 3), flash = sprite(g, radial('flash', [[0, '#ffffff'], [0.4, '#fff1b8cc'], [1, '#ff9a2e00']]), 1, { glow: true }); flash.position.y = 0.12;
  const wave = ground(g, circle(0.95), flat(0xffffff)), scorch = ground(g, once('disc', () => new THREE.CircleGeometry(1, 40)), new THREE.MeshBasicMaterial({ map: radial('scorch', [[0, '#120a05dd'], [0.6, '#120a0588'], [1, '#120a0500']]), transparent: true, depthWrite: false }), 0.008);
  const balls = Array.from({ length: 9 }, () => ({ s: sprite(g, fireTexture(), 0.3), a: n() * TAU, r: n() * 0.16, y: n() * 0.2, k: 0.7 + n() * 0.6 }));
  const rise = smoke(g, { count: 13, height: 0.75, size: 0.36, tone: 88, from: 0.22, life: 4 }), burn = flames(g, [[-0.08, -0.02], [0.07, 0.03], [0, -0.07]], 0.15);
  const bits = Array.from({ length: 14 }, () => ({ m: add(g, cube, 0x3a3029, [0, 0, 0], [0.014, 0.014, 0.014]), a: n() * TAU, v: 0.25 + n() * 0.35, u: 0.9 + n() * 0.8 }));
  return (t) => {
    flash.material.opacity = clamp(1 - t / 0.28); flash.scale.setScalar(0.35 + 0.75 * ease(t / 0.2));
    wave.scale.setScalar(0.05 + 0.55 * ease(t / 0.9)); wave.material.opacity = 0.9 * clamp(1 - t / 0.9); scorch.scale.setScalar(0.24 * ease(t / 0.4));
    for (const b of balls) { const k = ease(t / 0.35); b.s.visible = t < 1.1; b.s.position.set(Math.cos(b.a) * b.r * k, 0.08 + b.y * k + t * 0.09, Math.sin(b.a) * b.r * k); b.s.scale.setScalar(0.3 * b.k * (0.3 + 0.9 * k)); b.s.material.opacity = clamp(1.25 - t / 0.85); }
    for (const b of bits) { const y = 0.05 + b.u * t - 1.9 * t * t; b.m.visible = y > 0; b.m.position.set(Math.cos(b.a) * b.v * t, y, Math.sin(b.a) * b.v * t); b.m.rotation.set(t * 9, t * 7, 0); }
    rise(t); burn(t);
  };
}
function fire(g) {
  shadow(g, 0.6); for (const [x, z, r] of [[-0.12, 0, 0.3], [0.1, 0.06, -0.4], [0, -0.09, 0.1]]) box(g, 0x2a211b, x, 0, z, 0.2, 0.06, 0.07, [0, r, 0]);
  const a = flames(g, [[-0.17, 0], [-0.06, 0.05], [0.05, -0.05], [0.15, 0.04], [0, 0.1]], 0.27), b = smoke(g, { count: 12, height: 0.85, size: 0.34, tone: 80, life: 3.4 }); return (t) => { b(t + 1.5); a(t); };
}
function storm(g) {
  const m = ground(g, once('plane', () => new THREE.PlaneGeometry(1, 1)), new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false, map: paint('storm', 512, (c) => {
    const n = random(9); c.translate(256, 256);
    for (let arm = 0; arm < 5; arm++) for (let i = 0; i < 420; i++) { const k = i / 420, r = 26 + 215 * k ** 0.85, a = (arm * TAU) / 5 - Math.log(1 + k * 14) * 1.75 + (n() - 0.5) * (0.35 + k * 0.4), x = Math.cos(a) * r, y = Math.sin(a) * r, s = 9 + 20 * (1 - k * 0.6) * n(); const q = c.createRadialGradient(x, y, 0, x, y, s); q.addColorStop(0, `rgba(255,255,255,${0.36 * (1 - k * 0.75)})`); q.addColorStop(1, 'rgba(255,255,255,0)'); c.fillStyle = q; c.fillRect(x - s, y - s, 2 * s, 2 * s); }
    c.globalCompositeOperation = 'destination-out'; const e = c.createRadialGradient(0, 0, 8, 0, 0, 30); e.addColorStop(0, '#000'); e.addColorStop(1, '#0000'); c.fillStyle = e; c.fillRect(-40, -40, 80, 80);
  }) }), 0.09); m.scale.setScalar(1.9); const s = shadow(g, 1.1); s.material = s.material.clone(); s.material.opacity = 0.6;
  return (t) => { m.rotation.z = t * 0.55; };
}
function rings(g, color, count = 3) {
  const all = Array.from({ length: count }, () => [ground(g, circle(0.95), flat(color)), ground(g, circle(0.72), flat(color))]), dot = ground(g, once('disc', () => new THREE.CircleGeometry(1, 40)), flat(color, 0.9), 0.014); dot.scale.setScalar(0.035);
  return (t) => all.forEach(([a, b], i) => { const k = (t / 1.8 + i / count) % 1, on = t / 1.8 + i / count >= (i ? 1 : 0) || i === 0; for (const [m, o] of [[a, 0.95], [b, 0.2]]) { m.visible = on; m.scale.setScalar(0.06 + 0.44 * k); m.material.opacity = o * (1 - k); } });
}
function quake(g) {
  const n = random(8), m = flat(0x140c08, 0.85);
  for (let i = 0; i < 7; i++) { let a = (i / 7) * TAU, x = 0, z = 0; for (let k = 0; k < 5; k++) { a += (n() - 0.5) * 1.2; const u = x + Math.cos(a) * 0.075, v = z + Math.sin(a) * 0.075; const s = add(g, cube, m, [(x + u) / 2, 0.01, (z + v) / 2], [0.085, 0.003, 0.02 * (1 - k / 6)]); s.rotation.y = -a; x = u; z = v; } }
  return rings(g, 0xff2a2a);
}
function virus(g) {
  shadow(g, 0.5); const v = group(g, 0, 0.36, 0), halo = sprite(g, radial('halo', [[0, '#ff3b3baa'], [1, '#ff3b3b00']]), 0.95, { glow: true }); halo.position.y = 0.36; add(v, ball(2), 0xd22f38, [0, 0, 0], [0.2, 0.2, 0.2]);
  for (let i = 0; i < 34; i++) { const y = 1 - (2 * (i + 0.5)) / 34, q = Math.sqrt(1 - y * y), a = i * 2.39996, d = [Math.cos(a) * q, y, Math.sin(a) * q]; beam(v, 0xf07a6a, d.map((k) => k * 0.19), d.map((k) => k * 0.27), 0.01); add(v, ball(1), 0xffb09a, d.map((k) => k * 0.28), [0.026, 0.026, 0.026]); }
  return (t) => { v.rotation.set(t * 0.25, t * 0.45, 0); v.scale.setScalar(1 + 0.05 * Math.sin(t * 3)); halo.material.opacity = 0.6 + 0.25 * Math.sin(t * 3); };
}
function flood(g) {
  shadow(g, 0.95); const n = random(4);
  for (let i = 0; i < 8; i++) { const h = group(g, ((i % 4) - 1.5) * 0.22 + (n() - 0.5) * 0.05, -0.05, i < 4 ? 0.13 : -0.14); h.rotation.y = (n() - 0.5) * 0.5; box(h, 0xf0e6d2, 0, 0, 0, 0.12, 0.14, 0.1); add(h, tube(0, 1, 4), [0xb5452f, 0x8c4a35][i % 2], [0, 0.175, 0], [0.1, 0.075, 0.09], [0, Math.PI / 4, 0]); }
  const w = [0, 1, 2].map((i) => { const m = ground(g, once('disc', () => new THREE.CircleGeometry(1, 40)), flat([0x2b6f9e, 0x5b9cc4, 0x9cc7dd][i], [0.8, 0.35, 0.25][i]), 0.05 + i * 0.012); return m; });
  return (t) => w.forEach((m, i) => { m.scale.set(0.56 - i * 0.06 + 0.02 * Math.sin(t * 1.6 + i), 0.4 - i * 0.05 + 0.02 * Math.cos(t * 1.9 + i * 2), 1); m.position.y = 0.045 + i * 0.012 + 0.012 * Math.sin(t * 1.3 + i); });
}

// ---------- buildings ----------
const windows = (tone) => once('w' + tone, () => new THREE.MeshStandardMaterial({ roughness: 0.6, map: paint('win' + tone, 128, (c) => { const n = random(tone + 2); c.fillStyle = ['#8fa3b5', '#c9c2b4', '#6f8294', '#dcd8cf'][tone]; c.fillRect(0, 0, 128, 128); for (let x = 0; x < 6; x++) for (let y = 0; y < 10; y++) { c.fillStyle = n() > 0.65 ? '#ffe39a' : '#24384a'; c.fillRect(5 + x * 21, 5 + y * 12.4, 13, 7); } }) }));
function city(g, { seed = 1 }) {
  const n = random(seed + 41); shadow(g, 0.95);
  for (let x = -2; x <= 2; x++) for (let z = -1; z <= 1; z++) { const near = 1 - Math.hypot(x / 3, z / 2.4), h = 0.12 + near * 0.4 * (0.4 + n() * 0.8), w = 0.11 + n() * 0.04, px = x * 0.18 + (n() - 0.5) * 0.03, pz = z * 0.2 + (n() - 0.5) * 0.03; box(g, windows(Math.floor(n() * 4)), px, 0, pz, w, h, w); box(g, 0x59646e, px, h, pz, w * 0.55, 0.018, w * 0.5); if (h > 0.42) beam(g, 0xe8e8e8, [px, h, pz], [px, h + 0.12, pz], 0.004); }
  return () => {};
}
function pylon(g, x, z, h) { for (const [a, b] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) beam(g, 0xc6ced4, [x + a * 0.05, 0, z + b * 0.05], [x + a * 0.012, h, z + b * 0.012], 0.007); for (const y of [0.72, 0.88]) beam(g, 0xc6ced4, [x, h * y, z - 0.1], [x, h * y, z + 0.1], 0.007); }
function powerplant(g) {
  shadow(g, 1); box(g, 0x8d9196, 0, 0, 0, 0.85, 0.025, 0.6); pylon(g, -0.33, 0.1, 0.55); pylon(g, 0.33, 0.1, 0.55);
  for (const y of [0.396, 0.484]) for (const z of [0, 0.2]) beam(g, 0x1b1f24, [-0.33, y, z], [0.33, y, z], 0.004);
  for (const x of [-0.17, 0, 0.17]) { box(g, 0x5d6a74, x, 0.025, -0.12, 0.11, 0.13, 0.15); for (let k = 0; k < 4; k++) box(g, 0x46525c, x - 0.045 + k * 0.03, 0.03, -0.205, 0.012, 0.11, 0.02); for (const d of [-0.03, 0.03]) post(g, 0xe9ddc9, x + d, 0.155, -0.12, 0.011, 0.07); }
  const s = [0, 1, 2].map((i) => { const q = sprite(g, radial('spark', [[0, '#ffffff'], [0.2, '#bfe4ffdd'], [1, '#3b8cff00']]), 0.3, { glow: true }); q.position.set([-0.14, 0.02, 0.18][i], 0.24, -0.12); return q; });
  return (t) => s.forEach((q, i) => { const k = Math.sin(t * 31 + i * 5) * Math.sin(t * 13 + i * 2); q.visible = k > 0; q.scale.setScalar(0.18 + 0.25 * k); });
}
function oilrig(g) {
  shadow(g, 0.7); for (const x of [-0.2, 0.2]) for (const z of [-0.16, 0.16]) post(g, 0xf0b428, x, 0, z, 0.03, 0.2); box(g, 0xd9a11e, 0, 0.2, 0, 0.56, 0.05, 0.46); box(g, 0xe9ecee, -0.17, 0.25, -0.08, 0.16, 0.12, 0.2); box(g, 0xc23a30, 0.18, 0.25, -0.12, 0.14, 0.08, 0.14);
  const p = (y, k) => 0.09 * (1 - (y - 0.25) / 0.55) + 0.015 * k; for (const [a, b] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) { beam(g, 0xd23b30, [a * 0.09 + 0.03, 0.25, b * 0.09 + 0.06], [a * 0.015 + 0.03, 0.8, b * 0.015 + 0.06], 0.008); for (let y = 0.33; y < 0.75; y += 0.13) beam(g, 0xf2f2f2, [a * p(y, 1) + 0.03, y, b * p(y, 1) + 0.06], [(b === a ? -a : a) * p(y, 1) + 0.03, y + 0.06, (b === a ? b : -b) * p(y, 1) + 0.06], 0.005); }
  beam(g, 0xbfc6cb, [0.25, 0.25, 0.1], [0.42, 0.5, 0.14], 0.01); const f = flames(g, [[0, 0]], 0.17); const h = group(g, 0.42, 0.5, 0.14); g.children.slice(-4, -1).forEach((s) => h.add(s)); return f;
}
function port(g) {
  shadow(g, 1); box(g, 0x9aa0a4, 0, 0, 0.05, 0.95, 0.03, 0.5); const n = random(12), col = [0xc8382f, 0x2768ad, 0xe6a52c, 0x2f8a5a, 0xe8e4da];
  for (let x = 0; x < 6; x++) for (let z = 0; z < 3; z++) for (let y = 0; y < 1 + Math.floor(n() * 3); y++) box(g, col[Math.floor(n() * 5)], -0.36 + x * 0.145, 0.03 + y * 0.05, 0.08 + z * 0.075, 0.13, 0.047, 0.062);
  const cranes = [-0.25, 0.22].map((x) => { const c = group(g, x, 0.03, -0.1); for (const a of [-0.07, 0.07]) for (const b of [-0.06, 0.08]) box(c, 0xe2582a, a, 0, b, 0.018, 0.34, 0.018); box(c, 0xe2582a, 0, 0.33, 0, 0.17, 0.02, 0.17); beam(c, 0xe2582a, [0, 0.37, 0.2], [0, 0.37, -0.36], 0.014); beam(c, 0xf3d9cc, [0, 0.47, 0.02], [0, 0.375, -0.34], 0.005); beam(c, 0xe2582a, [0, 0.34, 0.02], [0, 0.48, 0.02], 0.012); const load = group(c); beam(load, 0x222222, [0, 0.37, 0], [0, 0.24, 0], 0.003); box(load, 0x2768ad, 0, 0.2, 0, 0.11, 0.045, 0.055); return load; });
  const s = group(g, 0, 0, -0.34); s.scale.setScalar(0.72); s.rotation.y = Math.PI / 2; slab(s, 0x27323c, hull(0.5, 0.09), 0, 0.08); for (let k = 0; k < 7; k++) box(s, col[k % 5], 0, 0.08, -0.22 + k * 0.09, 0.15, 0.05 + (k % 2) * 0.05, 0.08); box(s, 0xf4f3ee, 0, 0.08, -0.38, 0.14, 0.17, 0.07);
  return (t) => cranes.forEach((l, i) => { l.position.z = -0.12 + 0.13 * Math.sin(t * 0.9 + i * 2); });
}
const flag = (g, x, y, z, h, c) => { beam(g, 0xe8e8e8, [x, y, z], [x, y + h, z], 0.006); const f = add(g, once('cloth', () => new THREE.PlaneGeometry(1, 1, 8, 1)), c, [x + 0.055, y + h - 0.035, z], [0.11, 0.065, 1]); return f; };
function parliament(g) {
  shadow(g, 1); for (let i = 0; i < 3; i++) box(g, 0xd9d5ca, 0, i * 0.018, -0.02 + i * 0.012, 0.98 - i * 0.03, 0.018, 0.5 - i * 0.04); box(g, 0xf3efe4, 0, 0.054, 0.04, 0.88, 0.17, 0.3); box(g, 0xe0dacb, 0, 0.224, 0.04, 0.92, 0.022, 0.34);
  for (let k = 0; k < 14; k++) if (Math.abs(k - 6.5) > 2.6) box(g, 0x3c5064, -0.4 + k * 0.0615, 0.09, -0.113, 0.026, 0.09, 0.004);
  for (let k = 0; k < 6; k++) post(g, 0xfffcf2, -0.13 + k * 0.052, 0.054, -0.16, 0.012, 0.165); box(g, 0xf3efe4, 0, 0.219, -0.14, 0.33, 0.02, 0.1); add(g, tube(1, 1, 3), 0xfffaf0, [0, 0.262, -0.14], [0.11, 0.1, 0.035], [Math.PI / 2, Math.PI, 0]).scale.set(0.19, 0.1, 0.05);
  post(g, 0xf3efe4, 0, 0.246, 0.05, 0.13, 0.08, { sides: 20 }); add(g, once('dome', () => new THREE.SphereGeometry(1, 20, 10, 0, TAU, 0, Math.PI / 2)), 0x7fae9b, [0, 0.326, 0.05], [0.13, 0.14, 0.13]); post(g, 0xf3efe4, 0, 0.455, 0.05, 0.025, 0.05); post(g, 0x7fae9b, 0, 0.505, 0.05, 0.028, 0.04, { top: 0 });
  const f = flag(g, 0, 0.54, 0.05, 0.15, 0xd8322f); return (t) => { f.rotation.y = 0.35 * Math.sin(t * 4); };
}
function courthouse(g) {
  shadow(g, 0.85); for (let i = 0; i < 4; i++) box(g, 0xd6d1c4, 0, i * 0.02, i * 0.015, 0.8 - i * 0.04, 0.02, 0.6 - i * 0.05); box(g, 0xcfc8b8, 0, 0.08, 0.08, 0.56, 0.26, 0.3); for (let k = 0; k < 6; k++) { post(g, 0xfbf7ec, -0.25 + k * 0.1, 0.08, -0.13, 0.022, 0.25); box(g, 0xe9e3d5, -0.25 + k * 0.1, 0.32, -0.13, 0.055, 0.015, 0.055); }
  box(g, 0xf3eee1, 0, 0.335, 0, 0.66, 0.035, 0.46); const s = new THREE.Shape([new THREE.Vector2(-0.34, 0), new THREE.Vector2(0.34, 0), new THREE.Vector2(0, 0.14)]), geo = new THREE.ExtrudeGeometry(s, { depth: 0.46, bevelEnabled: false }); add(g, geo, 0xe6dfcf, [0, 0.37, -0.23]);
  const q = group(g, 0, 0.08, -0.33); beam(q, 0xf2b92f, [0, 0, 0], [0, 0.3, 0], 0.012); const arm = group(q, 0, 0.28, 0); beam(arm, 0xf2b92f, [-0.13, 0, 0], [0.13, 0, 0], 0.009); const pans = [-0.13, 0.13].map((x) => { const p = group(q); post(p, 0xf2b92f, 0, -0.13, 0, 0.055, 0.02, { top: 1.1 }); for (const d of [-0.04, 0.04]) beam(p, 0xf2b92f, [d, -0.11, 0], [0, 0, 0], 0.003); return [p, x]; });
  return (t) => { const a = 0.16 * Math.sin(t * 1.5); arm.rotation.z = a; pans.forEach(([p, x]) => p.position.set(x * Math.cos(a), 0.28 + x * Math.sin(a), 0)); };
}
function rocket(g) {
  shadow(g, 0.45); box(g, 0x8d9196, 0, 0, 0, 0.36, 0.03, 0.36); const tower = group(g, 0.14, 0.03, 0.05); for (const a of [-0.03, 0.03]) for (const b of [-0.03, 0.03]) beam(tower, 0xc4472f, [a, 0, b], [a, 0.55, b], 0.006); for (let y = 0.05; y < 0.55; y += 0.1) box(tower, 0xc4472f, 0, y, 0, 0.07, 0.007, 0.07);
  const r = group(g); post(r, 0xf6f5f0, 0, 0, 0, 0.05, 0.42, { sides: 14 }); post(r, 0xf6f5f0, 0, 0.42, 0, 0.05, 0.14, { top: 0, sides: 14 }); for (const y of [0.12, 0.3]) post(r, 0x20262d, 0, y, 0, 0.0508, 0.025, { sides: 14 }); for (const x of [-0.068, 0.068]) { post(r, 0xe8e6df, x, 0, 0, 0.024, 0.26); post(r, 0xd0392f, x, 0.26, 0, 0.024, 0.06, { top: 0 }); }
  const f = [0, 1, 2].map((i) => { const s = sprite(r, fireTexture(), 0.2, { glow: true }); s.position.y = -0.05 - i * 0.07; return s; }), a = smoke(g, { count: 14, height: 0.22, size: 0.4, tone: 200, life: 2.6, drift: 0.05 });
  return (t) => { r.position.y = 0.04 + 0.85 * clamp(t / 4) ** 2; f.forEach((s, i) => s.scale.setScalar((0.2 - i * 0.045) * (1 + 0.15 * Math.sin(t * 37 + i * 2)))); a(t + 1); };
}
function satellite(g) {
  shadow(g, 0.7, 0.3); const s = group(g, 0, 0.4, 0), panel = once('panel', () => new THREE.MeshStandardMaterial({ side: THREE.DoubleSide, roughness: 0.4, map: paint('cells', 128, (c) => { c.fillStyle = '#1f3f94'; c.fillRect(0, 0, 128, 128); c.strokeStyle = '#a9c0f2'; c.lineWidth = 3; for (let i = 0; i <= 4; i++) { c.strokeRect(i * 32, 0, 32, 128); c.strokeRect(0, i * 32, 128, 32); } }) }));
  box(s, 0xe0aa35, 0, -0.08, 0, 0.14, 0.16, 0.14); box(s, 0xe9ecee, 0, 0.08, 0, 0.1, 0.03, 0.1); for (const x of [-1, 1]) { beam(s, 0xd0d5d9, [x * 0.07, 0, 0], [x * 0.15, 0, 0], 0.008); for (const k of [0, 1]) box(s, panel, x * (0.23 + k * 0.17), -0.005, 0, 0.155, 0.01, 0.19); }
  add(s, once('dish', () => new THREE.SphereGeometry(1, 16, 6, 0, TAU, 0, 1)), 0xf3f4f5, [0, -0.02, -0.16], [0.09, 0.09, 0.09], [Math.PI / 2 + 0.4, 0, 0]); beam(s, 0xdddddd, [0, 0, -0.07], [0, -0.02, -0.17], 0.006);
  return (t) => { s.position.y = 0.4 + 0.02 * Math.sin(t * 1.2); s.rotation.set(-0.45, 0.3 + 0.18 * Math.sin(t * 0.5), 0.12); };
}
function summit(g) {
  shadow(g, 0.85); post(g, 0xd9c7a4, 0, 0, 0, 0.46, 0.012, { sides: 32 }); post(g, 0x5a3520, 0, 0.012, 0, 0.07, 0.11); post(g, 0x9c5f33, 0, 0.12, 0, 0.29, 0.03, { sides: 32 }); post(g, 0xc58a55, 0, 0.15, 0, 0.2, 0.004, { sides: 32 });
  for (let i = 0; i < 8; i++) { const a = (i / 8) * TAU + 0.39, c = group(g, Math.cos(a) * 0.38, 0, Math.sin(a) * 0.38); c.rotation.y = -a; box(c, 0x23405f, 0, 0.05, 0, 0.08, 0.02, 0.09); box(c, 0x2d527a, 0.04, 0.05, 0, 0.015, 0.13, 0.09); box(c, 0x222222, 0, 0, 0, 0.02, 0.05, 0.02); box(g, 0xffffff, Math.cos(a) * 0.235, 0.152, Math.sin(a) * 0.235, 0.05, 0.003, 0.04, [0, -a, 0]); }
  const f = [flag(g, -0.12, 0, 0.44, 0.42, 0xd8322f), flag(g, 0.06, 0, 0.44, 0.42, 0x2768c0)]; return (t) => f.forEach((x, i) => { x.rotation.y = 0.25 * Math.sin(t * 2.5 + i); });
}
function money(g) {
  shadow(g, 0.75); const stacks = [[-0.2, 0.08, 5], [0.02, 0.1, 8], [-0.1, -0.1, 3]].map(([x, z, k]) => { const s = group(g, x, 0, z); s.rotation.y = x; for (let i = 0; i < k; i++) { box(s, i % 2 ? 0x4d9a62 : 0x5fb077, 0, i * 0.036, 0, 0.2, 0.033, 0.1); box(s, 0xf4efdc, 0, i * 0.036 - 0.0005, 0, 0.045, 0.0345, 0.102); } return s; });
  const coins = [[0.22, 0.02, 9], [0.3, -0.1, 5], [0.15, -0.13, 6]].map(([x, z, k]) => { const s = group(g, x, 0, z); for (let i = 0; i < k; i++) post(s, i % 2 ? 0xf5c33b : 0xd99e1f, (i % 3) * 0.004, i * 0.02, 0, 0.055, 0.018, { sides: 18 }); return s; });
  return (t) => [...stacks, ...coins].forEach((s, i) => { s.scale.y = Math.max(0.01, ease((t - i * 0.13) / 0.6)); });
}
function ballot(g) {
  shadow(g, 0.62); box(g, 0xf6f7f8, 0, 0, 0, 0.46, 0.34, 0.34); box(g, 0x2264b8, 0, 0.1, 0, 0.466, 0.13, 0.346); box(g, 0xd9dde1, 0, 0.34, 0, 0.5, 0.03, 0.38); box(g, 0x14181d, 0, 0.371, 0, 0.27, 0.002, 0.035);
  const tick = flat(0xffffff); add(g, cube, tick, [-0.03, 0.155, -0.176], [0.02, 0.055, 0.004], [0, 0, 0.75]); add(g, cube, tick, [0.022, 0.168, -0.176], [0.02, 0.1, 0.004], [0, 0, -0.65]);
  const p = group(g); box(p, 0xffffff, 0, 0, 0, 0.22, 0.16, 0.01); box(p, 0xd8322f, 0, 0.09, -0.006, 0.12, 0.014, 0.003); box(p, 0x8a939c, 0, 0.05, -0.006, 0.15, 0.01, 0.003);
  return (t) => { const k = (t % 1.5) / 1.5, d = clamp((k - 0.25) / 0.5); p.position.set(0, 0.6 - 0.44 * d * d, 0); p.scale.setScalar(k < 0.12 ? k / 0.12 : 1); p.visible = d < 1; };
}
function cross(g) {
  const s = group(g); for (const [c, w, y] of [[0xffffff, 0.24, 0.01], [0xe3142c, 0.16, 0.03]]) for (const r of [-1, 1]) box(s, solid(c, 0.35), 0, y, 0, w === 0.24 ? 0.98 : 0.9, 0.035, w, [0, (r * Math.PI) / 4, 0]); return (t) => { s.position.y = 0.02 + 0.25 * (1 - ease(t / 0.3)); };
}
function question(g) {
  shadow(g, 0.35); const s = sprite(g, paint('question', 256, (c) => { c.font = '900 236px Inter, Arial'; c.textAlign = 'center'; c.textBaseline = 'middle'; c.lineJoin = 'round'; c.shadowColor = '#000c'; c.shadowBlur = 14; c.lineWidth = 16; c.strokeStyle = '#fff'; c.strokeText('?', 128, 136); c.shadowBlur = 0; c.fillStyle = '#e3142c'; c.fillText('?', 128, 136); }), 0.75);
  return (t) => { s.position.y = 0.42 + 0.03 * Math.sin(t * 2.4); s.material.rotation = 0.07 * Math.sin(t * 1.7); };
}

const MAKE = {
  ship, warship, mine, jet, drone, missile, tank, soldiers: (g, o) => people(g, o, true), crowd: (g, o) => people(g, o, false), explosion, fire, city, powerplant, oilrig, port, parliament, courthouse, rocket,
  satellite, storm, quake, flood, summit, money, ballot, virus, cross, question, ring: (g, o) => rings(g, o.color ?? '#ffffff'),
};
export const TYPES = Object.keys(MAKE);
export function makeProp(type, opts = {}) {
  const object = new THREE.Group(), turned = new THREE.Group(); object.add(turned); turned.rotation.y = ((opts.heading ?? 0) * Math.PI) / 180;
  const update = (MAKE[type] ?? MAKE.ring)(turned, opts); update(0); return { object, update };
}
