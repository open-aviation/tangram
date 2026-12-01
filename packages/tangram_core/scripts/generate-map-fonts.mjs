import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile, copyFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { buildFonts } from "maplibre-font-maker-node";

const packageRoot = fileURLToPath(new URL("../", import.meta.url));
const fontsRoot = path.join(packageRoot, "fonts");
const cacheRoot = path.join(packageRoot, ".cache/map-fonts");
const output = path.join(packageRoot, "public/map_fonts");

export function verifyHash(bytes, expected, label) {
  const actual = createHash("sha256").update(bytes).digest("hex");
  if (actual !== expected) {
    throw new Error(`${label}: SHA-256 mismatch (expected ${expected}, got ${actual})`);
  }
}

// A successful HTTP response may still be an HTML landing page, not a font.
export function verifyFont(bytes, expected, label) {
  verifyHash(bytes, expected, label);
  const signature = bytes.subarray(0, 4).toString("hex");
  if (!["00010000", "4f54544f", "74727565"].includes(signature)) {
    throw new Error(`${label}: not a supported TTF/OTF font`);
  }
}

export async function downloadFont(font, cacheDir, fetcher = fetch) {
  await mkdir(cacheDir, { recursive: true });
  const cachedPath = path.join(cacheDir, `${font.sha256}.ttf`);
  let bytes;
  try {
    bytes = await readFile(cachedPath);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  if (bytes) {
    // Fail on cache corruption instead of silently trusting or replacing it.
    verifyFont(bytes, font.sha256, font.fontstack);
    return cachedPath;
  }
  const response = await fetcher(font.url, {
    signal: AbortSignal.timeout(60_000)
  });
  if (!response.ok) {
    throw new Error(`${font.fontstack}: download failed (HTTP ${response.status})`);
  }
  bytes = Buffer.from(await response.arrayBuffer());
  verifyFont(bytes, font.sha256, font.fontstack);
  await writeFile(cachedPath, bytes);
  return cachedPath;
}

export async function generateMapFonts() {
  const manifestPath = path.join(fontsRoot, "manifest.json");
  const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
  const generatorPackage = JSON.parse(
    await readFile(
      path.join(packageRoot, "node_modules", manifest.generator, "package.json"),
      "utf8"
    )
  );
  if (generatorPackage.version !== manifest.generatorVersion) {
    throw new Error(`Expected ${manifest.generator}@${manifest.generatorVersion}`);
  }

  const fontstacks = [];
  for (const font of manifest.fonts) {
    const license = await readFile(path.join(fontsRoot, font.license));
    verifyHash(license, font.licenseSha256, font.license);
    fontstacks.push({
      font: await downloadFont(font, cacheRoot),
      fontstack: font.fontstack,
      ranges: font.ranges,
      axes: font.axes
    });
  }
  // The generator verifies cached PBF hashes and regenerates missing/changed files.
  const result = await buildFonts({ output, fontstacks });
  await mkdir(path.join(output, "licenses"), { recursive: true });
  for (const font of manifest.fonts) {
    await copyFile(path.join(fontsRoot, font.license), path.join(output, font.license));
  }
  await copyFile(manifestPath, path.join(output, "sources.json"));
  await copyFile(path.join(fontsRoot, "README.md"), path.join(output, "README.md"));
  return result;
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href
) {
  generateMapFonts().catch(error => {
    console.error(error);
    process.exitCode = 1;
  });
}
