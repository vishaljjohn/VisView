/* Photo editor — the rendering engine (WebGL 2). One shader does the whole pipeline, live, on the GPU:
   geometry (crop / straighten / perspective / flips) → portrait blur → detail (sharpen, noise) → light (white balance, exposure,
   shadows/highlights by brightness zone, Drama, clarity, dehaze, whites/blacks, contrast, brightness, highlight roll-off) →
   colour (saturation, vibrance, skin & sky, 8-band colour mixer, colour grading — in OKLab) → curves → effects (glow, vignette,
   grain). Local adjustments (subject / sky / brush / gradient masks) add to the global settings per pixel, like Lightroom masks.
   Every setting is "no change" at 0. The same renderer draws the preview and the full-size saved photo.
   Ideas from darktable (tone equalizer, colour balance, filmic roll-off), Filmulator (Drama: film-like dynamic range compression),
   PhotoDemon (curves, levels), Google Photos (the simple sliders). All code here is new. */
'use strict';

const EGL = (() => {

const VS = `#version 300 es
in vec2 p; void main(){ gl_Position = vec4(p, 0., 1.); }`;

const FS = `#version 300 es
precision highp float;
precision highp sampler2DArray;
uniform sampler2D uSrc;          // the (retouched) photo, sRGB, mipmapped
uniform sampler2D uLut;          // 256x1 curves (r,g,b)
uniform sampler2DArray uMasks;   // local adjustment masks (r), mipmapped
uniform sampler2D uPMask;        // portrait mask: 1 = subject (kept sharp)
uniform mat3 uM;                 // crop uv -> source uv
uniform vec4 uView;              // canvas px -> crop uv: (px - xy) / zw
uniform vec2 uCanvas, uSrcSize, uCropSize;
uniform vec4 uBg;
uniform float uLodClar, uLodTone, uOriginal;
uniform float uExposure, uBrightness, uContrast, uHighlights, uShadows, uWhites, uBlacks, uDrama;
uniform float uTemp, uTint, uSat, uVib, uSkin, uSky;
uniform float uClarity, uSharpen, uNoise, uDehaze;
uniform float uVignette, uVigMid, uVigFeather, uVigRound, uGrain, uGrainSize, uGlow, uFade;
uniform float uHslH[8], uHslS[8], uHslL[8];
uniform vec3 uGrade[3];          // shadows, midtones, highlights: (a, b, lightness) offsets
uniform float uGradeBal;
uniform float uPortrait;         // background blur radius as a fraction of the image size
uniform int uLayers;
uniform int uShowMask;            // paint this mask red (-1 none, 99 portrait)
uniform vec4 uLA[6], uLB[6], uLC[6];   // per layer: (exposure, contrast, saturation, warmth) (tint, clarity, shadows, highlights) (brightness, dehaze, sharpen, -)
out vec4 o;

vec3 s2l(vec3 c){ c = clamp(c, 0., 1.); return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c)); }
vec3 l2s(vec3 c){ c = max(c, 0.); return mix(c * 12.92, 1.055 * pow(c, vec3(1. / 2.4)) - 0.055, step(0.0031308, c)); }
float luma(vec3 c){ return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
vec3 toLab(vec3 c){
  vec3 l = vec3(dot(c, vec3(0.4122214708, 0.5363325363, 0.0514459929)), dot(c, vec3(0.2119034982, 0.6806995451, 0.1073969566)), dot(c, vec3(0.0883024619, 0.2817188376, 0.6299787005)));
  l = sign(l) * pow(abs(l), vec3(1. / 3.));
  return vec3(dot(l, vec3(0.2104542553, 0.7936177850, -0.0040720468)), dot(l, vec3(1.9779984951, -2.4285922050, 0.4505937099)), dot(l, vec3(0.0259040371, 0.7827717662, -0.8086757660)));
}
vec3 fromLab(vec3 c){
  vec3 l = vec3(c.x + 0.3963377774 * c.y + 0.2158037573 * c.z, c.x - 0.1055613458 * c.y - 0.0638541728 * c.z, c.x - 0.0894841775 * c.y - 1.2914855480 * c.z);
  l = l * l * l;
  return vec3(dot(l, vec3(4.0767416621, -3.3077115913, 0.2309699292)), dot(l, vec3(-1.2684380046, 2.6097574011, -0.3413193965)), dot(l, vec3(-0.0041960863, -0.7034186147, 1.7076147010)));
}
vec3 blurAt(vec2 uv, float lod){   // soft blur from the mipmaps (5 taps so it isn't blocky)
  vec2 d = exp2(lod) / uSrcSize * 0.7;
  return textureLod(uSrc, uv, lod).rgb * 0.36 + (textureLod(uSrc, uv + vec2(d.x, d.y), lod).rgb + textureLod(uSrc, uv - vec2(d.x, d.y), lod).rgb
       + textureLod(uSrc, uv + vec2(d.x, -d.y), lod).rgb + textureLod(uSrc, uv + vec2(-d.x, d.y), lod).rgb) * 0.16;
}
vec3 disc(vec2 uv, float r){   // lens-like background blur: a ring of samples at a matching mip level
  float lod = max(0., log2(max(r * max(uSrcSize.x, uSrcSize.y), 1.)) - 1.5);
  vec2 rr = r * vec2(1., uSrcSize.x / uSrcSize.y);
  vec3 s = textureLod(uSrc, uv, lod).rgb; float n = 1.;
  for (int i = 0; i < 12; i++) {
    float a = float(i) * 0.5236;
    vec2 q = uv + vec2(cos(a), sin(a)) * rr * 0.75;
    s += textureLod(uSrc, clamp(q, vec2(0.), vec2(1.)), lod).rgb; n += 1.;
  }
  for (int i = 0; i < 6; i++) {
    float a = float(i) * 1.0472 + 0.5;
    s += textureLod(uSrc, clamp(uv + vec2(cos(a), sin(a)) * rr * 0.35, vec2(0.), vec2(1.)), lod).rgb; n += 1.;
  }
  return s / n;
}
float band(float h, float c, float w){ float d = abs(mod(h - c + 180., 360.) - 180.); return d < w ? 0.5 + 0.5 * cos(3.14159265 * d / w) : 0.; }
float hash(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float vnoise(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y); }

void main(){
  vec2 px = vec2(gl_FragCoord.x, uCanvas.y - gl_FragCoord.y);
  vec2 cuv = (px - uView.xy) / uView.zw;
  if (cuv.x < 0. || cuv.y < 0. || cuv.x > 1. || cuv.y > 1.) { o = uBg; return; }
  vec3 hp = uM * vec3(cuv, 1.); vec2 uv = hp.xy / hp.z;
  if (uv.x < -0.001 || uv.y < -0.001 || uv.x > 1.001 || uv.y > 1.001) { o = uBg; return; }
  vec3 s = texture(uSrc, uv).rgb;
  if (uOriginal > 0.5) { o = vec4(s, 1.); return; }

  // ---- local adjustments: the masks add to the global settings
  float exposure = uExposure, contrast = uContrast, sat = uSat, temp = uTemp, tint = uTint, clarity = uClarity,
        shadows = uShadows, highlights = uHighlights, brightness = uBrightness, dehaze = uDehaze, sharpen = uSharpen;
  for (int i = 0; i < 6; i++) {
    if (i >= uLayers) break;
    float w = texture(uMasks, vec3(uv, float(i))).r;
    if (w <= 0.001) continue;
    exposure += uLA[i].x * w; contrast += uLA[i].y * w; sat += uLA[i].z * w; temp += uLA[i].w * w;
    tint += uLB[i].x * w; clarity += uLB[i].y * w; shadows += uLB[i].z * w; highlights += uLB[i].w * w;
    brightness += uLC[i].x * w; dehaze += uLC[i].y * w; sharpen += uLC[i].z * w;
  }

  // ---- portrait: blur what isn't the subject
  if (uPortrait > 0.) {
    float m = textureLod(uPMask, uv, 1.).r;
    float b = 1. - smoothstep(0.15, 0.85, m);
    if (b > 0.001) s = mix(s, disc(uv, uPortrait * b), b);
  }

  // ---- detail, on the photo's own pixels
  vec2 dx = dFdx(uv), dy = dFdy(uv);
  if (sharpen > 0.001 || uNoise > 0.001) {
    vec3 n1 = texture(uSrc, uv + dx).rgb, n2 = texture(uSrc, uv - dx).rgb, n3 = texture(uSrc, uv + dy).rgb, n4 = texture(uSrc, uv - dy).rgb;
    vec3 n5 = texture(uSrc, uv + dx + dy).rgb, n6 = texture(uSrc, uv - dx - dy).rgb, n7 = texture(uSrc, uv + dx - dy).rgb, n8 = texture(uSrc, uv - dx + dy).rgb;
    if (uNoise > 0.001) {   // edge-aware smoothing of brightness, stronger smoothing of colour noise
      float L = luma(s), sg = 0.015 + 0.12 * uNoise;
      vec3 acc = s; float wt = 1.;
      vec3 ns[8] = vec3[8](n1, n2, n3, n4, n5, n6, n7, n8);
      for (int i = 0; i < 8; i++) { float d = luma(ns[i]) - L; float w = exp(-d * d / (2. * sg * sg)) * (i < 4 ? 1. : 0.7); acc += ns[i] * w; wt += w; }
      vec3 sm = acc / wt;
      vec3 cb = blurAt(uv, 1.5 + 2. * uNoise);
      float Ls = luma(sm);
      vec3 chroma = mix(sm - Ls, cb - luma(cb), clamp(uNoise * 1.2, 0., 0.9));
      s = mix(s, vec3(Ls) + chroma, clamp(uNoise * 1.4, 0., 1.));
    }
    if (sharpen > 0.001) {
      vec3 bl = (n1 + n2 + n3 + n4) * 0.125 + (n5 + n6 + n7 + n8) * 0.0625 + s * 0.25;
      float d = luma(s) - luma(bl);
      d = clamp(d, -0.12, 0.12);   // no bright halos
      s = s + d * sharpen * 2.2;
    }
  }

  // ---- light (linear)
  vec3 c = s2l(s);
  vec3 wb = vec3(1. + 0.26 * temp, 1. - 0.18 * tint, 1. - 0.26 * temp);
  wb.g *= 1. + 0.04 * abs(temp);
  wb /= luma(wb);
  float ex = exp2(exposure * 2.);
  c *= wb * ex;
  vec3 big = s2l(blurAt(uv, uLodTone)) * wb * ex;
  vec3 mid = s2l(blurAt(uv, uLodClar)) * wb * ex;
  if (dehaze > 0.001) {
    float veil = min(min(big.r, big.g), big.b) * 0.85 * dehaze;
    c = (c - veil) / max(1. - veil, 0.05); big = (big - veil) / max(1. - veil, 0.05); mid = (mid - veil) / max(1. - veil, 0.05);
    sat += dehaze * 0.25;
  } else if (dehaze < -0.001) {
    c = mix(c, vec3(luma(big)) * 0.9 + 0.08, -dehaze * 0.45);
  }
  c = max(c, 0.);
  float Y = max(luma(c), 1e-6), Yb = max(luma(big), 1e-6), Ym = max(luma(mid), 1e-6);
  float ev = log2(Y / 0.18);
  float evs = log2(mix(Y, Yb, 0.6) / 0.18);   // smoothed: zones follow areas, not single pixels (keeps local contrast)
  float g = shadows * 1.7 * (1. - smoothstep(-6.5, -0.4, evs)) + highlights * 1.7 * smoothstep(-1.2, 2.6, evs);
  float loc = log2(Y / Yb), glob = log2(Yb / 0.18);
  g += uDrama * (-0.42 * glob + 0.65 * loc);                    // Drama: compress big areas, enhance local detail
  g += log2(Y / Ym) * clarity * 0.85 * exp(-ev * ev / 10.);     // Clarity: mid-size local contrast in the midtones
  float Yn = Y * exp2(g);
  // highlight roll-off when something pushed values past white
  float push = max(max(exposure, 0.) * 2. + max(contrast, 0.) + max(uWhites, 0.) + max(highlights, 0.) + max(shadows, 0.) * 0.5 + max(uDrama, 0.) * 0.5, 0.);
  if (push > 0.) {
    float t = 0.78, sh = t + (1. - t) * (1. - exp(-(Yn - t) / (1. - t)));
    Yn = mix(Yn, Yn > t ? sh : Yn, clamp(push * 2., 0., 1.));
  }
  // to display brightness for the "feel" sliders
  float D = pow(max(Yn, 0.), 1. / 2.2);
  float bp = -uBlacks * 0.07, wp = 1. - uWhites * 0.16;
  D = (D - bp) / max(wp - bp, 0.05);
  if (contrast > 0.) { float cd = clamp(D, 0., 1.); D = mix(D, cd * cd * (3. - 2. * cd), contrast * 0.9) + (D - cd); }
  else D = mix(D, 0.5 + (D - 0.5) * 0.45, -contrast);
  if (abs(brightness) > 0.) D = pow(max(D, 0.), exp2(-brightness * 0.75));
  if (uFade > 0.) D = D * (1. - uFade * 0.12) + uFade * 0.07;
  float Yo = pow(max(D, 0.), 2.2);
  float Yt = luma(c);
  c *= Yo / Y;
  c += vec3(max(Yo - luma(c), 0.)) * (1. - smoothstep(0., 0.002, Yt));   // pure blacks are scaled by zero: lift them as grey instead
  float mx = max(c.r, max(c.g, c.b));
  if (mx > 1.) { float yy = min(luma(c), 1.); c = vec3(yy) + (c - vec3(yy)) * (1. - yy) / max(mx - yy, 1e-4); }

  // ---- colour (OKLab)
  vec3 lab = toLab(max(c, 0.));
  float C = length(lab.yz), h = degrees(atan(lab.z, lab.y)); if (h < 0.) h += 360.;
  float skinW = band(h, 55., 38.) * smoothstep(0.015, 0.045, C) * (1. - smoothstep(0.16, 0.24, C));
  float skyW = band(h, 248., 42.) * smoothstep(0.02, 0.05, C);
  float hs = 0., ss = 1., ls = 0.;
  const float centers[8] = float[8](25., 60., 100., 145., 195., 250., 300., 345.);
  for (int i = 0; i < 8; i++) {
    float w = band(h, centers[i], 50.);
    if (w <= 0.) continue;
    hs += uHslH[i] * w * 28.; ss += uHslS[i] * w; ls += uHslL[i] * w * 0.16 * smoothstep(0.01, 0.07, C);
  }
  hs += uSkin * skinW * 9. - uSky * skyW * 6.;
  ss *= 1. + uSkin * skinW * 0.12 + uSky * skyW * 0.45;
  ls -= uSky * skyW * 0.04;
  float vib = 1. + uVib * (1. - smoothstep(0., 0.2, C)) * (1. - 0.65 * skinW) * (uVib > 0. ? 1.1 : 1.);
  float cs = max(0., (1. + sat) * ss * vib);
  float hr = radians(h + hs);
  vec2 ab = vec2(cos(hr), sin(hr)) * C * cs;
  float L = lab.x + ls;
  // colour grading: tint shadows / midtones / highlights
  float Lb = clamp(L + uGradeBal * 0.25, 0., 1.);
  float wS = (1. - Lb) * (1. - Lb), wH = Lb * Lb, wM = max(0., 1. - wS - wH);
  ab += uGrade[0].xy * wS + uGrade[1].xy * wM + uGrade[2].xy * wH;
  L += uGrade[0].z * wS + uGrade[1].z * wM + uGrade[2].z * wH;
  c = fromLab(vec3(L, ab));

  // ---- curves and effects (display)
  vec3 d3 = l2s(c);
  d3 = clamp(d3, 0., 1.);
  d3 = vec3(texture(uLut, vec2(d3.r * 0.99609 + 0.00195, 0.5)).r, texture(uLut, vec2(d3.g * 0.99609 + 0.00195, 0.5)).g, texture(uLut, vec2(d3.b * 0.99609 + 0.00195, 0.5)).b);
  if (uGlow > 0.) {
    vec3 gl = l2s(s2l(blurAt(uv, uLodClar + 1.)) * ex);
    vec3 br = clamp((gl - 0.55) / 0.45, 0., 1.);
    d3 = 1. - (1. - d3) * (1. - br * uGlow * 0.75);
    d3 = mix(d3, d3 * d3 * (3. - 2. * d3), uGlow * 0.15);
  }
  if (abs(uVignette) > 0.) {
    vec2 q = cuv - 0.5;
    float asp = uCropSize.x / uCropSize.y;
    q *= mix(vec2(1.), asp > 1. ? vec2(asp, 1.) : vec2(1., 1. / asp), uVigRound);
    float dd = length(q) * 1.414;
    float v = smoothstep(uVigMid, uVigMid + max(uVigFeather, 0.02), dd);
    if (uVignette < 0.) d3 *= 1. + uVignette * v * 0.9; else d3 = mix(d3, vec3(1.), uVignette * v * 0.8);
  }
  if (uGrain > 0.) {
    vec2 gp = cuv * vec2(uCropSize.x / uCropSize.y, 1.) * (2200. / (4. + uGrainSize * 18.));
    float n = (vnoise(gp) + vnoise(gp * 2.1 + 7.3) * 0.5) / 1.5 - 0.5;
    float yy = luma(d3);
    d3 += n * uGrain * 0.22 * (0.35 + 0.65 * (1. - abs(2. * yy - 1.)));
  }
  o = vec4(clamp(d3, 0., 1.), 1.);
  if (uShowMask >= 0) {
    float w = uShowMask == 99 ? textureLod(uPMask, uv, 1.).r : texture(uMasks, vec3(uv, float(uShowMask))).r;
    o.rgb = mix(o.rgb, vec3(1., 0.22, 0.28), w * 0.5);
  }
}`;

// ------------------------------------------------------------ 3x3 matrices (row-major arrays of 9)
const M3 = {
  mul(a, b) { const r = new Array(9); for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) r[i * 3 + j] = a[i * 3] * b[j] + a[i * 3 + 1] * b[3 + j] + a[i * 3 + 2] * b[6 + j]; return r; },
  inv(m) {
    const [a, b, c, d, e, f, g, h, i] = m, A = e * i - f * h, B = -(d * i - f * g), C = d * h - e * g, det = a * A + b * B + c * C;
    if (Math.abs(det) < 1e-12) return [1, 0, 0, 0, 1, 0, 0, 0, 1];
    return [A / det, -(b * i - c * h) / det, (b * f - c * e) / det, B / det, (a * i - c * g) / det, -(a * f - c * d) / det, C / det, -(a * h - b * g) / det, (a * e - b * d) / det];
  },
  apply(m, x, y) { const w = m[6] * x + m[7] * y + m[8]; return [(m[0] * x + m[1] * y + m[2]) / w, (m[3] * x + m[4] * y + m[5]) / w]; },
  rot(t) { const c = Math.cos(t), s = Math.sin(t); return [c, -s, 0, s, c, 0, 0, 0, 1]; },
  // homography that maps 4 points to 4 points (solve the 8x8 system)
  quad(src, dst) {
    const A = [], bb = [];
    for (let k = 0; k < 4; k++) {
      const [x, y] = src[k], [u, v] = dst[k];
      A.push([x, y, 1, 0, 0, 0, -u * x, -u * y]); bb.push(u);
      A.push([0, 0, 0, x, y, 1, -v * x, -v * y]); bb.push(v);
    }
    const n = 8;
    for (let c = 0; c < n; c++) {
      let p = c; for (let r = c + 1; r < n; r++) if (Math.abs(A[r][c]) > Math.abs(A[p][c])) p = r;
      [A[c], A[p]] = [A[p], A[c]]; [bb[c], bb[p]] = [bb[p], bb[c]];
      for (let r = 0; r < n; r++) if (r !== c) { const f = A[r][c] / A[c][c]; for (let k = c; k < n; k++) A[r][k] -= f * A[c][k]; bb[r] -= f * bb[c]; }
    }
    const x = bb.map((v, i) => v / A[i][i]);
    return [x[0], x[1], x[2], x[3], x[4], x[5], x[6], x[7], 1];
  },
};

// ------------------------------------------------------------ geometry: source ⇄ "straightened" space
// Everything is in source pixels, centred on the image centre. fwd: source → straightened; the crop is a rectangle there.
function geometry(r, W, H) {
  let F = [r.flipH ? -1 : 1, 0, 0, 0, r.flipV ? -1 : 1, 0, 0, 0, 1];
  let P = [1, 0, 0, 0, 1, 0, 0, 0, 1];
  const pv = (r.perspV || 0) / 100, ph = (r.perspH || 0) / 100;
  if (pv || ph) {
    const w = W / 2, h = H / 2, kv = pv * 0.3, kh = ph * 0.3;
    // vertical: top edge narrower (+) or wider (−); horizontal: left edge shorter (+) or taller (−)
    const src = [[-w, -h], [w, -h], [w, h], [-w, h]];
    const dst = [[-w * (1 - Math.max(kv, 0)) , -h * (1 - Math.max(kh, 0))], [w * (1 - Math.max(kv, 0)), -h * (1 - Math.max(-kh, 0))],
                 [w * (1 - Math.max(-kv, 0)), h * (1 - Math.max(-kh, 0))], [-w * (1 - Math.max(-kv, 0)), h * (1 - Math.max(kh, 0))]];
    P = M3.quad(src, dst);
    // keep the result filling the frame: scale back up to the original width/height
    const cs = dst.map(([x, y]) => M3.apply(P, x, y));
    const corners = src.map(([x, y]) => M3.apply(P, x, y));
    const sx = W / (Math.max(...corners.map(c => c[0])) - Math.min(...corners.map(c => c[0])));
    const sy = H / (Math.max(...corners.map(c => c[1])) - Math.min(...corners.map(c => c[1])));
    void cs;
    P = M3.mul([sx, 0, 0, 0, sy, 0, 0, 0, 1], P);
  }
  const ang = ((r.rot || 0) * 90 + (r.angle || 0)) * Math.PI / 180;
  const fwd = M3.mul(M3.rot(ang), M3.mul(P, F));
  const inv = M3.inv(fwd);
  const corners = [[-W / 2, -H / 2], [W / 2, -H / 2], [W / 2, H / 2], [-W / 2, H / 2]].map(([x, y]) => M3.apply(fwd, x, y));
  const xs = corners.map(c => c[0]), ys = corners.map(c => c[1]);
  return { fwd, inv, corners, bbox: { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) },
           qturn: ((r.rot || 0) % 2 + 2) % 2 };
}

