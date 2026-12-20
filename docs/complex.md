# Full-detail reference models

The [locked manifest](../assets/complex/sources.json) pins each GLB by SHA-256 at Khronos glTF-Sample-Assets revision `e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea`. Follow the linked model names for the original sources and notices. Licenses below cover the corresponding adapted meshes, albedos and renders. [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) requires attribution and disclosure of changes. [CC0](https://creativecommons.org/publicdomain/zero/1.0/) is the public domain dedication.

| Case | Source | Reference triangles | Export triangles | Credit | License |
|---|---|---:|---:|---|---|
| tailoring | [Corset](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/Corset/README.md) | 18,324 | 8,599 | Microsoft, © 2017 UX3D | CC0 |
| sneaker | [MaterialsVariantsShoe](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/MaterialsVariantsShoe/README.md) | 22,700 | 8,599 | © 2021 Shopify | CC BY 4.0 |
| reflector | [TrafficCone](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/TrafficCone/README.md) | 8,512 | 8,512 | © 2024 hinndia. Asphalt 02 by Rob Tuytel, © 2020 PolyHaven (CC0), omitted with the roadway | CC BY 4.0 |
| barn | [AnisotropyBarnLamp](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/AnisotropyBarnLamp/README.md) | 10,203 | 8,598 | Eric Chadwick, © 2023 Wayfair, LLC | CC BY 4.0 |
| roadster | [ToyCar](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/ToyCar/README.md) | 108,936 | 8,597 | Guido Odendahl and Eric Chadwick, 2020 | CC0 |
| desk | [LightsPunctualLamp](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/LightsPunctualLamp/README.md) | 6,000 | 6,000 | © 2021 DGG | CC BY 4.0 |
| pouf | [SpecularSilkPouf](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/SpecularSilkPouf/README.md) | 81,280 | 8,600 | Eric Chadwick, © 2023 Wayfair, LLC | CC BY 4.0 |
| velvet | [GlamVelvetSofa](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/GlamVelvetSofa/README.md) | 4,196 | 4,196 | Eric Chadwick, © 2021 Wayfair, LLC | CC BY 4.0 |
| tufted | [SheenChair](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/SheenChair/README.md) | 39,936 | 8,596 | Eric Chadwick, © 2020 Wayfair, LLC | CC0 |
| damask | [ChairDamaskPurplegold](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/ChairDamaskPurplegold/README.md) | 9,984 | 8,589 | Eric Chadwick, © 2021 Wayfair | CC BY 4.0 |
| leather | [SheenWoodLeatherSofa](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/SheenWoodLeatherSofa/README.md) | 46,492 | 6,937 | Original by Fran Calvente, 2021 (CC0). Improvements by Eric Chadwick, © 2024 Darmstadt Graphics Group GmbH | CC BY 4.0 |

## What changed

Each model has five camera-relative orientations at one scale. The reference keeps all triangles of the selected objects. The reflector case takes the normal traffic cone on its own. It excludes the second cone, road and light source. The toy car includes its fabric base. The generator bakes node transforms, centers the assembly, rotates it and uses the same camera and material study on both paths.

- The first six cases use opaque base color with a 512 × 512 atlas and one tile per mesh. UVs are remapped to texel centers. They test UV seams, thin parts and occlusion. The atlas simplifies base color factors and ignores physical glass, reflections, anisotropy and imported lights.
- The other five isolate normal variation. They use normalized material tints and a fixed two-sided directional field. Cycles shades the original surfaces. The snapshot samples each reduced triangle once. The leather sofa and pouf show visible faceting. These cases measure geometry and shading transfer under this controlled field. Full glTF appearance remains untested.
- Above 8,600 triangles Blender applies a proportional decimation modifier only to exported geometry. Normal studies join coincident vertices before decimation to restore adjacency across UV seams. The reference renderer never sees these modifiers. Rust receives the evaluated mesh. Automatic mesh reduction inside Rust remains future work.
- Blender 4.5.17 LTS uses 32 HIP samples. Export each sample to a temporary linear EXR and sum in order before encoding the final opaque PNG. This avoids nondeterministic floating-point accumulation on the GPU. It affects offline fixture preparation only.

## Verification

Run `pwsh -File scripts/complex.ps1` for a fresh staged extraction and a byte and decoded-pixel comparison. Two independent builds on a Radeon RX 6700 XT matched all 116 files using this procedure. The 55 JSON snapshots matched exactly, as did decoded pixels in 55 PNG references and six albedos. Run `pwsh -File scripts/check.ps1 -Only complex -NoCache` for all 55 local predictions. The original source GLBs, temporary files and captures stay out of Git. The [Studio procedure](studio.md) covers a new target run. The ordinary suite includes this pack automatically.
