export type Rgb = { width: number; height: number; pixels: Uint8Array };
export type Box = [number, number, number, number];
export type Point = [number, number];

const MEAN = [.485, .456, .406];
const STD = [.229, .224, .225];
const FILL = [124, 116, 104];
const PILLOW_COEFFICIENT_SCALE = 2 ** 22;

export function roundEven(value: number) {
  const integer = Math.floor(value);
  return value - integer === .5 && integer % 2 === 0 ? integer : Math.round(value);
}

export function crop(image: Rgb, [left, top, right, bottom]: Box): Rgb {
  const width = right - left, height = bottom - top;
  const pixels = new Uint8Array(width * height * 3);
  for (let y = 0; y < height; y++) {
    const start = ((y + top) * image.width + left) * 3;
    pixels.set(image.pixels.subarray(start, start + width * 3), y * width * 3);
  }
  return { width, height, pixels };
}

function coefficients(source: number, destination: number, antialias: boolean, start: number, count: number) {
  const step = source / destination, radius = antialias ? Math.max(1, step) : 1;
  return Array.from({ length: count }, (_, i) => {
    const center = (start + i + .5) * step - .5;
    const begin = Math.max(0, Math.ceil(center - radius));
    const end = Math.min(source - 1, Math.floor(center + radius));
    const weights = Array.from({ length: end - begin + 1 }, (_, j) => 1 - Math.abs(begin + j - center) / radius);
    const total = weights.reduce((sum, value) => sum + value, 0);
    return { begin, weights: weights.map(value => antialias
      ? Math.round(value / total * PILLOW_COEFFICIENT_SCALE)
      : value / total) };
  });
}

export function resize(image: Rgb, scaledWidth: number, scaledHeight: number, antialias = true, region?: Box): Rgb {
  if (image.width === scaledWidth && image.height === scaledHeight) return region ? crop(image, region) : image;
  const [left, top, right, bottom] = region ?? [0, 0, scaledWidth, scaledHeight];
  const width = right - left, height = bottom - top;
  const xs = coefficients(image.width, scaledWidth, antialias, left, width);
  const ys = coefficients(image.height, scaledHeight, antialias, top, height);
  const firstRow = ys[0].begin;
  const lastRow = ys[height - 1].begin + ys[height - 1].weights.length;
  const intermediate = new Float32Array(width * (lastRow - firstRow) * 3);
  for (let y = firstRow; y < lastRow; y++) for (let x = 0; x < width; x++) {
    const { begin, weights } = xs[x];
    const i = ((y - firstRow) * width + x) * 3;
    for (let c = 0; c < 3; c++) {
      let total = 0;
      for (let k = 0; k < weights.length; k++) total += weights[k] * image.pixels[(y * image.width + begin + k) * 3 + c];
      intermediate[i + c] = antialias ? Math.round(total / PILLOW_COEFFICIENT_SCALE) : total;
    }
  }
  const pixels = new Uint8Array(width * height * 3);
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    const { begin, weights } = ys[y];
    for (let c = 0; c < 3; c++) {
      let total = 0;
      for (let k = 0; k < weights.length; k++) total += weights[k] * intermediate[((begin + k - firstRow) * width + x) * 3 + c];
      pixels[(y * width + x) * 3 + c] = Math.round(antialias ? total / PILLOW_COEFFICIENT_SCALE : total);
    }
  }
  return { width, height, pixels };
}

export function pad(image: Rgb, width: number, height: number, x: number, y: number, color = [0, 0, 0]): Rgb {
  const pixels = new Uint8Array(width * height * 3);
  if (color.some(Boolean)) for (let i = 0; i < pixels.length; i += 3) pixels.set(color, i);
  for (let row = 0; row < image.height; row++) {
    pixels.set(image.pixels.subarray(row * image.width * 3, (row + 1) * image.width * 3), ((row + y) * width + x) * 3);
  }
  return { width, height, pixels };
}

export function tensor(image: Rgb, mode: 'rgb' | 'nanodet' | 'yunet') {
  const area = image.width * image.height, data = new Float32Array(area * 3);
  const mean = (mode === 'rgb' ? MEAN : [103.53, 116.28, 123.675]).map(Math.fround);
  const std = (mode === 'rgb' ? STD : [57.375, 57.12, 58.395]).map(Math.fround);
  for (let c = 0; c < 3; c++) for (let i = 0; i < area; i++) {
    const value = image.pixels[i * 3 + (mode === 'rgb' ? c : 2 - c)];
    const scaled = mode === 'rgb' ? Math.fround(value / 255) : value;
    data[c * area + i] = mode === 'yunet' ? value : Math.fround(scaled - mean[c]) / std[c];
  }
  return data;
}

