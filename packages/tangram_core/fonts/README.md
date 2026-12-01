# Radar-dark map fonts

MapLibre renders map labels from SDF glyph PBFs, not CSS web fonts or fonts installed
on the user's computer. The `text-font` stack name must match a generated stack.
The current radar-dark choices are **Noto Sans Regular** for city names and
**B612 Regular** for airport ICAO codes, runway designators and taxiway references.
Typography is still experimental.

## Generate and build

From the repository root, after `pnpm install --frozen-lockfile`:

```sh
pnpm --filter @open-aviation/tangram-core fonts:generate
pnpm --filter @open-aviation/tangram-core build
```

The core build runs generation automatically, including in CI and container builds.
Direct `vite build` invocations bypass this step; use the package build command.

`manifest.json` pins each Google Fonts source URL to a Git commit, its SHA-256,
variation axes, glyph range preset, and the generator version. The exact generator
and its dependencies are locked in `pnpm-lock.yaml`. To update a source, deliberately
update its URL, checksum and license provenance together. Sources and axes are fixed;
byte-identical output across different generator versions is not promised.

The script:

1. Downloads the source TTFs into `packages/tangram_core/.cache/map-fonts/`.
2. Verifies their SHA-256 and font signature, including on cache hits. HTML responses
   with a successful HTTP status are rejected, as are corrupt cached files.
3. Checks the committed licenses and generates glyphs using
   `maplibre-font-maker-node@0.5.0`.
4. Writes PBFs, generator cache manifests, source provenance and license notices into
   `packages/tangram_core/public/map_fonts/`.

Downloaded fonts and generated files are ignored by Git. Valid cached source fonts
allow subsequent generation without network access; the generator also checks its
cached output hashes. Delete the source cache to force downloads. To remove an old
font stack or start fresh, remove the generated `public/map_fonts/` directory and
run generation again. Unrecognized existing stack directories without generator
manifests are rejected by the generator rather than overwritten.

Vite copies the entire generated directory into `dist-frontend/map_fonts/`. The
frontend build then copies this into the Python package; the existing wheel include
rule covers `src/tangram_core/dist-frontend/**/*`. Distributions must contain these
assets and their notices. No font generation or external font request is required
at runtime. The radar-dark style requests `/map_fonts/{fontstack}/{range}.pbf` from
the application origin. Deployments under a URL prefix still need verification.

## Coverage and licensing

- **Noto Sans Regular:** variable font instantiated at `wdth=100`, `wght=400`;
  all 256 BMP ranges are generated. This requests coverage, not a guarantee that
  Noto Sans contains every BMP character. Supplementary-plane characters are not
  included.
- **B612 Regular:** static font; Latin ranges `0-255`, `256-511`, `512-767`.
  Only glyphs present in the font are included. Aviation identifiers normally use
  ASCII; this is not intended as a general multilingual font.

Both fonts are distributed under SIL Open Font License 1.1. The original copyright
and license texts are committed under `licenses/`, their provenance and checksums
are in `manifest.json`, and they are copied into distributed assets. The generated
PBFs are a format conversion; the source fonts' glyph designs are not modified.
Unused experimental Bold, Mono and condensed stacks are not part of this pipeline.

## Why local glyphs?

During style experiments, `fonts.openmaptiles.org` returned an HTML page with HTTP
200 instead of a glyph PBF. Status-only checks incorrectly suggested that fonts
were available. Self-hosting removes that font-service dependency and makes the
font sources explicit. Browser rendering, missing-glyph behavior and deployment
paths still need testing as part of the draft styling work.
