// Local only. Asset names, paths and diagnostics are always text, never markup.
"use strict";
const {details, rows, images} = JSON.parse(document.getElementById("data").textContent);
const {input, summary, profile, manifest, budgets} = details;
const root = document.getElementById("report");
function add(parent, tag, text, cls) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    parent.append(node);
    return node;
}
const fmt = x => x == null ? "Unmeasured" : BigInt(x).toLocaleString("en-US");
function change(a, b) {
    if (a == null || b == null) return "Unmeasured";
    const delta = a && Math.round((b / a - 1) * 1000) / 10;
    return fmt(a) + " → " + fmt(b) + (delta ? " (" + (delta > 0 ? "+" : "") + delta + "%)" : "");
}
const labels = {blocked:"Blocked", review:"Review", ready_for_import:"Ready for import"};
const hints = {
    review_fine_detail:"Check lettering, thin parts and openings.",
    review_other_angles:"Inspect the rear and underside.",
    review_transparency:"Check transparent surfaces on light and dark backgrounds.",
    review_emission:"Inspect emissive surfaces and their tint.",
    brightness_failed:"Check brightness and dark materials."
};
const head = add(root, "header");
add(head, "strong", "BRC");
add(head, "span", input + " / " + profile);
add(head, "span", summary.verified ? "Verified delivery" : "Delivery blocked", summary.verified ? "ready_for_import" : "blocked");
const bar = add(root, "div", null, "bar");
const work = add(root, "div", null, "work");
const list = add(work, "nav");
list.setAttribute("aria-label", "Source files");
const panel = add(work, "section");
panel.setAttribute("aria-live", "polite");
const status = add(root, "footer");
add(status, "p", manifest ? "Verified manifest  " + manifest : "All files withheld. Resolve the blockers and rerun the folder.");
if (summary.triangles) add(status, "p", "Total triangles  " + change(summary.triangles.source, summary.triangles.output));
add(status, "p", "CPU comparisons only. Confirm appearance and performance in Studio. Import can upload assets and requires permission.");
function costs(parent, name, actual, limits, step) {
    const table = add(parent, "table");
    add(table, "caption", name);
    const header = add(table, "tr");
    for (const label of ["Resource", "Measured", "Limit"]) add(header, "th", label);
    for (const [label, key, field] of [
        ["Triangles","triangles"], ["Parts","parts","mesh_parts"],
        ["Decoded bytes","texture_bytes","texture_rgba_bytes"], ["Packet bytes¹","packet_bytes"]
    ]) {
        const used = actual?.[field] ?? actual?.[key];
        const max = key === "triangles" && step != null ? step : limits[key];
        const tr = add(table, "tr");
        add(tr, "td", label);
        add(tr, "td", fmt(used), used != null && BigInt(used) > BigInt(max) ? "blocked" : "");
        add(tr, "td", fmt(max));
    }
}
function select(row, button) {
    list.querySelector("[aria-current]")?.removeAttribute("aria-current");
    button.setAttribute("aria-current", "true");
    panel.replaceChildren();
    add(panel, "h1", row.path);
    if (row.file) add(panel, "p", row.file, "file");
    const notes = new Set([row.error, row.action, row.reason]);
    if (row.fit_status === "ready" && !summary.verified) notes.add("Individual fit passed. The entire folder is withheld.");
    if (row.module) notes.add("Review this module with brc preview. Use the module workflow for .rbxmx files.");
    if (row.material_blockers) notes.add("Material blockers reported: " + row.material_blockers + ". Check the fit manifest.");
    for (const code of row.advisories ?? []) notes.add(hints[code] ?? code);
    if (row.visual) {
        const v = row.visual;
        notes.add((v.direction ? "View [" + v.direction.join(", ") + "]" : "Lit view") +
            " failed " + v.check + " at " + v.actual + " (" + v.required + " " + v.limit + ").");
    }
    if (row.violations?.length) notes.add("Failed checks: " + row.violations.join(", "));
    for (const note of notes) if (note) add(panel, "p", note, "note " + row.state);
    const pair = images[row.evidence];
    if (pair) {
        const grid = add(panel, "div", null, "pair");
        const angle = row.visual?.direction;
        pair.forEach((png, i) => {
            const fig = add(grid, "figure");
            const label = i ? (row.candidate != null ? "Rejected candidate " + row.candidate : "Optimized") :
                (angle ? "Source GLB" : "Compiler control");
            const img = add(fig, "img");
            img.alt = label + " for " + row.path;
            img.src = "data:image/png;base64," + png;
            add(fig, "figcaption", label);
        });
        if (!angle) add(panel, "p", "Lit view   •   IoU " + row.metrics.iou.toFixed(5) +
            "   •   Color error " + row.metrics.color.toFixed(5), "caption");
    } else {
        add(panel, "p", row.cache === "hit" ? "Verified cache hit. Rerun without the cache to capture images." :
            "No matching image pair was retained for this fit.", "caption");
    }
    if (row.source_triangles != null) add(panel, "p", "Triangles  " + change(row.source_triangles, row.actual?.triangles));
    if (row.file) add(panel, "p", "File bytes  " + change(row.input_bytes, row.output_bytes) + " (excludes external images)");
    const grid = add(panel, "div", null, "tables");
    if (row.actual) costs(grid, row.candidate != null ? "Candidate " + row.candidate : "Individual fit", row.actual, row.limits, row.step);
    const group = budgets.find(g => row.path.startsWith(g.name + "/")) ?? budgets[0];
    costs(grid, group.name + " total", group.actual, group.limits);
    if (group.action && !notes.has(group.action)) add(panel, "p", group.action, "blocked");
    add(panel, "small", "¹ Equivalent BRC packet for GLBs. Decoded texture bytes exclude device overhead.");
    if (row.evidence) add(panel, "small", "Fit evidence  " + row.evidence);
}
function filter(key, button) {
    bar.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b === button)));
    list.replaceChildren();
    for (const row of rows.filter(r => r.state === key).sort((a,b) => (a.fit_status === "ready") - (b.fit_status === "ready"))) {
        const item = add(list, "button", row.path);
        item.onclick = () => select(row, item);
        if (key === "blocked") add(item, "small", row.fit_status === "ready" ? "Withheld" :
            row.fit_status === "manual_review" ? "Manual review" : "Failed");
    }
    list.firstChild?.click();
}
for (const [key,label] of Object.entries(labels)) {
    const count = summary.counts[key];
    const tab = add(bar, "button", label + "  " + count, key);
    tab.disabled = !count;
    tab.onclick = () => filter(key, tab);
}
bar.querySelector("button:enabled")?.click();
