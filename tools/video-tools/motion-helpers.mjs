/**
 * Shared Playwright & SVG geometry helpers for PoE motion-graphic overlays.
 * Prevents broken image renders and eyeballed curve-intersection bugs (VID-15).
 */

/**
 * Wait for every <img> in the Playwright page to finish decoding and throw if any failed.
 * @param {import('playwright-core').Page} page
 * @param {string} label
 */
export async function assertAllImagesLoaded(page, label = 'scene') {
  const broken = await page.evaluate(async () => {
    const imgs = Array.from(document.images);
    await Promise.all(imgs.map((img) => (img.decode ? img.decode().catch(() => {}) : Promise.resolve())));
    return imgs.filter((img) => !img.complete || img.naturalWidth === 0).map((img) => img.src);
  });
  if (broken.length > 0) {
    throw new Error(`[motion-helpers] Broken images in ${label}: ${broken.join(', ')}`);
  }
}

/**
 * Evaluate a 2D cubic Bezier curve at parameter t in [0, 1].
 * @param {[number, number][]} pts Four control points [p0, p1, p2, p3]
 * @param {number} t
 * @returns {[number, number]}
 */
export function evalCubicBezier(pts, t) {
  const [p0, p1, p2, p3] = pts;
  const u = 1 - t;
  return [
    u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
    u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1],
  ];
}

/**
 * Numerically solve the closest intersection between two 2D cubic Bezier curves.
 * Use this instead of hand-estimating SVG intersection coordinates (VID-15).
 * @param {[number, number][]} curveA
 * @param {[number, number][]} curveB
 * @param {number} steps
 */
export function solveCubicBezierIntersection(curveA, curveB, steps = 800) {
  const ptsA = [];
  const ptsB = [];
  for (let i = 0; i <= steps; i++) {
    ptsA.push(evalCubicBezier(curveA, i / steps));
    ptsB.push(evalCubicBezier(curveB, i / steps));
  }
  let bestD = Infinity;
  let x = 0;
  let y = 0;
  let tA = 0;
  let tB = 0;
  for (let i = 0; i <= steps; i++) {
    for (let j = 0; j <= steps; j++) {
      const d = Math.hypot(ptsA[i][0] - ptsB[j][0], ptsA[i][1] - ptsB[j][1]);
      if (d < bestD) {
        bestD = d;
        x = (ptsA[i][0] + ptsB[j][0]) / 2;
        y = (ptsA[i][1] + ptsB[j][1]) / 2;
        tA = i / steps;
        tB = j / steps;
      }
    }
  }
  return { x: Number(x.toFixed(1)), y: Number(y.toFixed(1)), tA, tB, dist: Number(bestD.toFixed(4)) };
}
