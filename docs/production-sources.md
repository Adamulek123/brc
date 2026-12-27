# Production benchmark sources

## Poly Haven production assets

These twelve opaque static models contain 727,598 triangles, 97 meshes and 48 JPEGs. They test dense geometry, narrow gaps, disconnected parts, high-resolution PBR textures and multiple materials. The [manifest](../assets/production/polyhaven.json) records the source pages, contributors, download URLs, byte lengths and SHA-256 digests.

[Poly Haven](https://polyhaven.com/license) releases the models and textures under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) and permits redistribution. The selection uses the [official API](https://polyhaven.com/our-api) to identify assets. The rebuild reads pinned asset files directly from the Poly Haven CDN.

### Reproduce the inputs

Run with Python 3.11 or later from the repository root. Only the standard library is required.

```sh
python scripts/production_polyhaven.py --fetch
python scripts/production_polyhaven.py
```

A clean fetch transfers 104,727,840 bytes and retains 104,650,224 bytes of GLBs in the ignored directory `.local/production/polyhaven/`. The first command repairs missing or modified GLBs in that directory. It verifies each source and the finished GLB before replacing a file. If upstream bytes change, verification fails. The second command checks the local files, mesh counts, image counts, material counts and triangle totals offline.

Each GLB starts with the published glTF 2.0 geometry buffer. The [packer](../scripts/production_polyhaven.py) appends the original JPEG streams in image order at four-byte boundaries, replaces image URIs with buffer views and emits a single binary GLB. The geometry, vertex attributes, textures, materials and scene transforms survive unchanged. The source pin for each file records the exact CDN URL, including cases where several texture resolutions share one geometry buffer.

### Selection and coverage

The sample was handpicked for shape and material diversity before running the compiler. Each model has one flat scene. Counts use the indexed triangles of every mesh instance in that scene. Catalog polygon counts can refer to a different detail level. Eleven models use the published 2K textures. The chess set uses the 1K package to exercise nine images within the native importer's 96 MiB decoded RGB limit. The book set includes a grayscale JPEG roughness map. Keep that map unchanged when testing decoder compatibility.

| Original asset | Contributor | Triangles | Meshes | Images |
|---|---|---:|---:|---:|
| [Bananas](https://polyhaven.com/a/bananas) | Alexander Shulha | 46,868 | 5 | 3 |
| [Tree stump](https://polyhaven.com/a/tree_stump_02) | Rob Tuytel | 62,345 | 1 | 3 |
| [Dead tree trunk](https://polyhaven.com/a/dead_tree_trunk) | Rob Tuytel | 101,802 | 1 | 3 |
| [Drill press](https://polyhaven.com/a/drill_press_01) | Viktor | 58,526 | 13 | 3 |
| [Spinning wheel](https://polyhaven.com/a/spinning_wheel_01) | Sofia Pahaoja | 52,023 | 1 | 3 |
| [Fire hydrant](https://polyhaven.com/a/fire_hydrant) | Gonçalo Felício | 86,316 | 10 | 6 |
| [Concrete road barrier](https://polyhaven.com/a/concrete_road_barrier) | Amal Kumar | 60,928 | 1 | 3 |
| [Chess set](https://polyhaven.com/a/chess_set) | Riley Queen | 76,920 | 33 | 9 |
| [Tea set](https://polyhaven.com/a/tea_set_01) | James Ray Cock, Rico Cilliers, Jurita Burger | 40,296 | 10 | 3 |
| [Strawberry chocolate cake](https://polyhaven.com/a/strawberry_chocolate_cake) | Kuutti Siitonen | 27,054 | 1 | 3 |
| [Lion head](https://polyhaven.com/a/lion_head) | Tina | 47,214 | 1 | 3 |
| [Encyclopedia set](https://polyhaven.com/a/book_encyclopedia_set_01) | John Malcolm | 67,306 | 20 | 6 |

This is a fixed stress sample of static models. It excludes transparent foliage, animated rigs and live simulation. Results apply to these inputs and cannot estimate acceptance across the entire library.

## Khronos sample assets

Fetch and verify from the repository root with Python 3.11 or newer. The first command downloads missing or modified assets. The second runs offline. Both commands check every completed GLB against its byte count, SHA-256 and scene inventory.

```sh
python scripts/production_khronos.py --fetch
python scripts/production_khronos.py
```

The [source manifest](../assets/production/khronos.json) pins [glTF Sample Assets revision 6927e3f](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/6927e3f720516e33929f0361d564a2c075f4b3d2/Models) and the original source URLs. Inputs stay in ignored `.local/production/khronos/`. These 12 static, textured scenes were chosen before timing or scoring. They add geometry and material stress beyond the existing complex, library and surface sets. The goal was to cover real authoring patterns, including ones a direct importer may reject. The set is curated and cannot establish a typical success rate for the asset library.

The default scenes contain 2,076,676 triangle instances. Each mesh reference contributes all its triangle primitives, including repeated references. The chess set alone contributes 72% of that count. Compare per-model results alongside totals. The window tests optical materials at small geometry cost. SheenCloth is a saved textile shape without live cloth simulation. The table counts image resources and materials in the file, including those outside the default material configuration.

| Model | Triangles | Materials | Images | Source | Attribution | License |
|---|---:|---:|---:|---|---|---|
| ABeautifulGame | 1,499,072 | 15 | 33 | GLB | MaterialX Project © ASWF 2020, glTF conversion © Ed Mackey 2022 | CC BY |
| AntiqueCamera | 20,066 | 2 | 6 | GLB | Maximillan Kamps, UX3D 2018 | CC0 |
| CarConcept | 213,347 | 29 | 14 | GLB | Eric Chadwick © Darmstadt Graphics Group GmbH 2024 | CC BY |
| DiffuseTransmissionTeacup | 28,184 | 2 | 6 | GLB | Poly Haven and Eric Chadwick 2023 | CC0 |
| FlightHelmet | 94,722 | 6 | 15 | Packed | Gary Hsu, Maya conversion 2018 | CC0 |
| GlassBrokenWindow | 987 | 3 | 5 | GLB | Eric Chadwick © Wayfair 2023 | CC BY |
| GlassVaseFlowers | 14,036 | 3 | 4 | GLB | Eric Chadwick, vase, and Rico Cilliers, flowers, 2023 | CC0 |
| MosquitoInAmber | 14,349 | 3 | 5 | GLB | Loic Norgeot © Sketchfab 2018, refraction © Sketchfab 2019 | CC BY |
| PotOfCoals | 18,223 | 2 | 8 | GLB | Eric Chadwick © Darmstadt Graphics Group GmbH 2023 | CC BY |
| SciFiHelmet | 23,358 | 1 | 4 | Packed | Michael Pavlovic and Norbert Nopper, glTF conversion, 2017 | CC0 |
| SheenCloth | 115,200 | 1 | 5 | Packed | Microsoft 2020 | CC0 |
| StainedGlassLamp | 35,132 | 13 | 19 | Packed | Eric Chadwick © Wayfair 2021 | CC BY |

For GLB rows the file is the original upstream binary. Counts refer to that exact variant. Packed rows use 51 separately pinned files in total. The [fetcher](../scripts/production_khronos.py) assembles the original geometry buffer and compressed PNG or JPEG files in glTF image order with four-byte alignment. It replaces external file references with embedded buffer views and writes the binary container. No mesh processing, image recompression, material edits, or compiler runs occur during preparation. The final GLBs total 226,000,512 bytes.

License abbreviations link to [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) and [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). Each entry's `provenance` points to the pinned upstream license file. Preserve attribution and identify changes when redistributing adapted CC BY assets. Model licenses exclude associated trademarks. See the [UX3D mark notice](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/6927e3f720516e33929f0361d564a2c075f4b3d2/LICENSES/LicenseRef-LegalMark-UX3D.txt) for AntiqueCamera and [Khronos mark notice](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/6927e3f720516e33929f0361d564a2c075f4b3d2/LICENSES/LicenseRef-LegalMark-Khronos.txt) for CarConcept and PotOfCoals. No logo rights are granted for other uses.
