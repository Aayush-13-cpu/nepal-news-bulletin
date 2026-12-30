// Draws any moment of work/plan.json. window.seek(t) is a pure function of t, so chunks can render on different machines.
import * as THREE from 'three';
import { makeProp } from './props.js';

const W = 1080, H = 1920, RAD = Math.PI / 180, IDS = 16;
const $ = (id) => document.getElementById(id);
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const lerp = (a, b, k) => a + (b - a) * k;
const step = (t, a, d) => clamp((t - a) / d);
const inOut = (k) => k ** 3 * (k * (6 * k - 15) + 10); // starts and stops without a jerk
const out = (k) => 1 - (1 - k) ** 3;
const back = (k) => 1 + 2.2 * (k - 1) ** 3 + 1.2 * (k - 1) ** 2;
const shown = (t, a, b, d = 0.22) => step(t, a, d) * (1 - step(t, b - d, d));
const wrap = (d) => ((((d + 180) % 360) + 360) % 360) - 180;
const vec = (lat, lon, r = 1) =>
  new THREE.Vector3(Math.cos(lat * RAD) * Math.cos(lon * RAD), Math.sin(lat * RAD), -Math.cos(lat * RAD) * Math.sin(lon * RAD)).multiplyScalar(r);

const plan = await (await fetch('/work/plan.json')).json();
const world = (await (await fetch('/work/countries.json')).json());
const theme = plan.theme;
for (const k of ['accent', 'navy', 'blue', 'on']) document.body.style.setProperty('--' + k, theme[k]);
const stories = plan.stories;

const image = async (src) => { const i = new Image(); i.src = src; await i.decode(); return i; };
// Plain CPU canvas: the accelerated one stays blank for large pictures when there is no GPU, as on the runners.
const pen = (c) => c.getContext('2d', { willReadFrequently: true });
const canvas = (w, h) => Object.assign(document.createElement('canvas'), { width: w, height: h });

