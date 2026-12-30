#version 300 es
precision highp float;
precision highp int;
// The whole record player, seen from above. Distances are on a 1000 x 1000 deck with y pointing down.
out vec4 result;
uniform vec2 size;
uniform vec3 deck, vinyl, glow;
uniform int finish; // 0 brushed metal, 1 matte, 2 walnut
uniform int kind;   // 0 solid, 1 marble, 2 liquid
uniform float spin, liquid, flow, arm;
uniform float levels[60];
uniform sampler2D label;

const float PI = 3.14159265;
const vec2 C = vec2(455., 500.), P = vec2(885., 165.);
const vec3 L = vec3(-.4953, -.6142, .6142);
const vec3 H = vec3(-.2757, -.3419, .8984);
float px;

float cover(float d) { return clamp(.5 - d / px, 0., 1.); }
mat2 rot(float a) { float c = cos(a), s = sin(a); return mat2(c, s, -s, c); }
float hash(vec2 p) { p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3. - 2. * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
float fbm(vec2 p) {
  float v = 0., a = .5;
  for (int i = 0; i < 4; i++) { v += a * noise(p); p = p * 2.03 + 11.7; a *= .5; }
  return v;
}
float box(vec2 p, vec2 b, float r) { vec2 q = abs(p) - b + r; return length(max(q, 0.)) + min(max(q.x, q.y), 0.) - r; }
vec2 onLine(vec2 p, vec2 a, vec2 b) { vec2 d = b - a; return p - a - d * clamp(dot(p - a, d) / dot(d, d), 0., 1.); }

/** Polished metal in a studio: one large softbox, a dim room and a dark floor. */
vec3 metal(vec3 n, vec3 tint) {
  vec3 r = 2. * n.z * n - vec3(0, 0, 1);
  float k = dot(r, L);
  float v = .09 + .3 * smoothstep(-.8, .9, -r.y) + .55 * smoothstep(.45, .8, k) + 1.3 * pow(max(k, 0.), 40.);
  return tint * v;
}
vec3 tube(vec2 offset, float r) { vec2 n = offset / r; return vec3(n, sqrt(max(0., 1. - dot(n, n)))); }

// Tonearm, relative to its pivot and before it swings.
vec2 wand(vec2 q) {
  vec2 a = onLine(q, vec2(0, -65), vec2(0, 395)), b = onLine(q, vec2(0, 395), vec2(-14, 477));
  return dot(a, a) < dot(b, b) ? a : b;
}
vec2 shell(vec2 q) { return rot(-.2094) * (q - vec2(-12, 475)); }
float armShape(vec2 q) {
  vec2 h = shell(q);
  return min(min(length(wand(q)) - 7., box(q - vec2(0, -82), vec2(27, 33), 6.)), box(h - vec2(0, 36), vec2(21, 44), 6.));
}

float field(vec2 q) {
  // Round drops that drift, merge and split. Each cell holds one.
  vec2 g = q * 2.3 + .35 * vec2(noise(q * 1.6 + flow * .22), noise(q * 1.6 + 9. - flow * .2));
  vec2 i = floor(g), f = g - i;
  float sum = 0.;
  for (int y = -1; y <= 1; y++) for (int x = -1; x <= 1; x++) {
    vec2 c = vec2(x, y), id = i + c;
    float a = hash(id), b = hash(id + 17.3);
    vec2 at = c + .5 + .36 * vec2(sin(flow * (.25 + .3 * a) + a * 40.), cos(flow * (.2 + .3 * b) + b * 40.));
    vec2 away = f - at;
    float r = .3 + .42 * b;
    float k = max(0., 1. - dot(away, away) / (r * r * 2.6));
    sum += k * k * k;
  }
  return sum;
}

/** Two liquids that do not mix, sealed in a clear record. */
vec3 pool(vec2 d, float rc) {
  vec2 q = rot(-liquid) * d / 185.;
  float level = .3 - .12 * (rc - 265.) / 100.; // thrown outwards by the rotation
  float h = field(q) - level, e = .025;
  vec2 slope = vec2(field(q + vec2(e, 0)), field(q + vec2(0, e))) - level - h;
  slope = rot(liquid) * slope / e;
  float inside = smoothstep(0., .03, h), rim = inside * (1. - smoothstep(.02, .42, h));
  vec3 n = normalize(vec3(-slope * rim * .8, 1.));
  vec3 colour = mix(vinyl * .1 + .006, mix(vinyl * .42, vinyl * 1.15, smoothstep(0., .5, h)), inside);
  colour *= 1. - .5 * smoothstep(-.05, 0., h) * (1. - inside);
  colour += vinyl * .9 * rim * max(dot(n.xy, -normalize(L.xy)), 0.);  // light gathered on the far side
  colour += .85 * rim * smoothstep(.955, .99, dot(n, H));
  vec2 cell = floor(q * 9.), at = fract(q * 9.) - .5;
  float pick = hash(cell + 3.1);
  if (pick > .8) {
    vec2 b = at - (vec2(hash(cell), hash(cell + 9.)) - .5) * .5;
    float r = .05 + .8 * (pick - .8), l = length(b) / r;
    vec2 lit = rot(-liquid) * normalize(L.xy);
    colour += (vinyl * .5 + .1) * smoothstep(1., .85, l) * smoothstep(.5, .95, l);
    colour += .6 * smoothstep(.35, 0., length(b / r - lit * .5));
  }
  return colour;
}

vec3 plinth(vec2 p, float edge) {
  float wide = 1.2 - .62 * dot(p / 1000., vec2(.42, .72));
  vec3 c;
  if (finish == 0) {
    float streak = noise(vec2(p.x * .006, p.y * .9)) * .6 + noise(vec2(p.x * .025, p.y * 2.3)) * .4;
    float band = (p.y - 150. + (p.x - 500.) * .14) / 250.;
    c = deck * ((.55 + .3 * streak) * wide + .42 * exp(-band * band) * (.6 + .6 * streak));
  } else if (finish == 1) {
    vec2 s = (p - vec2(180, 90)) / 620.;
    c = deck * wide * (.86 + .1 * hash(floor(p * 1.3))) + (.025 + deck * .16) * exp(-dot(s, s) * 2.);
  } else {
    vec2 w = vec2(p.x * .0021, p.y * .0105);
    float g = fbm(w + fbm(w * 1.8) * .7);
    float rings = .5 + .5 * sin((w.y * .8 + g * 3.4) * 2. * PI);
    float fibre = noise(vec2(p.x * .011, p.y * .75)) * .6 + noise(vec2(p.x * .03, p.y * 1.9)) * .4;
    float band = (p.y - 120. + p.x * .2) / 260.;
    c = mix(deck * .28, deck * 1.15, rings * .5 + fibre * .42) * wide + .045 * exp(-band * band);
  }
  vec2 slope = vec2(box(p - 500. + vec2(1, 0), vec2(500), 55.), box(p - 500. + vec2(0, 1), vec2(500), 55.)) - edge;
  float bevel = smoothstep(-11., 0., edge);
  vec3 n = normalize(vec3(slope * bevel * 1.2, 1.));
  return c * (.4 + .98 * max(dot(n, L), 0.)) + bevel * .35 * pow(max(dot(n, H), 0.), 24.) * (deck + .1);
}

vec3 record(vec2 d, float rc, float a) {
  vec2 dir = d / max(rc, .001), across = vec2(-dir.y, dir.x);
  vec3 body = vinyl;
  if (kind == 1) {
    vec2 q = rot(-spin) * d / 370.;
    float m = fbm(q * 2.3 + fbm(q * 1.7 + 3.) * 2.2);
    body = mix(vinyl * .12, vinyl * 1.1, smoothstep(.34, .6, m));
    body = mix(body, vec3(.78), .45 * smoothstep(.035, 0., abs(m - .53)));
  } else if (kind == 2) body = pool(d, rc);

  float gap = abs(fract((rc - 178.) / 43. + .5) - .5) * 43.; // the smooth bands between songs
  float cut = smoothstep(174., 179., rc) * (1. - smoothstep(352., 356., rc)) * smoothstep(.6, 2.4, gap);
  float fine = noise(vec2(rc * 1.15, 3.)) * .6 + noise(vec2(rc * .31, 8.)) * .4;
  float wobble = .035 * sin(a * 2. - spin * 2. + rc * .012);
  float one = dot(across, H.xy) + wobble, two = dot(across, vec2(.36, -.19)) - wobble;
  float key = .3 * pow(1. - one * one, 95.) + .075 * pow(1. - one * one, 16.);
  float fill = .1 * pow(1. - two * two, 110.);
  float strength = mix(.22, .55 + .8 * fine, cut) * (kind == 2 ? .5 : 1.);
  vec3 c = body * (kind == 2 ? .95 : .72 - .16 * cut * (1. - fine));
  c += strength * (key * vec3(1., .97, .92) + fill * vec3(.8, .9, 1.));
  vec3 n = normalize(vec3(dir * smoothstep(361., 370., rc) * 1.3, 1.));
  c += .4 * smoothstep(361., 366., rc) * pow(max(dot(n, H), 0.), 30.);
  return c * (1. - .5 * smoothstep(367., 370., rc));
}

void main() {
  px = 1000. / size.x;
  vec2 p = vec2(gl_FragCoord.x, size.y - gl_FragCoord.y) * px;
  float edge = box(p - 500., vec2(500), 55.);
  vec3 c = plinth(p, edge);

  vec2 d = p - C;
  float rc = length(d), a = atan(d.y, d.x);
  vec2 dir = d / max(rc, .001);

  // The dark well around the platter, with the level ring in it.
  float lip = smoothstep(4., 0., abs(rc - 450.));
  c *= 1. + lip * .7 * dot(dir, -L.xy);
  vec3 well = vec3(.0075, .008, .0095) * (1. + 1.6 * smoothstep(380., 449., rc) * max(dot(dir, -L.xy), 0.));
  if (rc < 452. && rc > 380.) {
    float turn = fract((a - PI * .5) / (2. * PI)) * 120.;
    int i = min(int(turn), 119);
    float level = levels[i < 60 ? i : 119 - i];
    vec2 bar = vec2((fract(turn) - .5) * 2. * PI / 120. * rc, rc - clamp(rc, 399., 399. + level * 42.));
    float away = length(bar) - 2.5;
    well += glow * (.22 * level * exp(-max(away, 0.) / 6.));
    well = mix(well, glow * (.35 + .65 * min(1., level * 3.)), cover(away));
  }
  c = mix(c, well, cover(rc - 449.));

  // Platter rim with its strobe dots. 108 of them stand still at 33⅓ rpm on a 60 Hz screen.
  vec3 rim = metal(normalize(vec3(dir * .55, 1.)), vec3(.62, .64, .67)) * (.85 + .3 * noise(vec2(rc * 2., 1.)));
  float step_ = (fract((a - spin) / (2. * PI) * 108.) - .5) * 2. * PI / 108. * rc;
  rim = mix(rim, vec3(.02), .85 * cover(length(vec2(step_, rc - 378.)) - 3.1));
  rim *= 1. - .75 * smoothstep(375., 370., rc);
  c = mix(c, rim, cover(rc - 385.));

  if (rc < 372.) c = mix(c, record(d, rc, a), cover(rc - 370.));
  if (rc < 170.) {
    vec2 uv = rot(-spin) * d / 318. + .5;
    vec3 paper = pow(textureLod(label, uv, max(0., log2(float(textureSize(label, 0).x) * px / 318.))).rgb, vec3(2.2));
    paper = paper * (.84 - .14 * dot(d / 160., vec2(.5, .8))) + .012;
    paper *= 1. + .16 * smoothstep(2.2, 0., abs(rc - 51.)) * dot(dir, -L.xy);
    c *= 1. - .55 * smoothstep(166., 159., rc);
    c = mix(c, paper, cover(rc - 159.));
    c *= 1. - .6 * smoothstep(15., 6., length(d - vec2(5, 7)));
    c = mix(c, metal(tube(d, 10.5), vec3(.85)), cover(rc - 10.));
  }

  // Tonearm base.
  vec2 b = p - P;
  float rb = length(b);
  vec2 bd = b / max(rb, .001);
  c *= 1. - .5 * smoothstep(96., 66., length(b - vec2(7, 10)));
  float turned = dot(vec2(-bd.y, bd.x), H.xy);
  vec3 base = vec3(.035, .037, .042) * (.7 + .5 * noise(vec2(rb * 1.4, 5.))) + .16 * pow(1. - turned * turned, 60.);
  base = mix(base, metal(normalize(vec3(bd * .9, 1.)), vec3(.6)), smoothstep(68., 70., rb));
  c = mix(c, base, cover(rb - 75.));

  vec2 q = rot(-arm) * b;
  c *= 1. - .62 * smoothstep(13., -9., armShape(rot(-arm) * (b - vec2(11, 16))));

  // Counterweight.
  vec2 w = q - vec2(0, -82);
  float dw = box(w, vec2(27, 33), 6.);
  if (dw < 2.) {
    vec3 n = tube(vec2(w.x, 0.), 28.);
    n.xy = rot(arm) * n.xy;
    vec3 heavy = metal(n, vec3(.3, .31, .34));
    heavy *= abs(w.y) > 20. ? .75 + .4 * step(.5, fract(w.x * .22)) : 1.;
    heavy *= 1. - .6 * smoothstep(1.6, .4, abs(abs(w.y) - 20.));
    c = mix(c, heavy, cover(dw));
  }
  // Tube.
  vec2 across = wand(q);
  float dt = length(across) - 7.;
  if (dt < 2.) {
    vec3 n = tube(across, 7.);
    n.xy = rot(arm) * n.xy;
    c = mix(c, metal(n, vec3(.88, .9, .93)), cover(dt));
  }
  // Headshell and cartridge.
  vec2 h = shell(q);
  float lift = length(onLine(h, vec2(18, 50), vec2(40, 62))) - 2.4;
  c = mix(c, metal(vec3(0, -.35, .937), vec3(.7)), cover(lift));
  float dh = box(h - vec2(0, 36), vec2(21, 44), 6.);
  if (dh < 2.) {
    float bevel = smoothstep(-5., 0., dh);
    vec2 out_ = rot(arm + .2094) * normalize((h - vec2(0, 36)) / vec2(21, 44) + .0001);
    vec3 n = normalize(vec3(out_ * bevel, 1.));
    vec3 head = vec3(.028, .029, .033) + .3 * bevel * pow(max(dot(n, H), 0.), 14.) + .02 * smoothstep(60., 0., h.y);
    head = mix(head, glow * .55, cover(box(h - vec2(0, 62), vec2(12, 11), 2.)));
    head = mix(head, metal(tube(h - vec2(-11, 22), 4.), vec3(.8)), cover(length(h - vec2(-11, 22)) - 3.6));
    head = mix(head, metal(tube(h - vec2(11, 22), 4.), vec3(.8)), cover(length(h - vec2(11, 22)) - 3.6));
    c = mix(c, head, cover(dh));
  }
  vec3 collar = tube(vec2(h.x, 0.), 11.);
  c = mix(c, metal(collar, vec3(.6)), cover(box(h - vec2(0, -7), vec2(10, 8), 2.)));
  // Bearing cap.
  c *= 1. - .5 * smoothstep(48., 32., length(b - vec2(4, 6))) * step(36., rb);
  vec3 cap = metal(normalize(vec3(bd * smoothstep(26., 37., rb) * 1.2, 1.)), vec3(.7));
  cap += .3 * pow(1. - turned * turned, 50.) * step(rb, 28.) * smoothstep(3., 10., rb);
  cap *= 1. - .5 * smoothstep(1.5, .3, abs(rb - 28.));
  c = mix(c, cap, cover(rb - 37.));

  c = pow(clamp(c, 0., 1.), vec3(1. / 2.2)) + (hash(gl_FragCoord.xy * .017) - .5) / 255.;
  float alpha = cover(edge);
  result = vec4(c * alpha, alpha);
}
