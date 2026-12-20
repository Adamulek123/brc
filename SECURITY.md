# Security and trust boundaries

BRC is a local tool for trusted asset workspaces. Treat source files, linked resources, Blender installations, project policies, scripts and generated Roblox modules as code or data that needs review. Use a disposable environment for unfamiliar assets. Disabling Blender auto-execution does not isolate native file parsers or linked files.

Give MCP a dedicated asset root with no credentials. Only invoke `brc_fit_blend` for trusted scenes and dependencies. Linked Blender resources may be outside the root. Review generated modules before insertion. Use a disposable place for testing.

## Reporting a problem

Use GitHub's private security advisory form on the repository if enabled. Otherwise contact the repository owner privately to arrange a reporting channel. Do not put sensitive examples or credentials in a public issue. Include the affected build, platform, entry point and smallest safe reproduction. Only the current development branch receives fixes during the alpha.