// ---------- three.js scene ----------
const renderer = new THREE.WebGLRenderer({ canvas: $('gl'), alpha: true, antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(1);
renderer.setSize(W, H, false);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(35, W / H, 0.01, 30);
const sun = new THREE.DirectionalLight(0xffffff, 3.2);
scene.add(sun, sun.target, new THREE.HemisphereLight(0xffffff, 0x8090a0, 1.5));

function texture(source, { nearest = false, srgb = true } = {}) {
  const x = new THREE.Texture(source);
  x.colorSpace = srgb ? THREE.SRGBColorSpace : THREE.NoColorSpace;
  x.generateMipmaps = !nearest;
  x.minFilter = nearest ? THREE.NearestFilter : THREE.LinearMipmapLinearFilter;
  x.magFilter = nearest ? THREE.NearestFilter : THREE.LinearFilter;
  x.anisotropy = nearest ? 1 : 4;
  x.needsUpdate = true;
  return x;
}

// ---------- flags cut to country shapes ----------
const ringBox = (ring) => ring.reduce((b, [x, y]) => [Math.min(b[0], x), Math.min(b[1], y), Math.max(b[2], x), Math.max(b[3], y)], [999, 999, -999, -999]);
const flags = {};
function shapes(iso) {
  // The mainland with the islands around it carries one flag; a far part, such as Alaska, carries its own.
  const polys = plan.parts[iso].map((i) => world[iso][i]).map((p) => ({ p, b: ringBox(p[0]) }));
  const area = ({ b }) => (b[2] - b[0]) * (b[3] - b[1]);
  const main = polys.reduce((a, b) => (area(b) > area(a) ? b : a)).b, pad = Math.max(1, (main[2] - main[0]) * 0.5);
  const near = polys.filter(({ b }) => b[0] < main[2] + pad && b[2] > main[0] - pad && b[1] < main[3] + pad && b[3] > main[1] - pad && !(area({ b }) > 0.15 * area({ b: main }) && b[0] > main[2] | b[2] < main[0] - 4));
  const small = world[iso].filter((p) => { const b = ringBox(p[0]); return !near.some((n) => n.p === p) && b[0] > main[0] - 1 && b[2] < main[2] + 1 && b[1] > main[1] - 1 && b[3] < main[3] + 1; });
  const join = (l) => l.map((n) => n.b).reduce((a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]);
  return [{ polys: [...near.map((n) => n.p), ...small], box: join(near) }, ...polys.filter((n) => !near.includes(n)).map((n) => ({ polys: [n.p], box: n.b }))];
}
function trace(g, polys, X, Y) {
  g.beginPath();
  for (const poly of polys) for (const ring of poly) { ring.forEach(([x, y], i) => (i ? g.lineTo(X(x), Y(y)) : g.moveTo(X(x), Y(y)))); g.closePath(); }
}
/** Two pictures of an area [west, south, east, north]: the flags, and which flag every pixel belongs to. */
function drawFlags(isos, [w, s, e, n], size, line) {
  const h = Math.round((size * (n - s)) / (e - w));
  const flag = canvas(size, h), id = canvas(size / 4, Math.round(h / 4));
  const g = pen(flag), gi = pen(id);
  gi.scale(0.25, 0.25);
  isos.forEach((iso, i) => { for (const { polys, box } of shapes(iso)) {
    for (const shift of [-360, 0, 360]) {
      if (box[0] + shift > e || box[2] + shift < w) continue;
      const X = (x) => ((x + shift - w) / (e - w)) * size, Y = (y) => ((n - y) / (n - s)) * h;
      gi.fillStyle = gi.strokeStyle = `rgb(${(i + 1) * 12},0,0)`;
      gi.lineWidth = line * 22; gi.lineJoin = 'round';
      trace(gi, polys, X, Y); gi.fill('evenodd'); gi.stroke();
      trace(g, polys, X, Y);
      g.lineJoin = 'round'; g.strokeStyle = '#fff'; g.shadowColor = '#fff'; g.shadowBlur = line * 3; g.lineWidth = line * 0.6;
      g.stroke();
      g.shadowBlur = 0;
      g.save(); g.clip('evenodd');
      g.drawImage(flags[iso], X(box[0]), Y(box[3]), X(box[2]) - X(box[0]), Y(box[1]) - Y(box[3]));
      g.shadowColor = '#fff9'; g.shadowBlur = line * 3; g.lineWidth = line * 0.5;
      trace(g, polys, X, Y); g.stroke();
      g.restore();
    }
  } });
  return { flag: texture(flag), id: texture(id, { nearest: true, srgb: false }) };
}
function drawBorders(img, [w, s, e, n], line) {
  const c = canvas(img.width, img.height), g = pen(c);
  g.drawImage(img, 0, 0);
  g.strokeStyle = '#ffffff70'; g.lineWidth = line; g.lineJoin = 'round';
  for (const polys of Object.values(world)) for (const shift of [-360, 0, 360]) {
    const b = ringBox(polys.flat(1).flat(1).length ? polys.map((p) => p[0]).flat(1) : [[999, 999]]);
    if (b[0] + shift > e || b[2] + shift < w || b[1] > n || b[3] < s) continue;
    trace(g, polys, (x) => ((x + shift - w) / (e - w)) * c.width, (y) => ((n - y) / (n - s)) * c.height); g.stroke();
  }
  return c;
}

const allIsos = [...new Set(stories.flatMap((s) => s.countries.map((c) => c.iso)))];
for (const iso of allIsos) flags[iso] = await image(`/work/flags/${iso}.png`);
const GLOBE = [-180, -90, 180, 90];
const earth = texture(drawBorders(await image('/work/earth.jpg'), GLOBE, 1));
const globeFlags = drawFlags(allIsos, GLOBE, 4096, 1.4);
const patches = new Map(); // made when first needed and dropped after the story, to keep memory low
async function patch(story) {
  if (patches.has(story)) return patches.get(story);
  for (const [k, p] of patches) { p.detail.dispose(); p.flag.dispose(); p.id.dispose(); patches.delete(k); }
  const img = await image(story.patch.src);
  const line = clamp(((story.beats[0].cam.span / 1080) * img.width) / (story.patch.box[2] - story.patch.box[0]) * 2.5, 0.9, 12);
  const p = { box: story.patch.box, detail: texture(drawBorders(img, story.patch.box, line * 0.45)), ...drawFlags(story.countries.map((c) => c.iso), story.patch.box, img.width, line) };
  patches.set(story, p);
  return p;
}

const uniforms = {
  earth: { value: earth }, detail: { value: null }, flag: { value: null }, id: { value: null },
  box: { value: new THREE.Vector4() }, patchOn: { value: 0 }, flagsOn: { value: 1 }, eye: { value: new THREE.Vector3() },
  spot: { value: Array.from({ length: IDS }, () => new THREE.Vector4()) },
};
const globe = new THREE.Mesh(new THREE.SphereGeometry(1, 256, 128), new THREE.ShaderMaterial({
  uniforms,
  vertexShader: 'varying vec3 p; void main(){ p=position; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.); }',
  fragmentShader: `
    varying vec3 p; uniform sampler2D earth, detail, flag, id; uniform vec4 box; uniform float patchOn, flagsOn; uniform vec3 eye; uniform vec4 spot[${IDS}];
    float lum(vec3 c){ return dot(c, vec3(.3,.59,.11)); }
    float reveal(int i, vec3 n){ vec4 s = spot[i]; return s.w <= 0. ? 0. : flagsOn*(1.-smoothstep(s.w*.86, s.w, degrees(acos(clamp(dot(n,s.xyz),-1.,1.))))); }
    void main(){
      vec3 n = normalize(p);
      float lon = degrees(atan(-n.z, n.x)), lat = degrees(asin(clamp(n.y,-1.,1.)));
      float a = lon/360.+.5, b = fract(lon/360.+1.)+.5;          // two seams, use the one that is far away
      vec2 uv = vec2(fwidth(a) < fwidth(b)+1e-6 ? a : b, lat/180.+.5);
      vec3 base = texture2D(earth, vec2(fract(uv.x), uv.y), fwidth(a) > .4 ? -20. : 0.).rgb;
      vec3 soft = texture2D(earth, vec2(fract(uv.x), uv.y), 5.).rgb;
      vec2 q = vec2(mod(lon-box.x, 360.)/(box.z-box.x), (lat-box.y)/(box.w-box.y));
      vec2 edge = smoothstep(vec2(0.), vec2(.09), q) * smoothstep(vec2(0.), vec2(.09), 1.-q);
      float in_ = edge.x*edge.y*patchOn;
      if (in_ > 0.) { base = mix(base, texture2D(detail,q).rgb, in_); soft = mix(soft, texture2D(detail,q,5.5).rgb, in_); }
      float sea = smoothstep(.0,.06, base.b-max(base.r,base.g*.9));
      vec3 land = pow(base*1.88, vec3(.95)); land = mix(vec3(lum(land)), land, 1.22);
      vec3 water = mix(vec3(lum(base)), base, .82)*vec3(.9,1.42,1.12)*1.25 + vec3(.0,.006,.012);
      vec3 col = mix(land, water, sea);
      bool globeWide = box.z-box.x > 359.;
      float inside = globeWide ? 1. : step(0.,q.x)*step(q.x,1.)*step(0.,q.y)*step(q.y,1.);
      if (inside > 0. && flagsOn > 0.) {
        vec2 off = vec2(-.0022,.0030) * (globeWide ? .35 : 1.);
        int k = int(texture2D(id,q).r*255./12.+.5)-1;
        int ks = int(texture2D(id,q+off).r*255./12.+.5)-1;
        if (ks >= 0) col *= 1.-.6*reveal(ks,n)*texture2D(flag,q+off).a*(1.-texture2D(flag,q).a);
        if (k >= 0) {
          vec4 f = texture2D(flag,q);
          float relief = clamp((lum(base)+.02)/(lum(soft)+.02), .5, 1.55);
          col = mix(col, f.rgb/max(f.a,.01)*mix(1.,relief,.62)*.92, f.a*reveal(k,n));
        }
      }
      float rim = 1.-max(dot(n, normalize(eye-p)),0.);
      col = mix(col, vec3(.2,.48,1.), .6*pow(rim,4.));
      col += vec3(.35,.6,1.)*pow(rim,9.)*.8;
      gl_FragColor = vec4(col,1.);
      #include <colorspace_fragment>
    }`,
}));
// Glow just outside the edge of the planet.
const air = new THREE.Mesh(new THREE.SphereGeometry(1.045, 128, 64), new THREE.ShaderMaterial({
  uniforms: { eye: uniforms.eye }, side: THREE.BackSide, transparent: true, depthWrite: false,
  vertexShader: globe.material.vertexShader,
  fragmentShader: `varying vec3 p; uniform vec3 eye; void main(){ vec3 d=normalize(p-eye); float m=length(cross(eye,d));
    float g=pow(clamp(1.-(m-1.)/.045,0.,1.),3.)*.75; gl_FragColor=vec4(vec3(.3,.58,1.),g); }`,
}));
scene.add(globe, air);

// ---------- glowing lines ----------
function arc([a, b], lift = 0.1, n = 72) {
  const A = vec(...a), B = vec(...b), ang = A.angleTo(B), pts = [];
  for (let i = 0; i <= n; i++) {
    const k = i / n, s = Math.sin(ang) || 1;
    const v = ang < 1e-4 ? A.clone() : A.clone().multiplyScalar(Math.sin((1 - k) * ang) / s).addScaledVector(B, Math.sin(k * ang) / s);
    pts.push(v.normalize().multiplyScalar(1.002 + lift * ang * Math.sin(Math.PI * k)));
  }
  return pts;
}
/** A ribbon with soft edges that is drawn in screen pixels: it thins out to the back, glows, and can end in an arrowhead. */
class Trail {
  constructor(points, color, width, { dashed = false, head = false } = {}) {
    Object.assign(this, { points, width, head });
    const n = this.n = 120, g = new THREE.BufferGeometry(), index = [];
    for (const [k, size] of [['position', 3], ['at', 3]]) g.setAttribute(k, new THREE.BufferAttribute(new Float32Array((n * 2 + 4) * size), size));
    for (let i = 0; i < n - 1; i++) index.push(2 * i, 2 * i + 1, 2 * i + 2, 2 * i + 1, 2 * i + 3, 2 * i + 2);
    if (head) index.push(2 * n, 2 * n + 1, 2 * n + 2, 2 * n, 2 * n + 2, 2 * n + 3);
    g.setIndex(index);
    this.mesh = new THREE.Mesh(g, new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, side: THREE.DoubleSide,
      uniforms: { color: { value: new THREE.Color(color) }, opacity: { value: 1 }, dashed: { value: dashed ? 1 : 0 } },
      vertexShader: 'attribute vec3 at; varying vec3 v; void main(){ v=at; gl_Position=vec4(position,1.); }',
      fragmentShader: `varying vec3 v; uniform vec3 color; uniform float opacity, dashed;
        void main(){ // v: how far along, across (-1..1; 9 is the arrowhead), pixels from the start
          if (v.y > 5.) { gl_FragColor=vec4(mix(color,vec3(1.),.75),opacity); return; }
          float r=abs(v.y), core=1.-smoothstep(.2,.34,r), halo=exp(-r*r*7.)*(1.-smoothstep(.8,1.,r))*.5;
          float d=abs(fract(v.z/44.)-.5)*44., on=mix(1.,1.-smoothstep(12.,14.,d),dashed);
          gl_FragColor=vec4(mix(color,vec3(1.),core*.8),max(core*on,halo*mix(1.,.6,dashed))*opacity*mix(smoothstep(0.,.45,v.x),1.,dashed)); }`,
    }));
    this.mesh.frustumCulled = false; this.mesh.visible = false; this.mesh.renderOrder = 5; scene.add(this.mesh);
  }
  /** Show the part from a to b (0..1). */
  set(a, b, opacity = 1) {
    this.mesh.visible = b - a > 0.004 && opacity > 0.01;
    if (!this.mesh.visible) return;
    const last = this.points.length - 1, n = this.n, { position: P, at: A } = this.mesh.geometry.attributes;
    const px = Array.from({ length: n }, (_, i) => {
      const k = lerp(a, b, i / (n - 1)) * last, j = Math.min(last - 1, Math.floor(k)), p = this.points[j].clone().lerp(this.points[j + 1], k - j).project(camera);
      return [(p.x * W) / 2, (p.y * H) / 2, p.z];
    });
    const write = (i, x, y, z, u, v, s) => { P.setXYZ(i, (x * 2) / W, (y * 2) / H, z); A.setXYZ(i, u, v, s); };
    let length = 0, dir = [0, 1];
    for (let i = 0; i < n; i++) {
      const p = px[Math.max(0, i - 1)], q = px[Math.min(n - 1, i + 1)], l = Math.hypot(q[0] - p[0], q[1] - p[1]);
      if (l > 0.01) dir = [(q[0] - p[0]) / l, (q[1] - p[1]) / l];
      if (i) length += Math.hypot(px[i][0] - px[i - 1][0], px[i][1] - px[i - 1][1]);
      const u = i / (n - 1), w = this.width * 2 * (this.mesh.material.uniforms.dashed.value ? 1 : 0.3 + 0.7 * u), [x, y, z] = px[i];
      write(2 * i, x - dir[1] * w, y + dir[0] * w, z, u, -1, length); write(2 * i + 1, x + dir[1] * w, y - dir[0] * w, z, u, 1, length);
    }
    const [x, y, z] = px[n - 1], s = this.width * 2.5, [dx, dy] = dir, tip = Math.min(1, length / (s * 3));
    [[1.5, 0], [-1, 0.95], [-0.45, 0], [-1, -0.95]].forEach(([f, c], i) => write(2 * n + i, x + (dx * f - dy * c) * s * tip, y + (dy * f + dx * c) * s * tip, z, 1, 9, 0));
    P.needsUpdate = A.needsUpdate = true; this.mesh.material.uniforms.opacity.value = opacity;
  }
}
function glow(color, size) {
  const c = canvas(64, 64), g = c.getContext('2d'), r = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  r.addColorStop(0, '#fff'); r.addColorStop(0.25, color); r.addColorStop(1, '#0000'); g.fillStyle = r; g.fillRect(0, 0, 64, 64);
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: texture(c), transparent: true, depthWrite: false, depthTest: false, sizeAttenuation: false }));
  s.scale.setScalar(size); s.visible = false; scene.add(s); return s;
}

