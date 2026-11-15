/* Speed cube training: sticker colour detection from camera frames or photos. */
(function (root) {
  'use strict';
  const COLORS = 'WYROGB';
  // Typical sticker colours under indoor light; replaced by the scanned centres once known.
  const DEFAULTS = {W:[225,225,220], Y:[220,210,40], R:[190,35,45], O:[240,120,35], G:[30,160,80], B:[25,85,190]};

  function toLab([r, g, b]) {
    const lin = v => { v /= 255; return v > 0.04045 ? ((v + 0.055) / 1.055) ** 2.4 : v / 12.92; };
    const [R, G, B] = [lin(r), lin(g), lin(b)];
    const x = (R * 0.4124 + G * 0.3576 + B * 0.1805) / 0.95047;
    const y = R * 0.2126 + G * 0.7152 + B * 0.0722;
    const z = (R * 0.0193 + G * 0.1192 + B * 0.9505) / 1.08883;
    const f = t => t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116;
    const [fx, fy, fz] = [f(x), f(y), f(z)];
    return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)];
  }
  // Lightness matters less than hue: shadows and glare change it a lot.
  function distance(a, b) {
    const p = toLab(a), q = toLab(b);
    return Math.hypot((p[0] - q[0]) * 0.5, p[1] - q[1], p[2] - q[2]);
  }
  function nearest(rgb, references = DEFAULTS) {
    let best = null, bestDistance = Infinity;
    for (const color of COLORS) {
      const d = distance(rgb, references[color] || DEFAULTS[color]);
      if (d < bestDistance) { best = color; bestDistance = d; }
    }
    return best;
  }
  /* Assign colours to all 54 samples so each colour is used exactly 9 times.
     samples[i] is [r,g,b] or null (not scanned); fixed maps facelet -> colour (centres).
     Closest matches are taken first, so a few odd readings cannot steal a whole colour. */
  function assignBalanced(samples, fixed = {}, references = DEFAULTS) {
    const result = Array(54).fill('?'), used = Object.fromEntries([...COLORS].map(c => [c, 0]));
    for (const [index, color] of Object.entries(fixed)) { result[index] = color; used[color]++; }
    const pairs = [];
    samples.forEach((rgb, index) => {
      if (!rgb || result[index] !== '?') return;
      for (const color of COLORS) pairs.push([distance(rgb, references[color] || DEFAULTS[color]), index, color]);
    });
    pairs.sort((a, b) => a[0] - b[0]);
    for (const [, index, color] of pairs) {
      if (result[index] === '?' && used[color] < 9) { result[index] = color; used[color]++; }
    }
    return result;
  }
  /* Average colour of each of the 3x3 cells inside a square region of an image.
     ctx is a 2D canvas context holding the frame; box = {x, y, size}. */
  function sampleGrid(ctx, box) {
    const cell = box.size / 3, inner = Math.max(2, Math.floor(cell * 0.36)), out = [];
    for (let row = 0; row < 3; row++) for (let col = 0; col < 3; col++) {
      const cx = box.x + (col + 0.5) * cell, cy = box.y + (row + 0.5) * cell;
      const data = ctx.getImageData(Math.round(cx - inner / 2), Math.round(cy - inner / 2), inner, inner).data;
      let r = 0, g = 0, b = 0, n = 0;
      for (let k = 0; k < data.length; k += 4) { r += data[k]; g += data[k + 1]; b += data[k + 2]; n++; }
      out.push([r / n, g / n, b / n]);
    }
    return out;
  }
  function centerBox(width, height, fraction = 0.62) {
    const size = Math.min(width, height) * fraction;
    return {x: (width - size) / 2, y: (height - size) / 2, size};
  }
  const api = {COLORS, DEFAULTS, toLab, distance, nearest, assignBalanced, sampleGrid, centerBox};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.SpeedcubeScan = api;
})(typeof window !== 'undefined' ? window : globalThis);
