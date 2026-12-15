"""Generate one self-contained page with relative, inspectable PNG and JSON links."""

from html import escape

STYLE = """
*{box-sizing:border-box}
:root{color-scheme:dark;--dim:#b3c5d8;--accent:#60dfc2;--line:#2c3b4e;--pad:clamp(16px,4vw,60px)}
body{margin:0;background:#0e151f;color:#f3f5fc;font:16px/1.53 system-ui,sans-serif}
main{max-width:1310px;margin:auto;padding:0 var(--pad) 80px}
header{padding-top:48px}
h1,h2,h3,p,figure{margin:0}
h1{font-size:clamp(32px,5vw,67px);line-height:1.04;letter-spacing:-.05em;margin:28px 0 16px}
h2{font-size:clamp(26px,3vw,38px);letter-spacing:-.03em}
h3{font-size:18px;margin-top:24px}
p{color:var(--dim);max-width:86ch;margin:10px 0}
a,summary,.pass{color:var(--accent)}
a{text-underline-offset:4px}
a:hover,summary:hover{color:white}
nav,.heading{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
nav{justify-content:space-between;margin:26px 0}
nav a,.caps,small,b{font-size:13px;font-weight:650;letter-spacing:.045em}
.caps,small,b{color:var(--accent);text-transform:uppercase}
.miss{color:#ffae85}
nav a{padding:9px 13px;border:1px solid var(--line);border-radius:8px;text-decoration:none}
nav a:hover{background:#263647}
section,footer{margin-top:42px;border-top:1px solid var(--line);padding-top:26px}
.heading b{margin-left:auto}
.grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:6px;margin:22px 0 8px}
.grid.raw{grid-template-columns:repeat(3,minmax(0,1fr));max-width:860px}
img{display:block;width:100%;height:auto;border-radius:8px;background:#171f2b}
figcaption{font-size:14px;text-align:center;padding:8px 0;color:var(--dim)}
.table{overflow:auto}
table{width:100%;white-space:nowrap;font-size:14px;font-variant-numeric:tabular-nums;border-collapse:collapse}
th,td{text-align:right;font-weight:500;padding:12px 10px;border-bottom:1px solid var(--line)}
thead th{color:var(--dim);font-size:13px}
th:first-child{text-align:left;padding-left:0}
td:last-child{padding-right:0}
details{margin-top:18px;background:#171f2b;padding:12px 18px;border-radius:8px}
summary{cursor:pointer;font-size:15px}
pre{overflow:auto;padding:16px;background:#171f2b;border-radius:8px;font-size:14px}
.legend{display:inline-block;width:90px;height:10px;background:linear-gradient(90deg,#171f2b,#5946b0,#ce4381,#fb8d45,#fff38b);border-radius:4px}
@media(max-width:820px){
.grid,.grid.raw{grid-template-columns:repeat(2,minmax(0,1fr))}
.grid figure:first-child{grid-column:span 2;width:60%;justify-self:center}
nav{justify-content:start;gap:6px}
nav a{padding:8px}
}
"""


def figure(name, tag, title):
    path = f"images/{name}_{tag}.png"
    return f"""<figure><a href="{path}"><img width="448" height="448" src="{path}"
    alt="{name} · {title}" loading="lazy"></a><figcaption>{title}</figcaption></figure>"""


def table_row(title, row):
    info = row["evidence"]
    status = "Pass" if row["passed"] else "Miss"
    reduce = row.get("reduce")
    cost = f"{reduce['median_ms']:,.0f}" if reduce else "—"
    peak = f"{reduce['max_peak_bytes'] / 2**20:.1f} / " if reduce else "— / "
    return f"""<tr><th scope="row">{title}</th>
      <td>{info["module_triangles"]:,}</td><td>{info["texture_rgba_bytes"] / 1024:.0f}</td>
      <td>{min(row["silhouettes"]["ious"]):.5f}</td><td>{max(row["color"]["colors"]):.5f}</td>
      <td>{cost}</td><td>{row["module"]["median_ms"]:,.0f}</td>
      <td>{row["median_pipeline_ms"]:,.0f}</td>
      <td>{peak}{row["module"]["max_peak_bytes"] / 2**20:.1f}</td>
      <td class="{status.lower()}">{status}</td></tr>"""


