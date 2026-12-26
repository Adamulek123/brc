# Changelog

## 0.1.0 · unreleased alpha

- Fit static GLBs and saved Blender scenes to mobile geometry, texture, packet and mesh-part budgets.
- Inspect, plan, optimize and verify assets through the CLI. Use JSON Lines or MCP for repeated agent tasks.
- Use the mobile preset with an existing project policy and follow the [agent guide](docs/agents.md).
- Install from a checkout on Windows or Linux x64 with `python scripts/kit.py --build`.
- Support glTF specular materials through a roughness approximation and test [30 more production props](docs/production-props.md).
- Build shared scene packs, compare reduced results with source renders and report failed views.
- Package an unsigned Windows x64 binary with Blender scripts, guides, a checksum and dependency notices.
- Check fine detail independently of whole-view scores and measure the first mount in desktop Studio.

The [production results](docs/production-results.md) document six remaining independent quality failures. Repeating cloth textures and transmissive materials need additional review. Preview checks cannot establish Roblox device performance.
