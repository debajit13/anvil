import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { chromium } from "@playwright/test";

const OUT = fileURLToPath(new URL("../public/icons/", import.meta.url));
const ANVIL = '<path d="M7 13h18l-3 4h-4l1 6h4v2H9v-2h4l1-6h-4z" fill="#fff"/>';
const tile = (inset, radius) =>
  `<rect x="${inset}" y="${inset}" width="${32 - 2 * inset}" height="${32 - 2 * inset}" rx="${radius}" fill="#3E5F90"/>`;
const centred = (scale) =>
  `<g transform="translate(16 16) scale(${scale}) translate(-16 -19)">${ANVIL}</g>`;
const ICONS = [
  ["icon-192.png", 192, tile(2, 7) + centred(0.95)],
  ["icon-512.png", 512, tile(2, 7) + centred(0.95)],
  ["maskable-512.png", 512, tile(0, 0) + centred(0.95)],
  ["apple-touch-icon.png", 180, tile(0, 0) + centred(1.05)],
];

const browser = await chromium.launch({ channel: "chrome" });
for (const [name, size, art] of ICONS) {
  const page = await browser.newPage({ viewport: { width: size, height: size } });
  await page.setContent(
    `<style>body{margin:0}svg{display:block}</style><svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 32 32">${art}</svg>`);
  writeFileSync(OUT + name, await page.screenshot({ omitBackground: true }));
  await page.close();
}
await browser.close();
