use super::*;

fn decoded(html: &str) -> Value {
    let (_, body) = html.split_once("id=\"data\">").unwrap();
    let mut model: Value = serde_json::from_str(body.split_once("</script>").unwrap().0).unwrap();
    model["reply"] = serde_json::from_str(model["original"].as_str().unwrap()).unwrap();
    model
}

fn fixture(dir: &str) -> Value {
    json!({"exit":0,"result":{"fit":true,"selected":{
        "evidence":dir,"metrics":{"iou":1,"color":0},
        "multi_angle":{"views":[{"direction":[1,0,0]}]}
    }}})
}

#[test]
fn matches_first_failure_and_either_refit_by_path() -> Result<()> {
    let (_, captures) = observe(|| {
        for i in 0..10 {
            begin(Path::new(&i.to_string()), (i > 3).then_some("3"));
            lit(&vec![[i; 3]; 65536], &vec![[0; 3]; 65536]);
        }
        let pixels = vec![[0, 0, 0, 1]; 512 * 512];
        angle([1, 0, 0], &pixels, &pixels);
    });
    assert_eq!(captures.trials.len(), 2);
    for (i, len) in [(0, 0), (3, 1), (8, 0), (9, 2)] {
        let v = fixture(&i.to_string());
        let data = decoded(&captures.html(&v, None, None)?);
        assert_eq!(data["images"].as_array().unwrap().len(), len);
    }
    let mut v = fixture("9");
    v["result"]["selected"]["multi_angle"]["views"][0]["direction"] = json!([1, 1, 1]);
    assert_eq!(captures.images(subject(&v).1)?.len(), 1);
    assert_eq!(captures.trials[1].pairs[1].after[3], 255);
    Ok(())
}

#[test]
fn preserves_rejected_trial_identity_and_ignores_probes() -> Result<()> {
    let v = json!({"exit":1,"result":{"fit":true,
        "candidates":[{"violations":["atlas_too_small"]},{"actual":{"packet_bytes":null}},
            {"metrics":{"iou":0.93},"evidence":"failed"}],
        "recovery":{"trials":[{"module":"never.rbxmx"}]}}});
    let (_, captures) = observe(|| {
        begin(Path::new("failed"), None);
        lit(&vec![[13; 3]; 65536], &vec![[15; 3]; 65536]);
        for i in 0..8 {
            begin(Path::new(&i.to_string()), None);
            lit(&vec![[i; 3]; 65536], &vec![[i; 3]; 65536]);
        }
    });
    let data = decoded(&captures.html(&v, Some(12), None)?);
    assert_eq!(data["reply"], v);
    assert_eq!(data["trial"], 2);
    assert_ne!(data["images"][0][0], data["images"][0][1]);
    Ok(())
}

#[test]
fn cited_failure_owns_the_costs_and_never_borrows_pixels() -> Result<()> {
    let (_, captures) = observe(|| {
        begin(Path::new("other"), None);
        lit(&vec![[1; 3]; 65536], &vec![[2; 3]; 65536]);
    });
    let mut rows = vec![json!({"actual":{"packet_bytes":12000}}); 24];
    rows[0] = json!({"evidence":"other","metrics":{"iou":0.8}});
    rows[23] = json!({"actual":{"packet_bytes":8091},"violations":["packet_bytes"]});
    let mut reply = json!({"exit":1,"result":{"fit":true,"limits":{"packet_bytes":8000},
        "candidates":rows,"diagnosis":{"scope":"candidate","candidate":23},
        "recovery":{"failures":[{"candidate":0}]}}});
    let data = decoded(&captures.html(&reply, None, None)?);
    assert_eq!(data["trial"], 23);
    assert_eq!(data["images"], json!([]));
    assert_eq!(subject(&reply).1["actual"]["packet_bytes"], 8091);
    reply["result"]["diagnosis"] = Value::Null;
    reply["result"]["recovery"]["failures"][0]["candidate"] = json!(23);
    assert_eq!(subject(&reply).0, Some(23));
    reply["result"]["diagnosis"] = json!({"candidate":24});
    reply["result"]["recovery"] = Value::Null;
    assert_eq!(subject(&reply).0, Some(0));
    Ok(())
}

#[test]
fn escaping_and_missing_images_fail_closed() -> Result<()> {
    let bad = "</script><img src=https://example.invalid>\u{2028}雪";
    let reply = json!({"exit":1,"result":{"fit":true,"input":bad}});
    let captures = Captures::default();
    let html = captures.html(&reply, None, None)?;
    assert!(!html.contains(bad));
    assert_eq!(decoded(&html)["reply"], reply);
    assert_eq!(decoded(&html)["images"], json!([]));
    assert!(html.contains("default-src 'none'"));
    assert!(
        captures
            .html(
                &json!({"exit":0,"result":{"fit":true,"plan":{}}}),
                None,
                None
            )
            .is_err()
    );
    Ok(())
}

#[test]
fn failed_report_write_preserves_the_result_and_diagnostic() {
    let reply = fixture("dir")["result"].clone();
    assert_eq!(
        Pending::default().attach(reply.clone(), Err(anyhow::anyhow!("no space"))),
        reply
    );
    let error = Pending::default()
        .optimize(|| anyhow::bail!("bad input"))
        .unwrap_err();
    assert_eq!(error.to_string(), "bad input");
}

#[test]
fn captures_are_scoped_and_wrong_sizes_are_ignored() {
    begin(Path::new("outside"), None);
    let (inner, outer) = observe(|| {
        begin(Path::new("outer"), None);
        lit(&[[1; 3]], &[[2; 3]]);
        observe(|| begin(Path::new("inner"), None)).1
    });
    assert_eq!(inner.trials[0].evidence, "inner");
    assert_eq!(outer.trials[0].evidence, "outer");
    assert!(outer.trials[0].pairs.is_empty());
    assert!(ACTIVE.take().is_none());
}
