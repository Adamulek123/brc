// Static local report. All strings from the compiler enter the DOM as text nodes.
"use strict";
function parseReport(text) {
    const model = JSON.parse(text);
    model.reply = JSON.parse(model.original);
    return model;
}

function describe({reply, trial, inputBytes, outputBytes, images, limits}) {
    const {exit, result: r} = reply;
    const picked = exit === 0 ? r.selected : null;
    const row = picked ?? (exit === 1 ? r.candidates?.[trial] : null) ?? {};
    const diagnosed = exit === 1 && trial != null && trial === r.diagnosis?.candidate;
    const action = diagnosed && r.diagnosis.action || r.next;
    const file = picked?.glb || picked?.module;
    const draft = r.visual === "disabled";
    const name = r.input?.split(/[\\/]/).pop() || "Asset report";
    const format = picked?.glb ? "GLB" : picked?.module ? "Module" : "";
    const status = exit === 1 ? "No fit" :
        !file || r.resource_passed !== true ? "Incomplete result" :
        draft ? "Draft · visuals unchecked" : r.gate_passed === true ? "Fit passed" : "Visuals unconfirmed";

    const costs = [
        ["triangles", "Triangles"], ["mesh_parts", "Mesh parts"],
        ["texture_rgba_bytes", "Decoded textures"], ["packet_bytes", picked?.glb ? "Equivalent packet" : "Packet"]
    ].map(([key,label]) => {
        const used = row.actual?.[key], requested = r.limits?.[key];
        const cap = key === "triangles" && r.optimization?.triangle_steps && Number.isFinite(row.budget)
            ? Math.min(requested, row.budget) : requested;
        const capText = !Number.isFinite(cap) ? "No cap" :
            (cap === requested && limits?.[key] != null ? BigInt(limits[key]) : cap).toLocaleString("en-US")
            + (key.endsWith("_bytes") ? " B" : "");
        return {key, label, used, requested, cap, capText, bytes:key.endsWith("_bytes"),
            excess:Number.isFinite(used) && Number.isFinite(cap) && used > cap};
    });

    const views = [];
    if (row.metrics) {
        const {iou, color} = row.metrics;
        // The extra cameras only run after the lit comparison passes.
        const passed = row.multi_angle?.views?.length ? true : row.visual_passed;
        views.push({name:"Lit view", iou, color, passed, before:r.visual === "provided_reference" ?
            "Supplied reference" : "Compiler control", size:256});
        for (const v of row.multi_angle?.views ?? []) {
            views.push({...v, name:"View [" + v.direction.join(", ") + "]", before:"Source GLB", size:512});
        }
    }
    const worst = (key, sign) => views.filter(v => Number.isFinite(v[key]))
        .sort((a,b) => sign * (a[key] - b[key]))[0];
    const silhouette = worst("iou",1), color = worst("color",-1);
    const focus = views.find(v => v.passed === false) ?? views[0];
    const decisions = row.decisions ?? {};
    const notices = new Set();
    function note(value) {
        if (value) notices.add(typeof value === "string" ? value : JSON.stringify(value));
    }
    note(r.format_reason);
    if (r.visual === "coverage_control" && row.brightness?.passed === false) {
        note("The brightness check failed. The active comparison uses geometry coverage. Inspect dark materials and lighting.");
    }
    for (const risk of decisions.visual_risks ?? []) {
        note([risk.check, risk.uncertainty].filter(Boolean).join(" ") || risk.code);
    }
    if (decisions.review_transparency) note("Inspect glass and overlapping edges on light and dark backgrounds.");
    if (decisions.review_fine_detail) note("Zoom in on lettering, fittings, seams and small openings.");
    if (decisions.review_other_angles) note("Review the rear and underside against the source.");
    if (decisions.ignored_occlusion) note("The fit omits occlusion. Inspect contact shadows.");
    if (decisions.sheen_roughness_only) note("Check fabric highlights. The fit approximates sheen using roughness.");
    if (row.material_blocker_count) note(row.material_blocker_count + " material blocker(s) reported. Inspect the full manifest.");
    for (const list of [r.warnings, row.warnings, row.material_blockers]) {
        if (Array.isArray(list)) list.forEach(note);
        else note(list);
    }
    const issues = new Map(Object.entries(row.issue_counts ?? {}));
    if (!issues.size) for (const issue of row.issues ?? []) {
        const key = issue.code || String(issue);
        issues.set(key, (issues.get(key) || 0) + 1);
    }
    const bytes = file ? outputBytes ?? picked.glb_bytes : null;
    return {r, row, picked, file, format, name, status, exit, draft, inputBytes, bytes, trial, diagnosed, action,
        images, costs, views, silhouette, color, focus, notices:[...notices], issues};
}