def card(report, name, label, methods):
    row = report["results"][name + "_brc"]
    ev = row["evidence"]
    source = report["source_rgba_bytes"][name]
    status = "Pass" if row["passed"] else "Miss"
    headers = [
        "Reducer",
        "Tris",
        "Maps KiB",
        "Min IoU",
        "Max error",
        "Reduce ms",
        "BRC ms",
        "Total ms",
        "Peak MiB¹",
        "Result",
    ]
    headings = "".join(f'<th scope="col">{h}</th>' for h in headers)
    rows = "".join(
        table_row(label, report["results"][name + "_" + k])
        for k, label in methods.items()
    )
    rev = escape(report["source_revision"])
    link = f"https://github.com/KhronosGroup/glTF-Sample-Assets/blob/{rev}/Models/{name}/README.md"
    return f"""
    <section id="{name}">
      <div class="heading"><h2>{label}</h2><b class="{status.lower()}">BRC · {status}</b></div>
      <p>Direct BRC &nbsp; {row["source_triangles"]:,} → {ev["module_triangles"]:,} triangles
      &nbsp; · &nbsp; {source / 2**20:.0f} MiB → {ev["texture_rgba_bytes"] / 1024:.0f} KiB in RGBA maps
      ({source / ev["texture_rgba_bytes"]:.1f}× smaller)</p>
      <div class="grid">
         {figure(name, "original", "Original GLB")}
         {figure(name, "blender", "Decimate + BRC")}
         {figure(name, "gltfpack", "gltfpack + BRC")}
         {figure(name, "brc", "Direct BRC")}
         {figure(name, "error", "Direct BRC error ×4")}
      </div>
      <div class="table" tabindex="0" role="region" aria-label="{label} benchmark results">
      <table><thead><tr>{headings}</tr></thead><tbody>{rows}</tbody></table>
      </div>
      <details>
      <summary>Inspect the reduced GLBs before BRC packs their textures</summary>
      <div class="grid raw">
         {figure(name, "original", "Original GLB")}
         {figure(name, "blender_raw", "Blender Decimate")}
         {figure(name, "gltfpack_raw", "gltfpack")}
      </div>
      <p>Both GLBs keep the source texture resolution. The comparison above measures the final mobile modules after all three routes go through the same map packing step. BRC reduces the original directly, without writing an intermediate GLB.</p>
      <a href="{link}">Source and credits</a> · <a href="#method">Reproduce this row</a>
      </details>
    </section>
"""


def page(report, labels, methods):
    rows = report["results"].values()
    passes = sum(r["passed"] for r in rows)
    geom = sum(r["geometry_passed"] for r in rows)
    nav = "".join(f'<a href="#{n}">{title}</a>' for n, title in labels.items())
    cards = "".join(card(report, n, label, methods) for n, label in labels.items())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mobile asset comparison · BRC</title><style>{STYLE}</style></head>
<body><main id="top"><header><span class="caps">BRC &nbsp; / &nbsp; Mobile asset comparison &nbsp; / &nbsp; 128 px maps</span>
<h1>Where does the detail go?</h1>
<p>Four textured models, three reducers and a ceiling of 3,000 triangles. <strong>{geom} of 12 modules passed geometry. {passes} passed both geometry and base color.</strong> Look closely at the lettering and grille on the boom box.</p>
<p>The images are Blender Cycles renders of the original and the decoded modules. The scores come from five separate views. These results cover offline conversion only. Roblox Studio and phone rendering remain untested here.</p>
<nav>{nav}<a href="#method">Method &amp; commands</a><a href="measurements.json">Raw JSON ↗</a></nav>
<p><span class="legend"></span> &nbsp; Dark pixels match the source. Yellow marks a mean RGB difference of at least 25%. Open any image for full resolution.</p>
</header>{cards}
<footer id="method">
<h2>How to read the comparison</h2>
<p>Blender Decimate and gltfpack 1.3 reduce geometry first. Each reduced GLB then passes through BRC with a 6,000-triangle allowance. The geometry check rejects any further change in count, any reduction above 3,000 triangles or any of five silhouette overlaps below 0.95. Direct BRC reduces the original to the 3,000-triangle target during module creation.</p>
<h3>What passes</h3>
<p>All five independent views must also reach 0.95 silhouette overlap in the color check, with mean absolute base-color error no greater than 0.060 across pixels visible in both images. This check compares the original GLB with the module’s ColorMap. It excludes lighting, reflections and emission. Failure examples remain visible. These builds used a fixed atlas, outside the automatic fitter.</p>
<h3>What the images show</h3>
<p>Blender imports each GLB and uses the same camera and three area lights as the reconstructed module. The reconstruction uses packed geometry, normals, UVs and material maps on a Principled shader. The heatmap uses mean absolute display RGB difference from the original, multiplied by four and clipped. It includes lighting and sampling differences and does not determine the verdict.</p>
<h3>Timing and memory</h3>
<p>¹ Peak MiB gives separate maximum process working sets for reduction / BRC on Windows across three cold launches per route. Each timing column shows its own median in milliseconds. Total uses each trial’s sum, including process startup and I/O. Rendering and quality checks are separate. Treat these as local observations. Background load and filesystem caches were uncontrolled.</p>
<p>Texture sizes count each distinct source image used by a material as four bytes per texel and compare that with packed RGBA maps, including one-pixel constants. These are storage estimates. They exclude mipmaps, GPU formats, object overhead and all other client allocations.</p>
<h3>Rebuild all images and scores</h3>
<p>From the checkout on Windows, use Python 3.11+, Pillow, NumPy, Blender 4.5 and a release toolchain. Set BLENDER to the executable if needed. Choose a fresh gallery directory.</p>
<pre>cargo build --release --locked --bin brc
python -B scripts/mobile_compare.py --fetch --trials 3 --keep
python -B scripts/gallery.py .local/mobile/compare .local/my-gallery</pre>
<p>Original GLBs from Khronos glTF Sample Assets. WaterBottle, BoomBox and BarramundiFish © 2017 Public, Microsoft. Lantern © 2017 Microsoft, sbtron.
<a href="https://creativecommons.org/publicdomain/zero/1.0/">CC0 1.0</a>. Individual notices are linked beneath each comparison.</p>
<a href="measurements.json">Scores, hashes and raw samples</a> · <a href="#top">Back to top ↑</a>
</footer></main></body></html>"""
