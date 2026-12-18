import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const SRC = join(ROOT, "src");
const RADII = new Set(["0", "0px", "4px", "8px", "12px", "16px", "20px", "28px", "32px", "48px", "9999px"]);
const SPATIAL = new Set(["translate", "scale", "rotate", "border-radius", "clip-path", "grid-template-rows", "width", "height", "transform"]);
const EFFECTS = new Set(["color", "background-color", "opacity", "box-shadow", "fill", "border-color", "font-variation-settings"]);
const MAX_HEROES = 2;
const GENERATED = "m3e-tokens.css";

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

const problems = [];
const report = (path, line, text) => problems.push(`${relative(ROOT, path)}:${line}: ${text}`);

function lineOf(text, index) {
  return text.slice(0, index).split("\n").length;
}

function checkRadii(path, text) {
  for (const match of text.matchAll(/rounded(?:-[a-z]{1,2})?-\[/g)) {
    report(path, lineOf(text, match.index), "arbitrary rounded-[…] value; use the ten radius tokens");
  }
  if (!path.endsWith(".css")) return;
  for (const match of text.matchAll(/border(?:-[a-z]+)*-radius:\s*([^;]+);/g)) {
    for (const value of match[1].trim().split(/\s+/)) {
      if (!RADII.has(value)) report(path, lineOf(text, match.index), `radius ${value} is off the M3 scale`);
    }
  }
}

function checkTransitions(path, text) {
  if (!path.endsWith(".css")) return;
  for (const match of text.matchAll(/transition:\s*([^;]+);/g)) {
    for (const part of match[1].split(",")) {
      const words = part.trim().split(/\s+/);
      const property = words[0];
      const token = part.match(/var\(--(spatial|effects)-[a-z]+\)(?!-d)/);
      if (!token) continue;
      const kind = token[1];
      if (kind === "spatial" && EFFECTS.has(property)) {
        report(path, lineOf(text, match.index), `${property} animates on a spatial spring; use effects-*`);
      }
      if (kind === "effects" && SPATIAL.has(property)) {
        report(path, lineOf(text, match.index), `${property} animates on an effects spring; use spatial-*`);
      }
    }
  }
}

function checkColors(path, text) {
  if (!/\.(tsx|ts)$/.test(path)) return;
  for (const match of text.matchAll(/#[0-9a-fA-F]{3,8}\b/g)) {
    report(path, lineOf(text, match.index), `hex color ${match[0]} in a component; use a color role`);
  }
}

function checkRemote(path, text) {
  for (const match of text.matchAll(/https?:\/\/[^\s"'`)]*(?:fonts|icons|\.woff2?|\.ttf|gstatic)[^\s"'`)]*/g)) {
    report(path, lineOf(text, match.index), `remote font or icon ${match[0]}; bundle it`);
  }
}

let heroes = 0;
const sources = [...files(SRC), join(ROOT, "index.html")];
for (const path of sources) {
  if (path.endsWith(GENERATED) || !/\.(tsx?|css|html)$/.test(path)) continue;
  const text = readFileSync(path, "utf8");
  checkRadii(path, text);
  checkTransitions(path, text);
  checkColors(path, text);
  checkRemote(path, text);
  heroes += (text.match(/data-hero=/g) ?? []).length;
}
if (heroes > MAX_HEROES) problems.push(`${heroes} components are marked hero; M3 allows ${MAX_HEROES}`);

if (problems.length) {
  console.error(`design check failed:\n${problems.map((p) => `  ${p}`).join("\n")}`);
  process.exit(1);
}
console.log(`design check passed (${sources.length} files, ${heroes} heroes)`);
