# Give an agent a project budget

Run BRC in a writable project directory with trusted inputs. Keep the executable in a separate location on PATH. Create the policy once and review it with the game owner before committing it to the asset project.

```sh
brc doctor --json
brc init --json
brc inspect prop.glb --json
brc estimate prop.glb --profile tight --json
brc optimize prop.glb --profile tight --plan --json
brc optimize prop.glb --profile tight --brief --json > fit.json
brc explain fit.json --json
```

Only deliver the path in **result.selected.module** from a successful build. Run `brc verify PATH --json` on that module and validate it in an isolated client. A successful plan has no module. Read the exit code before using redirected output. If a repair is indicated, use [repair on a separate copy](automation.md) and rerun inspection on the new GLB.

## Fast drafts

Use `brc optimize prop.glb --target roblox-mobile --fast --json` or send `{"op":"optimize","input":"prop.glb","target":"roblox-mobile","fast":true}`. A named profile works too. Add `--plan` to inspect the search without building.

The draft skips the control render, comparison, adaptive GLB layout and normal transfer. It stops at the first standard candidate that fits every resource limit. It can still try smaller atlases or lower triangle targets. A saved Blender frame still needs extraction. Supplying a reference conflicts with fast mode.

Check `resource_passed` for budget compliance. A draft reports `visual: "disabled"`, `optimization.fast: true`, null `gate_passed` and null `selected.visual_passed` on success. A rejected draft exits 1 with no selection. Use the default mode to evaluate appearance.

## Limits

For a one-off GLB or Blender scene, use `brc optimize prop.glb --target roblox-mobile --plan --json`. Remove `--plan` to build. This target reads the local `standard` profile when a project file exists. With no file it uses the standard limits shown below. An invalid policy or a missing standard profile in an existing file stops the build. Do not mix `--profile` with `--target`.

`brc init` creates `brc.json` in the current directory and refuses to replace it. The version 1 defaults are examples. They match the three mobile benchmark budgets. Set project-specific limits by replacing numbers or adding a named object to `profiles`. All four fields are required for each profile. The default name is `standard`. There is no parent-directory lookup. Only `estimate` and `optimize` use this policy.

```json
{
  "version": 1,
  "profiles": {
    "compact": {"triangles":1500, "texture_bytes":98304, "packet_bytes":800000, "parts":12},
    "tight": {"triangles":3000, "texture_bytes":524288, "packet_bytes":1600000, "parts":12},
    "standard": {"triangles":6000, "texture_bytes":1310720, "packet_bytes":3200000, "parts":24}
  }
}
```

The first limit is the total near triangles, from 16 to 6,000. Texture bytes count decoded RGBA maps. Packet bytes count the serialized payload inside the Roblox module. Parts count runtime mesh chunks. The estimate shows how many full maps would fit by themselves at each atlas size. Uniform channels can use one texel. The actual build measures every limit and reports the SHA-256 of the policy file. Device memory, frame time, peak build memory and the enclosing XML file have separate costs.

`optimize` delegates to [fit](fit-glb.md). Use a static GLB or the saved frame of a trusted Blender scene. Pass `--reference ref.png` for an independent first lit comparison. Without a reference, `optimize` compares covered samples and lit color against a 512px compiler control. This keeps dark objects measurable. Brightness is an additional diagnostic that can be unavailable for an entirely dark control. Supplied references retain their own brightness and validity checks.

For GLBs, BRC tries adaptive texture allocation, attachment protection and normal transfer where eligible. If a candidate with baked normal maps fails, the search retries once without baking at the same size and triangle limit. The `normal_transfer` and `retried_without_transfer` fields refer to this texture step. The separate `glossy_normal_transfer` field reports a vertex normal correction that can also run on the retry. Plans label these conditional jobs. The `optimization` object records the strategy. Read `selected.decisions` for operations actually used and review flags for fine detail, transparency or borderline first views. These flags are prompts for inspection. A clear flag cannot guarantee fidelity. Run the [independent search](quality-search.md) before approving a prop. The manual `fit` defaults are unchanged.

### Packet limits

When only the packet is too large, automatic GLB optimization can make one retry at the same atlas size. This can preserve lettering that would blur when the atlas width halves. The retry needs a 128 or 256 pixel atlas, room for the materials at half that width, at least 64 triangles and 65,536 decoded texture bytes, and a packet cap of at most 3,200,000 bytes. It runs after any retry without normal transfer. Manual fits, supplied references, fast drafts, packs and Blender inputs keep their existing search.

`plan.packet_refit` describes this conditional trial. The optimizer estimates the fixed texture payload, reserves 3% of the remaining packet space and skips a target below 75% of the measured triangles. Usually the retry lowers the triangle target. For directional texture strips, it keeps the original mesh and rounds UVs to five decimal places before measuring and scoring the packet. This moves each coordinate by at most 0.0013 texels at 256 pixels. The trial reports `decisions.compact_uv`. The estimate changes no limits. Every candidate must pass the original resource and visual checks.

A passing retry competes with the first passing ordinary candidate. To keep the larger atlas it must reduce lit color error by at least 0.003 and 12%, with at most 0.003 loss in silhouette IoU. If only the retry passes, it wins. Look for `decisions.packet_refit` on the extra trial and `selected.decisions.packet_choice` for `texture` (retry) or `geometry` (ordinary winner) when a retry qualified. Only the winner gets a module. Check other angles and small features before delivery.

Exit 1 means measured rejection. Exit 2 means invalid input or an execution error. An absent score or null gate is unmeasured.

## Wire requests

Use `brc --json -` with one object on stdin or `brc --worker` with one object per line. Use the same working directory across calls. Keep the files stable until the answer arrives.

```jsonl
{"op":"init"}
{"op":"estimate","input":"prop.glb","profile":"tight"}
{"op":"optimize","input":"prop.glb","profile":"tight","plan":true}
{"op":"optimize","input":"prop.glb","profile":"tight","brief":true}
```

For several assets sharing one budget, pass an explicit [scene pack](pack.md). For individual limits across a batch, see [agent requests](agents.md).

## Clean old rejections

`brc clean --days 7 --json` lists old rejected mobile fits in the local `runs` directory. Only a numbered fit directory containing a single rejected mobile module manifest with a matching evidence path qualifies. Successful modules, controls, captures, benchmark runs, mixed directories and unrelated files stay in place. Review `result.directories` first. Supply the returned digest with `brc clean --days 7 --apply DIGEST --json` to remove that exact set. Any changed candidate list or content requires another dry run. Run cleanup with exclusive access to a trusted local directory. It deletes files individually and can partially complete if an I/O error occurs. This command is CLI only.
