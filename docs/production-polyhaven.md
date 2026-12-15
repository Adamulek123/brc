# Poly Haven production assets

These twelve opaque static models contain 727,598 triangles, 97 meshes and 48 JPEGs. They test dense geometry, narrow gaps, disconnected parts, high-resolution PBR textures and multiple materials. The [manifest](../assets/production/polyhaven.json) records the source pages, contributors, download URLs, byte lengths and SHA-256 digests.

[Poly Haven](https://polyhaven.com/license) releases the models and textures under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) and permits redistribution. The selection uses the [official API](https://polyhaven.com/our-api) to identify assets. The rebuild reads pinned asset files directly from the Poly Haven CDN.

## Reproduce the inputs

Run with Python 3.11 or later from the repository root. Only the standard library is required.

```sh
python scripts/production_polyhaven.py --fetch
python scripts/production_polyhaven.py
```

A clean fetch transfers 104,727,840 bytes and retains 104,650,224 bytes of GLBs in the ignored directory `.local/production/polyhaven/`. The first command repairs missing or modified GLBs in that directory. It verifies each source and the finished GLB before replacing a file. If upstream bytes change, verification fails. The second command checks the local files, mesh counts, image counts, material counts and triangle totals offline.

Each GLB starts with the published glTF 2.0 geometry buffer. The [packer](../scripts/production_polyhaven.py) appends the original JPEG streams in image order at four-byte boundaries, replaces image URIs with buffer views and emits a single binary GLB. The geometry, vertex attributes, textures, materials and scene transforms survive unchanged. The source pin for each file records the exact CDN URL, including cases where several texture resolutions share one geometry buffer.

## Selection and coverage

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