// ---------- camera ----------
const MAP = { tilt: 22, y: 0.335 };
const dist = (span) => (span * RAD) / 2 / 0.1773;
const beats = stories.flatMap((s) => s.beats);
const view = (b) => ({ ...MAP, lat: b.cam.lat, lon: b.cam.lon, dist: dist(b.cam.span) });
const GLOBE_VIEW = { tilt: 0, y: 0.5, dist: 5.6 };
const first = stories[0], last = stories.at(-1);
const FLY = 1.4;
function mix(a, b, k, hop = 0) {
  // Along the great circle, the same way the light trail flies.
  const A = vec(a.lat, a.lon), B = vec(b.lat, b.lon), ang = A.angleTo(B);
  const p = ang < 1e-4 ? B : A.multiplyScalar(Math.sin((1 - k) * ang)).addScaledVector(B, Math.sin(k * ang)).normalize();
  return { lat: Math.asin(clamp(p.y, -1, 1)) / RAD, lon: Math.atan2(-p.z, p.x) / RAD, tilt: lerp(a.tilt, b.tilt, k), y: lerp(a.y, b.y, k), dist: Math.exp(lerp(Math.log(a.dist), Math.log(b.dist), k)) + hop * Math.sin(Math.PI * k) };
}
const flights = []; // from story to story, with the time each one starts
stories.forEach((s, i) => {
  if (i === 0) return;
  const a = stories[i - 1].beats.at(-1).cam, b = s.beats[0].cam;
  flights.push({ at: s.start - 0.9, from: [a.lat, a.lon], to: [b.lat, b.lon], story: s });
});
// The opening turns past the other stories and ends at the first one.
const others = stories.slice(1).reduce((sum, s) => sum + wrap(s.beats[0].cam.lon - beats[0].cam.lon), 0) / Math.max(1, stories.length - 1);
const INTRO = plan.intro;
const globeSpin = (t) => ({ ...GLOBE_VIEW, dist: lerp(lerp(15, 7.9, out(step(t, 0, INTRO - 0.4))), GLOBE_VIEW.dist, inOut(step(t, INTRO - 0.45, 0.9))), y: lerp(0.565, 0.5, inOut(step(t, INTRO - 0.5, 0.8))), lat: 20, lon: beats[0].cam.lon + Math.sign(others || 1) * clamp(Math.abs(others) + 35, 80, 150) * (1 - inOut(step(t, -0.45, first.start + 0.1))) });
const openAt = first.start - 0.75;
const outroView = { ...GLOBE_VIEW, dist: 7.4, y: 0.565, lat: 16, lon: last.beats.at(-1).cam.lon - 12 };
function cameraAt(t) {
  if (t < openAt) return globeSpin(t);
  let v = mix(globeSpin(t), view(beats[0]), inOut(step(t, openAt, 1.2)));
  for (const s of stories) for (const b of s.beats) {
    if (b === beats[0]) continue;
    const f = flights.find((f) => f.story === s && b === s.beats[0]);
    if (f) {
      const far = vec(...f.from).angleTo(vec(...f.to));
      v = mix(v, view(b), inOut(step(t, f.at, FLY)), clamp(far * 0.9, 0.35, 1.9) * (t > f.at ? 1 : 0));
    } else v = mix(v, view(b), inOut(step(t, b.start - 0.3, 1.5)));
  }
  const drift = t - openAt;
  v.dist *= 1 - 0.008 * Math.sin(drift * 0.55);
  return mix(v, outroView, inOut(step(t, plan.outro.start - 0.5, 1.35)));
}
function aim(v) {
  const up = vec(v.lat, v.lon), north = new THREE.Vector3(0, 1, 0).addScaledVector(up, -up.y).normalize();
  const target = v.y === GLOBE_VIEW.y ? up : up;
  camera.position.copy(target).addScaledVector(up, v.dist * Math.cos(v.tilt * RAD)).addScaledVector(north, -v.dist * Math.sin(v.tilt * RAD));
  camera.up.copy(north); camera.lookAt(target);
  camera.setViewOffset(W, H, 0, H * (0.5 - v.y), W, H);
  camera.near = v.dist * 0.05; camera.updateProjectionMatrix(); camera.updateMatrixWorld();
  uniforms.eye.value.copy(camera.position);
  const east = new THREE.Vector3().crossVectors(north, up);
  sun.position.copy(up).multiplyScalar(2.2).addScaledVector(north, 1.1).addScaledVector(east, -1.6); sun.target.position.copy(target);
}