export function classifierInput(image: Rgb, mode: 'person' | 'scene') {
  if (mode === 'person') {
    // Pillow ImageOps.contain rounds the resized side before ImageOps.pad centers it.
    const longest = Math.max(image.width, image.height);
    const w = Math.max(1, roundEven(image.width / longest * 224));
    const h = Math.max(1, roundEven(image.height / longest * 224));
    return tensor(pad(resize(image, w, h), 224, 224, roundEven((224 - w) / 2), roundEven((224 - h) / 2), FILL), 'rgb');
  }
  const scale = 256 / Math.min(image.width, image.height);
  const w = Math.floor(image.width * scale + 1e-10), h = Math.floor(image.height * scale + 1e-10);
  const x = roundEven((w - 224) / 2), y = roundEven((h - 224) / 2);
  return tensor(resize(image, w, h, true, [x, y, x + 224, y + 224]), 'rgb');
}

export function emotieffFaceInput(image: Rgb) {
  if (image.width !== 224 || image.height !== 224 || image.pixels.length !== 224 * 224 * 3) {
    throw new Error('Hizalanmış yüz girdisi geçersiz.');
  }
  const area = 224 * 224;
  const data = new Float32Array(area * 3);
  // Match Python: normalize in float64 and cast only the final NCHW tensor.
  for (let channel = 0; channel < 3; channel++) {
    for (let i = 0; i < area; i++) {
      data[channel * area + i] = (image.pixels[i * 3 + channel] / 255 - MEAN[channel]) / STD[channel];
    }
  }
  return data;
}

export function alignFace(image: Rgb, points: Point[]): Rgb | null {
  const template: Point[] = [[74,95],[150,95],[112,138],[83,171],[141,171]];
  const center = (list: Point[]) => list.reduce(([x,y], [u,v]) => [x + u / 5, y + v / 5], [0,0]);
  const [x0,y0] = center(points), [u0,v0] = center(template);
  let dot = 0, cross = 0, norm = 0;
  points.forEach(([x,y], i) => {
    const sx = x - x0, sy = y - y0, ux = template[i][0] - u0, uy = template[i][1] - v0;
    dot += sx * ux + sy * uy; cross += sx * uy - sy * ux; norm += sx * sx + sy * sy;
  });
  if (norm <= 0) return null;
  const a = dot / norm, b = cross / norm, denominator = a * a + b * b;
  if (a <= 0 || Math.abs(Math.atan2(b, a)) > Math.PI / 3) return null;
  const tx = u0 - a * x0 + b * y0, ty = v0 - b * x0 - a * y0;
  const squared = points.reduce((sum, [x,y], i) => sum + (a*x-b*y+tx-template[i][0]) ** 2
    + (b*x+a*y+ty-template[i][1]) ** 2, 0);
  if (squared / 5 > 400) return null;
  const pixels = new Uint8Array(224 * 224 * 3);
  let covered = 0;
  const inside = (x: number, y: number) => x >= 0 && y >= 0 && x < image.width && y < image.height;
  const value = (x: number, y: number, c: number) => inside(x, y) ? image.pixels[(y * image.width + x) * 3 + c] : FILL[c];
  for (let y = 0; y < 224; y++) for (let x = 0; x < 224; x++) {
    const sx = (a*(x-tx)+b*(y-ty))/denominator, sy = (-b*(x-tx)+a*(y-ty))/denominator;
    if (inside(roundEven(sx), roundEven(sy))) covered++;
    const qx = roundEven(32*sx)/32, qy = roundEven(32*sy)/32;
    const l = Math.floor(qx), t = Math.floor(qy), fx = qx-l, fy = qy-t;
    for (let c = 0; c < 3; c++) pixels[(y*224+x)*3+c] = Math.round(
      (1-fy)*((1-fx)*value(l,t,c)+fx*value(l+1,t,c)) + fy*((1-fx)*value(l,t+1,c)+fx*value(l+1,t+1,c)));
  }
  return covered >= .70 * 224 * 224 ? { width: 224, height: 224, pixels } : null;
}