function render(model) {
    const {r, row, picked, file, format, name, status, exit, draft, inputBytes, bytes,
        images, costs, views, silhouette, color, focus, trial, diagnosed, action, notices, issues} = describe(model);
    const root = document.getElementById("report");
    const el = (parent, tag, text, cls) => {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text != null) node.textContent = text;
        parent.append(node);
        return node;
    };
    const number = x => Number.isFinite(x) ? x.toLocaleString("en-US") : "Unmeasured";
    const amount = (x, unit) => number(x) + (unit && Number.isFinite(x) ? " B" : "");
    const score = x => Number.isFinite(x) ? x.toFixed(5) : "Unmeasured";
    const pretty = s => s.replaceAll("_"," ");
    document.title = name + " | BRC asset report";
    const header = el(root,"header");
    const top = el(header,"div",null,"line");
    el(top,"strong","BRC / Asset report","brand");
    el(top,"strong",status,exit ? "bad" : status === "Fit passed" ? "ok" : "watch");
    el(header,"h1",name);
    const policy = r.policy;
    const context = [format,policy?.target || policy?.profile,policy?.source === "brc.json" ? "Project limits" : "",
        Number.isFinite(r.ms) ? number(r.ms) + " ms" : ""].filter(Boolean);
    if (context.length) el(header,"p",context.join("  /  "),"muted");
    if (exit === 1) {
        const refusal = el(root,"section",null,"refusal");
        el(refusal,"strong","No output selected. Keep the original limits and scoring mode.");
        el(refusal,"p",trial == null ? "No measured trial." :
            "Showing rejected candidate [" + trial + "] of " + r.candidates.length +
            (diagnosed ? " (cited in the diagnosis)." : "."));
        if (row.violations?.length) el(refusal,"p","Failed checks — " + row.violations.map(pretty).join(", "));
    }

    const grid = el(root,"div",null,"layout");
    const comparison = el(grid,"section");
    const heading = el(comparison,"div",null,"line");
    el(heading,"h2","Before and after");
    if (!views.length) {
        el(comparison,"p",draft ? "Visual scoring was disabled. Rebuild without --fast before visual review." :
            "No visual scores or images were recorded for this candidate. Inspect its resource checks and diagnostics.","blank");
    } else {
        const select = el(heading,"select");
        select.setAttribute("aria-label","Comparison view");
        views.forEach((v,i) => {
            el(select,"option",v.name + (v.passed === false ? " · failed" : "")).value = String(i);
        });
        select.hidden = views.length < 2;
        const stage = el(comparison,"div",null,"stage");
        const captions = el(stage,"div",null,"line");
        const before = el(captions,"span");
        el(captions,"span",picked ? "Fitted scene" : "Rejected trial");
        const pair = el(stage,"div",null,"pair");
        const left = el(pair,"img"), right = el(pair,"img");
        const unavailable = el(stage,"p","Images are unavailable for this candidate and view. The scores below come from the compiler.");
        const tools = el(comparison,"div",null,"line tools");
        const button = el(tools,"button","Overlay");
        button.setAttribute("aria-pressed","false");
        const range = el(tools,"input");
        range.type = "range";
        range.setAttribute("aria-label","Before image width in percent");
        range.hidden = true;
        const size = el(tools,"span",null,"muted");
        const summary = el(comparison,"p",null,"summary");
        summary.setAttribute("aria-live","polite");
        const caption = el(comparison,"p",null,"muted");
        const cut = () => {
            pair.style.setProperty("--split",range.value + "%");
            range.setAttribute("aria-valuetext", range.value + "% before");
        };
        range.oninput = cut;
        button.onclick = () => {
            const on = pair.classList.toggle("overlay");
            button.setAttribute("aria-pressed",String(on));
            range.hidden = !on;
            if (on) range.focus();
        };
        const table = el(comparison,"table");
        el(table,"caption","Measured views");
        const tr = el(el(table,"thead"),"tr");
        for (const title of ["Camera","IoU","Color error","Check"]) el(tr,"th",title).scope = "col";
        const body = el(table,"tbody");
        const rows = views.map((v,i) => {
            const line = el(body,"tr");
            const key = el(line,"th");
            key.scope = "row";
            const pick = el(key,"button",v.name,"pick");
            pick.onclick = () => show(i);
            el(line,"td",score(v.iou));
            el(line,"td",score(v.color));
            el(line,"td",v.passed === true ? "Pass" : v.passed === false ? "Fail" : "—",
                v.passed === false ? "bad" : "");
            return line;
        });
        function show(i) {
            select.selectedIndex = i;
            rows.forEach((line,j) => line.querySelector("button").setAttribute("aria-pressed",String(i === j)));
            const view = views[i];
            before.textContent = view.before;
            const missing = () => { pair.hidden = tools.hidden = captions.hidden = true; unavailable.hidden = false; };
            missing();
            if (images[i]) {
                pair.hidden = tools.hidden = captions.hidden = false;
                unavailable.hidden = true;
                pair.classList.toggle("opaque",i !== 0);
                [left,right].forEach((img,j) => {
                    img.alt = (j ? "Fitted scene" : view.before) + ", " + name + ", " + view.name;
                    img.onerror = missing;
                    img.src = "data:image/png;base64," + images[i][j];
                });
                size.textContent = view.size + " × " + view.size + " px";
            }
            summary.textContent = view.name + "   /   IoU " + score(view.iou) + "   /   Color error " + score(view.color);
            caption.textContent = (i ? "Opaque base color from the source and fit." :
                "Lit CPU comparison using " + pretty(r.visual || "compiler control") + ".") +
                " The fitted scene is shown before encoding. Studio rendering remains unchecked.";
        }
        select.onchange = () => show(select.selectedIndex);
        cut();
        show(views.indexOf(focus));
        if (r.thresholds) el(comparison,"p","IoU ≥ " + r.thresholds.iou + " and color error ≤ " + r.thresholds.color +
            ". Higher IoU means more silhouette overlap.","muted");
        if (views.length > 1 && silhouette && color) {
            el(comparison,"p","Lowest IoU — " + silhouette.name + " (" + score(silhouette.iou) +
                "). Highest color error — " + color.name + " (" + score(color.color) + ").");
        }
        if (r.multi_angle && views.length < 6) el(comparison,"p",
            "Only " + (views.length-1) + " of 5 extra angles measured. Later views are unconfirmed.","watch");
    }

    const side = el(grid,"div");
    const budget = el(side,"section");
    el(budget,"h2","Resource limits");
    if (Number.isFinite(row.source_triangles)) {
        const before = row.source_triangles, after = row.actual?.triangles;
        const change = before > 0 && Number.isFinite(after) ? 100 * (after - before) / before : null;
        const delta = change == null || Math.abs(change) < 0.05 ? "" :
            " (" + Math.abs(change).toFixed(1) + "% " + (change < 0 ? "fewer" : "more") + " in fit)";
        el(budget,"p",number(before) + " source triangles" + delta,"muted");
    }
    const list = el(budget,"dl");
    for (const {used,cap,capText,label,requested,bytes,excess} of costs) {
        const group = el(list,"div",null,excess ? "cost over" : "cost");
        el(group,"dt",label);
        const value = amount(used,bytes) + " / " + capText;
        el(group,"dd",value);
        if (Number.isFinite(used) && cap > 0) {
            const bar = el(group,"div",null,"track");
            bar.setAttribute("aria-hidden","true");
            el(bar,"div").style.width = Math.min(100,used/cap*100) + "%";
        }
        if (excess) el(group,"dd",amount(used-cap,bytes) + " over limit","bad");
        if (Number.isFinite(cap) && cap !== requested) el(group,"dd","Step limit within " + number(requested) + " requested");
    }
    el(budget,"p","Texture bytes count decoded RGBA maps. Packet bytes exclude the module wrapper. Device memory and GPU overhead are unmeasured.","muted");
    const disk = el(side,"section");
    el(disk,"h2","Files on disk");
    for (const [label,value] of [["Input file",inputBytes],[format,bytes]]) {
        if (!label) continue;
        const line = el(disk,"div",null,"line");
        el(line,"span",label);
        el(line,"strong",amount(value,true));
    }
    if (file) el(disk,"code",file);
    if (picked?.glb_sha256) {
        const hash = el(disk,"details");
        el(hash,"summary","GLB SHA-256");
        el(hash,"code",picked.glb_sha256);
    }
    const next = el(side,"section");
    el(next,"h2","Next steps");
    if (exit === 1) el(next,"p",action || "Inspect the failed checks, revise the source and retry with the same limits.");
    else if (!file) el(next,"p","No selected path was recorded. Inspect the original result.");
    else {
        if (draft) el(next,"p","Treat this file as an unchecked draft.","watch");
        el(next,"p",picked.glb ? "Verify the GLB and SHA-256 before importing it in Studio. Check scale, pivot and shading." :
            "Verify the module before local preview. Compare the decoded result with the source in Studio.");
        el(next,"p","Inspect the rear and underside at native size. Measure memory on the target device.");
    }
    if (notices.length || issues.size) {
        const notes = el(root,"section",null,"notes");
        el(notes,"h2","Warnings and review notes");
        if (notices.length) {
            const list = el(notes,"ul");
            notices.forEach(n => el(list,"li",n));
        }
        for (const [code,count] of issues) el(notes,"code",code + " × " + count);
    }
    const raw = el(root,"details");
    el(raw,"summary","Original optimize response");
    raw.ontoggle = () => {
        if (raw.open && !raw.querySelector("pre")) el(raw,"pre",model.original);
    };
}

if (typeof document !== "undefined") render(parseReport(document.getElementById("data").textContent));
if (typeof module !== "undefined") module.exports = {describe, parseReport};
