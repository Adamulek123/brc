//! Exact benchmark selection. A motion measurement depends on one previous
//! sampled image, never on a previous score or the last requested frame.
use super::{Case, Scores};
use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Deserializer, Serialize};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Serialize, Deserialize)]
pub(super) struct Dependency {
    pub fixture: String,
    pub packet: String,
}

// Missing focus means normal selection. Reject explicit null to avoid
// accidentally dispatching the smoke suite after a client-side error.
pub(super) fn targets<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Vec<String>>, D::Error> {
    Vec::deserialize(d).map(Some)
}

pub(super) fn select(cases: Vec<Case>, targets: &[String]) -> Result<Vec<Case>> {
    ensure!(
        !targets.is_empty(),
        "focus requires at least one case or frame"
    );
    let mut requested = BTreeMap::<&str, Option<BTreeSet<u32>>>::new();
    for target in targets {
        let (id, frame) = match target.split_once('/') {
            Some((id, s)) => {
                let frame = s
                    .parse::<u32>()
                    .with_context(|| format!("invalid frame {target}"))?;
                ensure!(s == frame.to_string(), "invalid frame {target}");
                (id, Some(frame))
            }
            None => (target.as_str(), None),
        };
        ensure!(super::safe(id), "invalid case {target}");
        if let Some(frame) = frame {
            let frames = requested
                .entry(id)
                .or_insert_with(|| Some(BTreeSet::new()))
                .as_mut()
                .with_context(|| format!("overlapping focus {target}"))?;
            ensure!(frames.insert(frame), "duplicate focus {target}");
        } else {
            ensure!(
                requested.insert(id, None).is_none(),
                "overlapping focus {target}"
            );
        }
    }

    let mut selected = Vec::new();
    let mut found = BTreeSet::new();
    for mut case in cases {
        let Some(frames) = requested.get(case.id.as_str()) else {
            continue;
        };
        ensure!(
            found.insert(case.id.clone()),
            "duplicate case id {}",
            case.id
        );
        ensure!(
            !case.frames.is_empty() && case.frames.windows(2).all(|p| p[0] < p[1]),
            "bad manifest"
        );
        if let Some(frames) = frames {
            for &frame in frames {
                let i = case
                    .frames
                    .binary_search(&frame)
                    .map_err(|_| anyhow::anyhow!("unknown frame {}/{frame}", case.id))?;
                if i > 0 && !frames.contains(&case.frames[i - 1]) {
                    case.context.insert(frame, case.frames[i - 1]);
                }
            }
            case.frames.retain(|f| frames.contains(f));
        }
        selected.push(case);
    }
    for id in requested.keys() {
        ensure!(found.contains(*id), "unknown focus case {id}");
    }
    Ok(selected)
}

pub(super) fn steps(case: &Case) -> impl Iterator<Item = (u32, bool)> + '_ {
    case.frames.iter().flat_map(|&frame| {
        case.context
            .get(&frame)
            .map(|&prev| (prev, true))
            .into_iter()
            .chain([(frame, false)])
    })
}

// A sparse baseline can supply the predecessor as a dependency, but
// the requested frame must always have its own score. Check adjacency
// against the baseline as well, so removing an intervening sample fails.
pub(super) fn check_baseline(case: &Case, baseline: &Scores) -> Result<()> {
    let prefix = format!("{}/", case.id);
    let known: BTreeSet<u32> = baseline
        .frames
        .keys()
        .chain(baseline.context.keys())
        .filter_map(|k| k.strip_prefix(&prefix)?.parse().ok())
        .collect();
    let mut prev = None;
    for (frame, context) in steps(case) {
        if context {
            ensure!(
                known.contains(&frame),
                "baseline missing context {prefix}{frame}"
            );
        } else {
            ensure!(
                known.range(..frame).next_back().copied() == prev,
                "motion predecessor changed for {prefix}{frame}"
            );
        }
        prev = Some(frame);
    }
    Ok(())
}
