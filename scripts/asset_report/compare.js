"use strict"
const { result: r, images } = JSON.parse(document.getElementById("data").textContent)
const $ = id => document.getElementById(id)
const png = data => "data:image/png;base64," + data
const label = text => text.replaceAll("_", " ")
const fixed = x => x == null ? "—" : x.toFixed(5)
const main = $("report")
// Only fixed markup goes through the HTML parser. Paths and region labels are text.
main.innerHTML = `
<header><strong>BRC</strong><span>GLB review</span><span class="badge" id="status"></span></header>
<h1 id="files"></h1>
<p id="summary"></p><p id="issues"></p>
<nav id="views" aria-label="View"></nav>
<section>
  <div>
    <div class="controls"><div id="modes"></div><button id="reset">Reset zoom</button></div>
    <div id="stage">
      <div id="base"><img alt="Output" id="output"></div>
      <div id="cover"><img alt="Source" id="source"></div>
      <div id="divider"></div>
      <input id="wipe" aria-label="Source share" type="range" min="0" max="100" value="50">
    </div>
    <p id="caption"></p><p id="coordinates">Move over the image to read source pixel coordinates.</p>
    <p id="legend" hidden><b>Missing</b> · <b>Added</b> · <b>Color or depth change</b></p>
  </div>
  <aside>
    <div class="controls"><h2 id="name"></h2><span class="badge" id="verdict"></span></div>
    <p id="direction"></p>
    <table><thead><tr><th>Measure</th><th>Actual</th><th>Limit</th></tr></thead><tbody id="metrics"></tbody></table>
    <p id="counts"></p>
    <h3>Inspect detail</h3><div id="crops"></div>
  </aside>
</section>
<footer>CPU · Opaque base color · 512 × 512 · Source framing<br>
Lighting, reflections and Roblox rendering are outside this check.</footer>
<details><summary>File hashes, texture bindings and measurements</summary><pre id="raw"></pre></details>`
function button(parent, text, action) {
    const b = document.createElement("button")
    b.type = "button"
    b.textContent = text
    b.onclick = action
    $(parent).append(b)
    return b
}
function badge(id, ok) {
    $(id).textContent = ok ? "Pass" : "Fail"
    $(id).classList.toggle("fail", !ok)
}
function select(parent, index) {
    Array.from($(parent).children).forEach((el, i) => el.setAttribute("aria-pressed", i === index))
}
badge("status", r.gate_passed)
const filename = file => file.path.split(/[\\/]/).pop()
$("files").textContent = filename(r.source) + "  →  " + filename(r.output)
$("summary").textContent = [r.source, r.output].map(f => f.triangles.toLocaleString()).join(" → ") +
    " triangles  ·  " + r.views.filter(v => v.passed).length + " of 5 views passed"
$("issues").textContent = [
    r.failed_checks.length ? "Failed checks • " + r.failed_checks.map(label).join(", ") : "",
    r.missing_maps.length ? "Bindings absent in output • " + r.missing_maps.map(label).join(", ") : ""
].filter(Boolean).join("   /   ")
$("raw").textContent = JSON.stringify(r, null, 2)
let index, mode = 0
const modes = ["Wipe", "Source", "Output", "Heatmap"]
const captions = ["Source on left, output on right. Drag or use arrow keys to move the divider.",
    "Source only", "Output only", "Brighter pixels indicate larger differences."]
function display(i) {
    mode = i
    select("modes", i)
    $("output").src = png(images[index][i === 3 ? 2 : 1])
    $("cover").hidden = i > 1
    $("wipe").hidden = $("divider").hidden = i !== 0
    $("legend").hidden = i !== 3
    $("caption").textContent = captions[i]
    $("stage").style.setProperty("--split", (i === 1 ? 100 : $("wipe").value) + "%")
}
$("wipe").oninput = () => $("stage").style.setProperty("--split", $("wipe").value + "%")
modes.forEach((text, i) => button("modes", text, () => display(i)))
function zoom(rect) {
    if (!rect) select("crops", -1)
    const [x,y,w,h] = rect || [0,0,r.size,r.size]
    const scale = Math.max(1, Math.min(12, r.size / (2 * Math.max(w,h))))
    const offset = center => Math.min(0, Math.max(1 - scale, .5 - scale * center / r.size)) * 100
    for (const id of ["source","output"]) {
        $(id).style.transform = "translate(" + offset(x + w/2) + "%," + offset(y + h/2) + "%) scale(" + scale + ")"
    }
    $("reset").disabled = scale === 1
}
$("stage").onpointermove = event => {
    const box = $("output").getBoundingClientRect()
    const x = Math.floor((event.clientX - box.left) * r.size / box.width)
    const y = Math.floor((event.clientY - box.top) * r.size / box.height)
    $("coordinates").textContent = "Pixel  " + x + ", " + y + "  ·  Double-click to zoom here"
}
$("stage").ondblclick = event => {
    const box = $("output").getBoundingClientRect()
    const x = (event.clientX - box.left) * r.size / box.width
    const y = (event.clientY - box.top) * r.size / box.height
    select("crops", -1)
    zoom([x - 32, y - 32, 64, 64])
}
$("reset").onclick = () => zoom()
function show(i) {
    index = i
    const v = r.views[i], t = r.thresholds
    select("views", i)
    $("source").src = png(images[i][0])
    zoom()
    display(mode)
    badge("verdict", v.passed)
    $("name").textContent = v.name
    $("direction").textContent = (v.fallback ? "Fallback direction " : "Direction ") + "[" + v.direction.join(", ") + "]"
    $("metrics").replaceChildren()
    for (const [key, title, limit] of [["iou","Silhouette","≥ " + t.min_iou],["color","Color error","≤ " + t.max_color],["detail","Local error","≤ " + t.max_detail]]) {
        const row = $("metrics").insertRow()
        if (v.failed_checks.includes(key)) row.className = "fail"
        for (const text of [title, fixed(v[key]), limit]) row.insertCell().textContent = text
    }
    $("counts").textContent = v.missing_pixels + " missing · " + v.added_pixels + " added · " +
        v.depth_changed_pixels + " depth changes" + (v.passed ? "" : " • Failed " + v.failed_checks.join(", "))
    $("crops").replaceChildren()
    for (const [j, crop] of [...v.regions,...v.hotspots].entries()) {
        const title = crop.name || "Difference " + (j + 1 - v.regions.length)
        const subtitle = crop.name ? "IoU " + fixed(crop.iou) + " · Color " + fixed(crop.color) + " · Edge F1 " + fixed(crop.edge_f1)
            : "Local error " + fixed(crop.detail)
        const b = button("crops", title + "   [" + crop.xywh.join(", ") + "]\n" + subtitle, () => {
            zoom(crop.xywh)
            select("crops", j)
        })
        if (crop.passed === false) {
            b.className = "fail"
            b.textContent += "\nFailed " + crop.failed_checks.join(", ")
        }
    }
    if (!$("crops").children.length) $("crops").textContent = "No visible differences"
}
r.views.forEach((v, i) => {
    const b = button("views", v.name, () => show(i))
    const img = document.createElement("img")
    img.alt = ""
    img.src = png(images[i][0])
    b.prepend(img)
    const mark = document.createElement("small")
    mark.textContent = v.passed ? "Pass" : "Fail"
    if (!v.passed) mark.className = "fail"
    b.append(mark)
})
show(Math.max(0, r.views.findIndex(v => !v.passed)))
