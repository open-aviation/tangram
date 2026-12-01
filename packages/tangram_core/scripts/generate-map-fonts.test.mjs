import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { downloadFont, verifyFont, verifyHash } from "./generate-map-fonts.mjs";

const bytes = Buffer.concat([Buffer.from([0, 1, 0, 0]), Buffer.from("test-font")]);
const sha256 = createHash("sha256").update(bytes).digest("hex");
const font = {
  fontstack: "Test Regular",
  url: "https://example.invalid/font.ttf",
  sha256
};

async function temporaryCache(fn) {
  const dir = await mkdtemp(path.join(os.tmpdir(), "tangram-font-test-"));
  try {
    await fn(dir);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

test("checks content hashes and font signatures", () => {
  verifyFont(bytes, sha256, "test");
  assert.throws(() => verifyHash(bytes, "wrong", "test"), /SHA-256 mismatch/);
  const html = Buffer.from("<!DOCTYPE html>");
  assert.throws(() => verifyFont(html, sha256, "test"), /SHA-256 mismatch/);
  const htmlHash = createHash("sha256").update(html).digest("hex");
  assert.throws(() => verifyFont(html, htmlHash, "test"), /not a supported TTF/);
});

test("downloads verified bytes and reuses the cache without network", async () => {
  await temporaryCache(async dir => {
    let requests = 0;
    const fetcher = async url => {
      assert.equal(url, font.url);
      requests++;
      return new Response(bytes);
    };
    const file = await downloadFont(font, dir, fetcher);
    assert.deepEqual(await readFile(file), bytes);
    assert.equal(await downloadFont(font, dir, fetcher), file);
    assert.equal(requests, 1);
    await writeFile(file, "corrupt");
    await assert.rejects(downloadFont(font, dir, fetcher), /SHA-256 mismatch/);
    assert.equal(requests, 1);
  });
});

test("rejects HTTP errors and successful HTML without caching them", async () => {
  await temporaryCache(async dir => {
    await assert.rejects(
      downloadFont(font, dir, async () => new Response("missing", { status: 404 })),
      /HTTP 404/
    );
    await assert.rejects(
      downloadFont(font, dir, async () => new Response("<!DOCTYPE html>")),
      /SHA-256 mismatch/
    );
    await assert.rejects(readFile(path.join(dir, `${sha256}.ttf`)), { code: "ENOENT" });
  });
});

test("manifest sources and local licenses are pinned; stacks cover the style", async () => {
  const root = new URL("../", import.meta.url);
  const manifest = JSON.parse(await readFile(new URL("fonts/manifest.json", root)));
  const pkg = JSON.parse(await readFile(new URL("package.json", root)));
  assert.equal(pkg.devDependencies[manifest.generator], manifest.generatorVersion);
  for (const entry of manifest.fonts) {
    assert.match(entry.url, /githubusercontent\.com\/google\/fonts\/[a-f0-9]{40}\//);
    assert.match(entry.sha256, /^[a-f0-9]{64}$/);
    assert.match(
      entry.licenseUrl,
      /githubusercontent\.com\/google\/fonts\/[a-f0-9]{40}\//
    );
    verifyHash(
      await readFile(new URL(`fonts/${entry.license}`, root)),
      entry.licenseSha256,
      entry.license
    );
  }
  const style = JSON.parse(
    await readFile(new URL("src/tangram_core/assets/map_styles/radar-dark.json", root))
  );
  assert.equal(style.glyphs, "/map_fonts/{fontstack}/{range}.pbf");
  const stacks = new Set(manifest.fonts.map(entry => entry.fontstack));
  for (const layer of style.layers) {
    for (const stack of layer.layout?.["text-font"] ?? [])
      assert.ok(stacks.has(stack), stack);
  }
});
