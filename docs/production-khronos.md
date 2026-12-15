# Detailed static glTF sources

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
