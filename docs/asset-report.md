# Read an optimize report

Run `brc optimize prop.glb --json` and open the HTML file named by `result.asset_report` relative to the project directory. Without `--json`, look for `asset_report` in the printed result. A single-file build creates it automatically, including with `--brief`. Windows users can open it in a browser directly from Explorer. No web server, Python installation or internet connection is needed. The report includes local paths, diagnostics and images. Review these before sharing it.

## Compare views

Choose a camera in **Before and after** or select its row under **Measured views**. Use **Overlay** to align the images and move the divider with the slider or arrow keys. Select **Overlay** again to restore the side-by-side view. The pixel dimensions describe the original images. The browser may scale them to fit the window.

- The lit view compares the compiler control or supplied reference with the fitted scene before encoding. A control can share import errors with the fit.
- With `--multi-angle`, the additional cameras compare opaque base color and silhouette against the decoded source GLB. The direction in brackets includes any edge-on fallback. A failed view can stop later checks. Missing views stay unconfirmed.
- Higher silhouette overlap (IoU) and lower color error are better. The report identifies the lowest overlap and highest color error separately. Lit and opaque views measure different aspects of the asset. Scores are rounded for display. Open **Original optimize response** for full precision and the other trials.
- A draft built with `--fast` has no visual comparison. Missing pixels never stand in for a visual check.

## Interpret the result

**Fit passed** means the requested compiler checks passed. Read the warnings, [verify the selected file](fit-glb.md) and check it in Studio. Inspect lettering, small fittings, glass, the rear and the underside. The report cannot establish the appearance of an imported GLB, the decoded module or the running game.

**No fit** means there is no deliverable. The report follows the candidate cited in the diagnosis, or the sole recovery check if there is no diagnosis. Otherwise it shows the first visually scored rejection, the first measured trial or the first rejection, in that order. Candidate indices start at zero and match the original JSON. If the cited trial lacks scores or matching images, the report says so. Keep every cap and the same scoring method when retrying. A recovery probe never becomes a selected file.

**Exit 2** keeps the original error without generating a report. Plans, directory builds, JSON requests on stdin, JSON Lines and MCP requests also skip report generation. If the HTML file cannot be saved, BRC keeps the original build result and writes a warning to stderr.

The HTML file lives in a separate directory under `runs`. The report embeds the optimizer response before the report path was added. It uses the pixels already scored, so it adds no trials or renders. Keep the report with your evidence if you clean up rejected manifests.

## Read the costs

Each resource shows the measured value against its cap. With automatic detail selection the triangle limit can be smaller at the current step. An earlier failure may leave later costs unmeasured.

**Files on disk** gives the byte lengths of the input file and any selected output. External source dependencies are separate. The packet cap applies to serialized scene data, including an equivalent packet for GLB export. The module wrapper adds file bytes. Decoded texture bytes count RGBA maps. Measure actual memory, GPU overhead and performance on the target device.