// size of the image as it appears after quarter turns (before any fine straightening)
function turnedSize(r, W, H) { return ((r.rot || 0) % 2 + 2) % 2 ? [H, W] : [W, H]; }

// is a straightened-space point inside the photo?
function inside(g, W, H, x, y) { const [u, v] = M3.apply(g.inv, x, y); return u >= -W / 2 - 0.5 && u <= W / 2 + 0.5 && v >= -H / 2 - 0.5 && v <= H / 2 + 0.5; }

/** Shrink (never move off-centre) a crop {cx, cy, w, h} until it lies inside the photo. */
function fitCrop(g, W, H, cr) {
  const ok = (s) => { const w = cr.w * s / 2, h = cr.h * s / 2;
    return [[-w, -h], [w, -h], [w, h], [-w, h], [0, -h], [0, h], [-w, 0], [w, 0]].every(([x, y]) => inside(g, W, H, cr.cx + x, cr.cy + y)); };
  if (ok(1)) return cr;
  // first pull the centre in, then shrink
  let c = { ...cr };
  if (!inside(g, W, H, c.cx, c.cy)) { c.cx = 0; c.cy = 0; }
  let lo = 0, hi = 1;
  const okc = (s) => { const w = c.w * s / 2, h = c.h * s / 2;
    return [[-w, -h], [w, -h], [w, h], [-w, h]].every(([x, y]) => inside(g, W, H, c.cx + x, c.cy + y)); };
  for (let i = 0; i < 30; i++) { const m = (lo + hi) / 2; if (okc(m)) lo = m; else hi = m; }
  return { cx: c.cx, cy: c.cy, w: c.w * lo, h: c.h * lo };
}

