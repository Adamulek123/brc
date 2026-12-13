//! Reference selectors use the stems of the PNGs produced by full scene builds.
use super::*;
use std::path::PathBuf;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub(super) enum View {
    Unlit,
    Pose(usize),
    Lod(usize),
}
impl View {
    pub(super) fn key(self) -> String {
        match self {
            Self::Unlit => "unlit".into(),
            Self::Pose(i) => (i + 1).to_string(),
            Self::Lod(i) => format!("lod{i}"),
        }
    }
    fn parse(name: &str) -> Option<Self> {
        let v = if name == "unlit" {
            Self::Unlit
        } else if let Some(n) = name.strip_prefix("lod") {
            Self::Lod(n.parse().ok().filter(|n| (1..5).contains(n))?)
        } else {
            Self::Pose(
                name.parse::<usize>()
                    .ok()
                    .filter(|n| (1..=600).contains(n))?
                    - 1,
            )
        };
        (v.key() == name).then_some(v)
    }
}

#[derive(Clone)]
pub(crate) struct Views(pub(super) std::collections::BTreeMap<View, PathBuf>);

impl std::str::FromStr for Views {
    type Err = serde_json::Error;
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        serde_json::from_str(s)
    }
}
impl<'de> Deserialize<'de> for Views {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct Object;
        impl<'de> serde::de::Visitor<'de> for Object {
            type Value = Views;
            fn expecting(&self, out: &mut std::fmt::Formatter) -> std::fmt::Result {
                out.write_str("object mapping preview stems to reference paths")
            }
            fn visit_map<A: serde::de::MapAccess<'de>>(
                self,
                mut map: A,
            ) -> Result<Views, A::Error> {
                use serde::de::Error;
                let mut paths = std::collections::BTreeMap::new();
                while let Some(key) = map.next_key::<String>()? {
                    if paths.len() >= crate::agent::MAX_JOBS {
                        return Err(A::Error::custom("at most 64 scene views"));
                    }
                    let view = View::parse(&key)
                        .ok_or_else(|| A::Error::custom(format!("invalid scene view {key}")))?;
                    let path = map.next_value::<String>()?;
                    if path.is_empty() || paths.insert(view, path.into()).is_some() {
                        return Err(A::Error::custom(format!(
                            "empty path or duplicate scene view {key}"
                        )));
                    }
                }
                if paths.is_empty() {
                    return Err(A::Error::custom("empty scene_views"));
                }
                Ok(Views(paths))
            }
        }
        d.deserialize_map(Object)
    }
}
impl Views {
    // Missing selectors are valid for exports. Explicit null must never
    // silently turn an intended check into a request that creates files.
    pub(crate) fn present<'de, D: serde::Deserializer<'de>>(
        d: D,
    ) -> Result<Option<Self>, D::Error> {
        Self::deserialize(d).map(Some)
    }

    pub(super) fn validate(&self, frames: Option<usize>, lods: usize) -> Result<()> {
        for &view in self.0.keys() {
            match view {
                View::Pose(i) => ensure!(
                    frames.is_none_or(|n| i < n),
                    "unavailable scene view {}",
                    view.key()
                ),
                View::Lod(i) => ensure!(i < lods, "unavailable scene view {}", view.key()),
                View::Unlit => (),
            }
        }
        Ok(())
    }
    pub(super) fn preflight(&self) -> Result<Value> {
        let mut paths = json!({});
        for (&view, path) in &self.0 {
            crate::agent::reference(path).with_context(|| format!("scene view {}", view.key()))?;
            paths[view.key()] = json!(path);
        }
        Ok(paths)
    }
}
