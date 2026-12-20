# Third-party notices

BRC's original code is distributed under the MIT license in LICENSE. The project license does not replace the terms for dependencies, models, textures or derived renders.

## Native binary

[Dependency licenses](notices/dependencies.txt) contains the copyright and permission notices for the locked Cargo graph, including build tools and platform-specific dependencies. The inventory includes meshoptimizer's C++ notice from the bundled header in meshopt. Where Cargo offers an MIT alternative this distribution includes the MIT terms. zlib-rs retains its Zlib license.

License texts come from the crates at the versions in Cargo.lock. Three crates omit license files in their published package. The corresponding upstream texts are [base64-simd and vsimd](https://github.com/Nugine/simd/blob/d74c030d9dc4f3cae02146d1f497ff62726ef09a/LICENSE) and [meshopt](https://github.com/gwihlidal/meshopt-rs/blob/67c589e166a41be6f7e1e41360ecd7cb02f0b9c9/LICENSE-MIT). Blender, Roblox Studio and gltfpack are separate programs and are not bundled.

## Source checkout and showcase

The following attribution documents live in the source checkout. Benchmark fixtures and showcase images are excluded from the native kit. Keep each adaptation with its credit, source, terms and description of changes.

- docs/library.md covers the Khronos library fixtures and docs/gallery comparison images.
- docs/edge-sources.md credits the six additional CC0 Poly Haven models. The images in docs/edge are Blender renders of packed sources and simplified, retextured modules.
- docs/complex.md covers the complex mesh and material fixtures.
- docs/rigs.md covers the rigged poses and animation fixtures.
- docs/production-khronos.md and docs/production-polyhaven.md identify the production models. docs/showcase/data.json includes per-image source links and authors. Drill Press by Viktor (Poly Haven) and Flight Helmet by Gary Hsu are CC0. StainedGlassLamp by Eric Chadwick © Wayfair 2021 is [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [Original and license](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/6927e3f720516e33929f0361d564a2c075f4b3d2/Models/StainedGlassLamp/LICENSE.md). The images are Blender renders of packed originals and simplified, retextured module reconstructions.
- docs/mobile-sources.md covers the separately fetched Kenney collection. docs/fabrics.md and docs/effects.md describe the generated examples.

Names and marks remain with their respective owners. BRC is an independent project.
