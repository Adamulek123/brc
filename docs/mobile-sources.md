# Mobile GLB corpus

The [manifest](../assets/mobile/sources.json) pins 200 static, textured GLBs from six official Kenney archives. Kenney distributes the models and textures under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). Each archive includes a License.txt with the author, kit version and dedication.

## Fetch and verify

Run from the repository root with Python 3.11 or later. Only the standard library is required.

```sh
python scripts/mobile_assets.py --fetch
python scripts/mobile_assets.py
```

The first command downloads only kits with missing files. A clean fetch transfers about 24 MB of ZIP files and retains 9.4 MB in the ignored directory `.local/mobile/assets/`. The second command checks every pinned file offline. Both commands fail on an existing file with the wrong SHA-256. Inspect any mismatch before moving the affected file aside and fetching again.

The [fetcher](../scripts/mobile_assets.py) follows each official kit page's public download button to obtain a temporary URL. It verifies the whole ZIP before opening it and each requested member before writing it. A changed upstream archive fails verification. Preserve a verified local copy if you need to repeat the run after Kenney updates a kit.

Each model's `path` is relative to the repository root. Its `family` identifies the entry in `sources`. Append the original filename to the source's `prefix` to locate the GLB in the ZIP. Each kit keeps its own pinned `Textures/colormap.png` beside the GLBs at the relative URI used by the models. Keep the directory structure intact. The original GLBs require no conversion or external buffers.

## Fixed sample

| Official archive | Eligible | Selected |
| --- | ---: | ---: |
| [Car Kit 3.1](https://kenney.nl/assets/car-kit) | 45 | 36 |
| [City Kit Industrial 2.0](https://kenney.nl/assets/city-kit-industrial) | 37 | 37 |
| [Factory Kit 3.0](https://kenney.nl/assets/factory-kit) | 131 | 36 |
| [Fantasy Town Kit 2.0](https://kenney.nl/assets/fantasy-town-kit) | 167 | 36 |
| [Food Kit 2.0](https://kenney.nl/assets/food-kit) | 200 | 36 |
| [Mini Forest 1.0](https://kenney.nl/assets/mini-forest) | 19 | 19 |
| **Total** | **599** | **200** |

To reproduce the selection from the pinned archives, process kits in table order.

1. Enumerate `.glb` files under `Models/GLB format/`. Exclude stems beginning with `character-`, `kart-` or `weapon-` and the exact stem `oopi`.
2. Read the GLB JSON chunk. Skip files containing animations, skins or primitive morph targets. All remaining files reference the kit's color map.
3. Within each kit, sort by ascending SHA-256 of the original GLB bytes, breaking ties by ZIP member name. Take the first entries up to the table quota. Form the ID from the family slug, a hyphen and the lowercase filename stem.
4. Check for unique IDs, GLB hashes and binary chunk hashes. All 200 passed these checks. Each has a mesh primitive with UVs and a base color texture.

No compiler results influenced the sample. The quotas give the smaller kits substantial representation. These low-poly assets share one artist's palette-texture workflow, which limits conclusions about other art styles, large material maps or animated scenes.