// ---------- things on the map ----------
const items = [];
for (const s of stories) for (const b of s.beats) for (const [i, p] of b.props.entries()) {
  const end = p.keep ? s.end : b.end, size = (p.size ?? 0.2) * b.cam.span * RAD;
  if (p.type === 'route' || p.type === 'strike') {
    const strike = p.type === 'strike';
    items.push({ start: p.at, end, trail: new Trail(arc([p.from, p.to], strike ? 0.32 : 0.18), strike ? '#ff3b30' : '#ffffff', strike ? 9 : 7, { dashed: !strike, head: true }), strike });
    if (strike) items.push({ start: p.at + 0.75, end, size: size * 1.25, prop: makeProp('explosion', { seed: i + 1 }), pos: p.to });
  } else items.push({ start: p.at, end, size, dist: dist(b.cam.span), prop: makeProp(p.type, { seed: i * 7 + s.beats.indexOf(b) + 3, count: p.count, heading: -(p.heading ?? 0), color: theme.accent }), pos: p.pos });
}
for (const it of items) if (it.prop) {
  const up = vec(...it.pos), north = new THREE.Vector3(0, 1, 0).addScaledVector(up, -up.y).normalize();
  const west = new THREE.Vector3().crossVectors(up, north);
  const o = it.prop.object; o.matrixAutoUpdate = true;
  o.position.copy(up).multiplyScalar(1.0004); o.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(west, up, north));
  o.visible = false; scene.add(o);
}
for (const f of flights) f.trail = new Trail(arc([f.from, f.to], 0.16), '#bfe0ff', 8);
const spark = glow('#fffc', 0.05);
const stops = stories.map((s) => [s.beats[0].cam.lat, s.beats[0].cam.lon]);
const back2front = stops.toReversed();
const hookTrail = new Trail(back2front.slice(1).flatMap((p, i) => arc([back2front[i], p], 0.12, 36)), '#bfe0ff', 5);