/** The crop to use: the recipe's, or the whole (turned) photo, made to fit after straightening/perspective. */
function effectiveCrop(r, W, H, g) {
  g = g || geometry(r, W, H);
  const [tw, th] = turnedSize(r, W, H);
  const cr = r.crop ? { ...r.crop } : { cx: 0, cy: 0, w: tw, h: th };
  return fitCrop(g, W, H, cr);
}

/** crop uv (0..1) → source uv (0..1), as a 3x3 matrix in column-major order for GLSL. */
function cropToSrc(g, cr, W, H) {
  const C = [cr.w, 0, cr.cx - cr.w / 2, 0, cr.h, cr.cy - cr.h / 2, 0, 0, 1];
  const S = [1 / W, 0, 0.5, 0, 1 / H, 0.5, 0, 0, 1];
  const m = M3.mul(S, M3.mul(g.inv, C));
  return { rowMajor: m, colMajor: [m[0], m[3], m[6], m[1], m[4], m[7], m[2], m[5], m[8]] };
}

// ------------------------------------------------------------ curves → lookup table
function monotone(points) {   // monotone cubic interpolation (no overshoot), points sorted [[x,y],...]
  const p = points.slice().sort((a, b) => a[0] - b[0]);
  const n = p.length;
  if (n < 2) return x => x;
  const dx = [], dy = [], m = [];
  for (let i = 0; i < n - 1; i++) { dx.push(Math.max(p[i + 1][0] - p[i][0], 1e-6)); dy.push(p[i + 1][1] - p[i][1]); m.push(dy[i] / dx[i]); }
  const t = [m[0]];
  for (let i = 1; i < n - 1; i++) t.push(m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2);
  t.push(m[n - 2]);
  for (let i = 0; i < n - 1; i++) {
    if (m[i] === 0) { t[i] = t[i + 1] = 0; continue; }
    const a = t[i] / m[i], b = t[i + 1] / m[i], s = a * a + b * b;
    if (s > 9) { const k = 3 / Math.sqrt(s); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
  }
  return x => {
    if (x <= p[0][0]) return p[0][1];
    if (x >= p[n - 1][0]) return p[n - 1][1];
    let i = 0; while (i < n - 2 && x > p[i + 1][0]) i++;
    const h = dx[i], u = (x - p[i][0]) / h, u2 = u * u, u3 = u2 * u;
    return (2 * u3 - 3 * u2 + 1) * p[i][1] + (u3 - 2 * u2 + u) * h * t[i] + (-2 * u3 + 3 * u2) * p[i + 1][1] + (u3 - u2) * h * t[i + 1];
  };
}
const IDENT = [[0, 0], [1, 1]];
function isIdentCurve(c) { return !c || (c.length === 2 && c[0][0] === 0 && c[0][1] === 0 && c[1][0] === 1 && c[1][1] === 1); }
function buildLUT(curves, levels, filterCurve, fStrength) {
  const out = new Uint8Array(256 * 4);
  const fm = filterCurve ? monotone(filterCurve) : null;
  const master = monotone((curves && curves.rgb) || IDENT), cr = monotone((curves && curves.r) || IDENT),
        cg = monotone((curves && curves.g) || IDENT), cb = monotone((curves && curves.b) || IDENT);
  const lv = levels || { black: 0, white: 1, gamma: 1 };
  for (let i = 0; i < 256; i++) {
    let x = i / 255;
    if (fm) x = x + (fm(x) - x) * fStrength;
    x = Math.min(1, Math.max(0, (x - lv.black) / Math.max(lv.white - lv.black, 0.01)));
    if (lv.gamma && lv.gamma !== 1) x = Math.pow(x, 1 / lv.gamma);
    x = master(x);
    const cl = v => Math.round(Math.min(1, Math.max(0, v)) * 255);
    out[i * 4] = cl(cr(x)); out[i * 4 + 1] = cl(cg(x)); out[i * 4 + 2] = cl(cb(x)); out[i * 4 + 3] = 255;
  }
  return out;
}

// ------------------------------------------------------------ the renderer
const MASK_LAYERS = 6;
class Renderer {
  constructor(canvas, opts = {}) {
    this.canvas = canvas;
    const gl = canvas.getContext('webgl2', { premultipliedAlpha: false, preserveDrawingBuffer: !!opts.preserve, antialias: false, alpha: false });
    if (!gl) throw new Error('This Mac\'s graphics (WebGL 2) aren\'t available, so the editor can\'t run.');
    this.gl = gl;
    this.maxTex = gl.getParameter(gl.MAX_TEXTURE_SIZE);
    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error('shader: ' + gl.getShaderInfoLog(s)); return s; };
    const pr = gl.createProgram();
    gl.attachShader(pr, sh(gl.VERTEX_SHADER, VS)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FS)); gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw new Error('program: ' + gl.getProgramInfoLog(pr));
    this.pr = pr; gl.useProgram(pr);
    const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(pr, 'p'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    this.u = {};
    const n = gl.getProgramParameter(pr, gl.ACTIVE_UNIFORMS);
    for (let i = 0; i < n; i++) { const info = gl.getActiveUniform(pr, i); const name = info.name.replace(/\[0\]$/, ''); this.u[name] = gl.getUniformLocation(pr, info.name); }
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    this.tSrc = this._tex(0, true); this.tLut = this._tex(1, false); this.tMask = gl.createTexture(); this.tPMask = this._tex(3, true);
    gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D_ARRAY, this.tMask);
    gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.uniform1i(this.u.uSrc, 0); gl.uniform1i(this.u.uLut, 1); gl.uniform1i(this.u.uMasks, 2); gl.uniform1i(this.u.uPMask, 3);
    this.setLUT(buildLUT());
    this.setMasks([], 4, 4);
    this.setPortraitMask(null);
    this.W = 1; this.H = 1;
  }
  _tex(unit, mip) {
    const gl = this.gl, t = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, mip ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([255, 255, 255, 255]));
    return t;
  }
  /** the photo (an Image, ImageBitmap or canvas) */
  setSource(img) {
    const gl = this.gl;
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, this.tSrc);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, img);
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameterf(gl.TEXTURE_2D, 0x84FE /* TEXTURE_MAX_ANISOTROPY */, 1);
    this.W = img.width || img.naturalWidth; this.H = img.height || img.naturalHeight;
  }
  setLUT(data) { const gl = this.gl; gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, this.tLut); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, 256, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, data); }
  /** masks: array of Uint8Array (w*h), all the same size */
  setMasks(list, w, h) {
    const gl = this.gl;
    gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D_ARRAY, this.tMask);
    const n = Math.max(1, list.length);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.texImage3D(gl.TEXTURE_2D_ARRAY, 0, gl.R8, w, h, n, 0, gl.RED, gl.UNSIGNED_BYTE, null);
    list.forEach((m, i) => gl.texSubImage3D(gl.TEXTURE_2D_ARRAY, 0, 0, 0, i, w, h, 1, gl.RED, gl.UNSIGNED_BYTE, m));
    gl.generateMipmap(gl.TEXTURE_2D_ARRAY);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4);
    this.nMasks = list.length;
  }
  setPortraitMask(m, w, h) {
    const gl = this.gl;
    gl.activeTexture(gl.TEXTURE3); gl.bindTexture(gl.TEXTURE_2D, this.tPMask);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    if (m) gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, w, h, 0, gl.RED, gl.UNSIGNED_BYTE, m);
    else gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, 1, 1, 0, gl.RED, gl.UNSIGNED_BYTE, new Uint8Array([255]));
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4);
  }
  /** Draw. p: flattened parameters (see params()); view: {x,y,w,h} rectangle of the crop on the canvas, in canvas pixels. */
  draw(p, view, opts = {}) {
    const gl = this.gl, u = this.u, cv = this.canvas;
    gl.viewport(0, 0, cv.width, cv.height);
    gl.uniformMatrix3fv(u.uM, false, p.M);
    gl.uniform4f(u.uView, view.x, view.y, view.w, view.h);
    gl.uniform2f(u.uCanvas, cv.width, cv.height);
    gl.uniform2f(u.uSrcSize, this.W, this.H);
    gl.uniform2f(u.uCropSize, p.cropW, p.cropH);
    const bg = opts.bg || [0.07, 0.07, 0.075, 1];
    gl.uniform4f(u.uBg, bg[0], bg[1], bg[2], bg[3]);
    const big = Math.max(this.W, this.H);
    gl.uniform1f(u.uLodClar, Math.max(0, Math.log2(big * 0.012)));
    gl.uniform1f(u.uLodTone, Math.max(0, Math.log2(big * 0.045)));
    gl.uniform1f(u.uOriginal, opts.original ? 1 : 0);
    for (const k of ['uExposure', 'uBrightness', 'uContrast', 'uHighlights', 'uShadows', 'uWhites', 'uBlacks', 'uDrama', 'uTemp', 'uTint', 'uSat', 'uVib',
                     'uSkin', 'uSky', 'uClarity', 'uSharpen', 'uNoise', 'uDehaze', 'uVignette', 'uVigMid', 'uVigFeather', 'uVigRound', 'uGrain', 'uGrainSize',
                     'uGlow', 'uFade', 'uGradeBal', 'uPortrait'])
      if (u[k]) gl.uniform1f(u[k], p[k] || 0);
    gl.uniform1fv(u.uHslH, p.hslH); gl.uniform1fv(u.uHslS, p.hslS); gl.uniform1fv(u.uHslL, p.hslL);
    gl.uniform3fv(u.uGrade, p.grade);
    const nl = Math.min(MASK_LAYERS, this.nMasks || 0, (p.layers || []).length);
    gl.uniform1i(u.uLayers, nl);
    gl.uniform1i(u.uShowMask, opts.showMask == null ? -1 : opts.showMask);
    const A = new Float32Array(24), B = new Float32Array(24), Cc = new Float32Array(24);
    (p.layers || []).slice(0, nl).forEach((l, i) => { A.set(l.a, i * 4); B.set(l.b, i * 4); Cc.set(l.c, i * 4); });
    gl.uniform4fv(u.uLA, A); gl.uniform4fv(u.uLB, B); gl.uniform4fv(u.uLC, Cc);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
  dispose() { const ext = this.gl.getExtension('WEBGL_lose_context'); if (ext) ext.loseContext(); }
}

return { Renderer, M3, geometry, effectiveCrop, fitCrop, cropToSrc, turnedSize, inside, buildLUT, monotone, isIdentCurve, MASK_LAYERS };
})();