// ---------- overlay ----------
const el = (parent, cls, html, tag = 'div') => { const e = document.createElement(tag); e.className = cls; e.innerHTML = html; e.style.position = 'absolute'; parent.append(e); return e; };
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt()};`);
{
  const g = $('stars').getContext('2d');
  for (let i = 0, r = 7; i < 170; i++) { const n = () => (r = (r * 16807) % 2147483647) / 2147483647; g.fillStyle = `rgba(255,255,255,${0.1 + n() * 0.45})`; g.fillRect(n() * W, n() * H, 1 + n() * 2, 1 + n() * 2); }
}
$('brand').innerHTML = theme.brand.map((l) => `<span>${esc(l)}</span>`).join('');
{ // fit the longest brand line to the width
  const widest = theme.brand.reduce((a, b) => (a.length > b.length ? a : b)); const g = canvas(1, 1).getContext('2d');
  await document.fonts.load('215px Anton'); g.font = '215px Anton';
  $('brand').style.fontSize = Math.min(215, (215 * 900) / g.measureText(widest).width) + 'px';
}
await document.fonts.load('900 38px Inter');
const labels = stories.flatMap((s) => s.beats.flatMap((b) => b.labels.map((l) => ({ ...l, start: l.at, end: b.end, e: el($('labels'), l.city ? `label city ${l.city}` : 'label', esc(l.text)) }))));
const frame = (c, age) => `${c.src}/${String(((c.first + Math.floor(age * 30 + 1e-6)) % c.frames) + 1).padStart(4, '0')}.jpg`;
const cards = stories.flatMap((s) => s.beats.flatMap((b) => b.cards.map((c) => {
  const html = {
    face: () => `<img src="${esc(c.src)}"><b>${esc(c.name)}</b>`,
    news: () => `<div class="foot"><i></i><b>${esc(c.title)}</b><u>${esc(c.credit)}</u></div><div class="pic"><img src="${esc(c.frames ? frame(c, 0) : c.src)}">${c.stat ? `<div class="stat">${esc(c.stat.pre)}<strong></strong>${esc(c.stat.post)}</div>` : ''}</div><div class="strap"><p>${esc(c.headline)}</p><u>${esc(c.source)}</u></div>`,
    claims: () => c.sides.map((x) => `<div><small>${esc(x.who)}</small>${esc(x.says)}</div>`).join(''),
  }[c.kind]();
  const e = el($('cards'), { claims: 'claims', face: `face${c.side ? ' left' : ''}` }[c.kind] ?? 'card', html);
  if (c.kind === 'news') e.style.bottom = H - 1540 + 'px';
  const p = e.querySelector('p');
  if (p) for (let size = 38; size > 20; size--) { p.style.fontSize = `${size}px`; if (p.offsetHeight <= 60) break; } // two lines, so the card never covers the country
  return { ...c, e };
})));
const teaser = plan.teaser.map((c, i) => ({ ...c, e: el($('cards'), 'tile', `<img src="${esc(c.frames ? frame(c, 0) : c.src)}"><b>${esc(c.name)}</b>`), x: 540 + (i - (plan.teaser.length - 1) / 2) * 312 }));
// The whole line stands from the start, so it is centred; each word lights up when it is said.
const words = (parent, list, t, rest) => {
  parent.innerHTML = list.map((w) => { const k = step(t, w.t - 0.05, 0.14); return `<span class="${w.em && k > 0.5 ? 'em' : ''}" style="opacity:${rest + (1 - rest) * k}">${esc(w.w)}</span>`; }).join(' ');
};
$('prog').innerHTML = stories.map(() => '<div><i></i></div>').join('');
$('bug').innerHTML = `${esc(theme.brand[0])}<b>${esc(theme.brand[1])}</b>`;
$('tag').textContent = theme.tagline;
$('full').firstElementChild.textContent = '▶  ' + theme.full;
$('date').firstElementChild.textContent = plan.date;

async function overlay(t) {
  const loading = [];
  const hookOn = 1 - step(t, first.start - 0.45, 0.3), outro = t >= plan.outro.start - 0.5;
  $('hook').style.opacity = $('clock').style.opacity = hookOn * step(t, INTRO - 0.15, 0.25);
  if (hookOn) {
    const n = plan.hook.words.length, cut = Math.ceil(n / 2) - (n > 8 ? 1 : 0);
    $('hook').innerHTML = '<div></div><div></div>';
    [plan.hook.words.slice(0, cut), plan.hook.words.slice(cut)].forEach((l, i) => words($('hook').children[i], l.map((w) => ({ ...w, w: w.w.toUpperCase().replace(/\.$/, '') })), t, 0));
    const left = Math.round(1440 * (1 - step(t, INTRO, plan.hook.end - INTRO)));
    $('clock').textContent = `${String(Math.floor(left / 60)).padStart(2, '0')}:${String(left % 60).padStart(2, '0')}`;
  }
  for (const c of teaser) { // the faces of the day, while the clock runs back
    const k = step(t, c.at, 0.2) * hookOn, up = back(step(t, c.at, 0.45));
    c.e.style.display = k > 0 ? '' : 'none';
    if (k <= 0) continue;
    c.e.style.opacity = k; c.e.style.left = c.x + 'px'; c.e.style.transform = `translate(-50%,${(1 - up) * 120}px) scale(${0.85 + 0.15 * up})`;
    if (c.frames > 1) { const i = c.e.querySelector('img'), src = frame(c, t - c.at); if (i.getAttribute('src') !== src) { i.src = src; loading.push(i.decode()); } }
  }
  $('shade').style.opacity = step(t, first.start - 0.4, 0.5) * (1 - step(t, plan.outro.start - 0.4, 0.4));
  const cap = plan.captions.find((c) => t >= c.start - 0.05 && t < c.end);
  if (cap) words($('cap'), cap.words, t, 0.38); else $('cap').innerHTML = '';
  for (const l of labels) {
    const k = shown(t, l.start, l.end), p = vec(l.lat, l.lon);
    l.e.style.display = k > 0 && p.dot(camera.position) > 1 ? '' : 'none';
    if (k <= 0) continue;
    p.project(camera);
    l.e.style.left = clamp(((p.x + 1) / 2) * W, 190, W - 190) + 'px'; l.e.style.top = Math.max(((1 - p.y) / 2) * H + l.dy, l.min) + 'px'; l.e.style.opacity = k;
  }
  for (const c of cards) {
    const k = shown(t, c.start, c.end, 0.24);
    c.e.style.display = k > 0 ? '' : 'none';
    if (k <= 0) continue;
    const enter = 1 - (1 - step(t, c.start, 0.5)) ** 4, age = t - c.start;
    c.e.style.opacity = k; c.e.style.transform = c.kind === 'claims' || c.lead ? `translateY(${(1 - enter) * 60}px)` : '';
    if (c.frames > 1) { const i = c.e.querySelector('img'), src = frame(c, age); if (i.getAttribute('src') !== src) { i.src = src; loading.push(i.decode()); } }
    else if (c.kind === 'news') c.e.querySelector('img').style.transform = `scale(${1.06 + 0.018 * age}) translate(${(c.pan ?? 1) * (age * 0.35 - 1)}%,0)`;
    if (c.kind === 'face') { const up = back(step(t, c.start, 0.5)); [...c.e.children].forEach((x, i) => (x.style.transform = `translateY(${(1 - (i ? inOut(step(t, c.start + 0.2, 0.3)) : up)) * 110}%)`)); }
    if (c.stat) {
      const s = c.stat, digits = { minimumFractionDigits: s.decimals ?? 0, maximumFractionDigits: s.decimals ?? 0 };
      c.e.querySelector('strong').textContent = (s.prefix ?? '') + s.value.toLocaleString('en-US', digits) + (s.suffix ?? '');
      c.e.querySelector('.stat').style.transform = `translateX(${(inOut(step(t, s.at, 0.45)) - 1) * 101}%)`;
    }
    if (c.lead) { const w = inOut(step(t, c.start + 0.25, 0.7)); c.e.querySelector('.strap p').style.clipPath = `inset(0 ${(1 - w) * 100}% 0 0)`; }
  }
  $('prog').style.display = $('bug').style.display = t > first.start - 0.3 && !outro ? 'flex' : 'none';
  [...$('prog').children].forEach((d, i) => (d.firstChild.style.width = step(t, stories[i].start, stories[i].end - stories[i].start) * 100 + '%'));
  const o = plan.outro.start, a = step(t, o - 0.7, 0.25), click = plan.outro.end + 0.1;
  $('follow').style.opacity = $('hand').style.opacity = a; const full = back(step(t, o - 0.1, 0.45)); $('full').style.opacity = step(t, o - 0.1, 0.25); $('full').style.transform = `translateY(${(1 - full) * 60}px)`;
  const opening = 1 - step(t, INTRO - 0.4, 0.3), date = back(step(t, 0.35, 0.35)) * opening;
  $('date').style.opacity = step(t, 0.35, 0.2) * opening; $('date').style.transform = `scale(${0.7 + 0.3 * date})`;
  const done = t > click, press = 1 - 0.09 * Math.sin(Math.PI * step(t, click - 0.12, 0.24)), b = $('follow').firstElementChild;
  b.textContent = done ? '✓ FOLLOWING' : '+ FOLLOW'; b.style.background = done ? 'var(--blue)' : ''; b.style.color = done ? '#fff' : '';
  b.style.transform = `scale(${press * (0.8 + 0.2 * back(a))})`;
  $('hand').style.transform = `translate(${lerp(90, -10, inOut(step(t, o, 1)))}px,${lerp(110, 10, inOut(step(t, o, 1)))}px) scale(${press})`;
  const br = out(step(t, o + 0.35, 0.6)) + out(step(t, -0.1, 0.35)) * opening;
  $('brand').style.opacity = br; $('brand').style.transform = `translateY(${(1 - br) * 120}px)`;
  $('brand').lastElementChild.style.clipPath = `inset(-20px ${(1 - inOut(step(t, t > o ? o + 0.45 : 0.15, 0.4))) * 100}% -40px -20px)`;
  $('tag').style.opacity = t > o ? 0 : step(t, 0.3, 0.25) * opening;
  [...$('wipe').children].forEach((d, i) => { d.style.transform = `translateX(${lerp(0, 2100, inOut(step(t, -0.33 + (2 - i) * 0.1, 0.62)))}px) skewX(-14deg)`; });
  $('wipe').style.display = t < 1 ? '' : 'none';
  await Promise.all(loading);
}

// ---------- one frame ----------
window.seek = async (t) => {
  const wide = t < openAt + 0.45 || t > plan.outro.start + 0.1;
  const story = stories.findLast((s, i) => t >= (i ? flights[i - 1].at + FLY * 0.45 : 0)) ?? first;
  const now = cameraAt(t);
  aim(now);
  const spots = uniforms.spot.value.map((s) => (s.w = 0, s));
  if (wide) {
    uniforms.box.value.set(...GLOBE); uniforms.flag.value = globeFlags.flag; uniforms.id.value = globeFlags.id; uniforms.patchOn.value = 0;
    uniforms.flagsOn.value = t < first.start ? 1 - step(t, openAt, 0.4) : 1;
    allIsos.forEach((iso, i) => {
      const s = stories.findIndex((s) => s.countries.some((c) => c.iso === iso)), c = stories[s].countries.find((c) => c.iso === iso);
      const at = t < first.start ? INTRO - 0.2 + ((stories.length - 1 - s) / stories.length) * (openAt - INTRO - 0.7) : plan.outro.start + 0.1 + s * 0.05;
      spots[i].set(...vec(c.lat, c.lon).toArray(), out(step(t, at, 0.5)) * c.radius * 1.3);
    });
  } else {
    const p = await patch(story), f = flights.find((f) => stories[stories.indexOf(story) + 1] === f.story);
    uniforms.box.value.set(...p.box); uniforms.detail.value = p.detail; uniforms.flag.value = p.flag; uniforms.id.value = p.id;
    const fade = 1 - step(t, (f ? f.at : plan.outro.start - 0.5) + 0.05, 0.4);
    uniforms.patchOn.value = Math.min(fade, step(t, story === first ? openAt + 0.45 : flights[stories.indexOf(story) - 1].at + FLY * 0.45, 0.3)); uniforms.flagsOn.value = fade;
    story.countries.forEach((c, i) => spots[i].set(...vec(c.lat, c.lon).toArray(), out(step(t, c.at, 0.65)) * c.radius * 1.3));
  }
  for (const it of items) {
    const age = t - it.start, k = shown(t, it.start, it.end, 0.3);
    if (it.trail) { const h = inOut(step(age, 0, it.strike ? 0.8 : 1.4)); it.trail.set(it.strike ? step(age, 1, 1.6) * 0.96 : 0, h, k); continue; }
    it.prop.object.visible = k > 0;
    if (k > 0) { const grow = back(step(age, 0, 0.45)) * (1 - step(t, it.end - 0.3, 0.3)); it.prop.object.scale.setScalar(Math.max(1e-4, it.size * grow * (it.dist ? Math.min(1, now.dist / it.dist) ** 0.7 : 1))); it.prop.update(age, grow); }
  }
  spark.visible = false;
  for (const f of flights) {
    const h = inOut(step(t, f.at, FLY * 0.85)), tail = inOut(step(t, f.at + 0.4, FLY * 0.9)), o = 1 - step(t, f.at + FLY, 0.25);
    f.trail.set(t < f.at ? 0 : tail * 0.999, t < f.at ? 0 : h, o);
    if (t > f.at && h - tail > 0.01 && o > 0) { spark.visible = true; spark.position.copy(f.trail.points[Math.round(h * (f.trail.points.length - 1))]); }
  }
  hookTrail.set(0, t < first.start ? step(t, INTRO, openAt - INTRO - 0.3) : 0, 1 - step(t, openAt, 0.35));
  await overlay(t);
  renderer.render(scene, camera);
};
await Promise.all([...document.fonts].map((f) => f.load()));
await Promise.all([...document.images].map((i) => i.decode()));
window.duration = plan.duration;
window.ready = true;
