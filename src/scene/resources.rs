//! Caller-defined deployment limits. Visual comparison is a separate verdict.
use super::Part;
use serde::{Deserialize, Deserializer, Serialize};
use std::str::FromStr;

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Limits {
    #[serde(
        default,
        deserialize_with = "crate::fit::optional",
        skip_serializing_if = "Option::is_none"
    )]
    triangles: Option<u64>,
    #[serde(
        default,
        deserialize_with = "crate::fit::optional",
        skip_serializing_if = "Option::is_none"
    )]
    mesh_parts: Option<u64>,
    #[serde(
        default,
        deserialize_with = "crate::fit::optional",
        skip_serializing_if = "Option::is_none"
    )]
    texture_rgba_bytes: Option<u64>,
    #[serde(
        default,
        deserialize_with = "crate::fit::optional",
        skip_serializing_if = "Option::is_none"
    )]
    packet_bytes: Option<u64>,
}

// Serde's derived struct decoder also accepts positional arrays. Require
// named fields in every transport and preserve duplicate-key diagnostics.
pub(crate) fn policy<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Limits>, D::Error> {
    object(d).map(Some)
}
fn object<'de, D: Deserializer<'de>>(d: D) -> Result<Limits, D::Error> {
    struct Policy;
    impl<'de> serde::de::Visitor<'de> for Policy {
        type Value = Limits;
        fn expecting(&self, out: &mut std::fmt::Formatter) -> std::fmt::Result {
            out.write_str("a resource_limits object")
        }
        fn visit_map<M: serde::de::MapAccess<'de>>(self, map: M) -> Result<Self::Value, M::Error> {
            Limits::deserialize(serde::de::value::MapAccessDeserializer::new(map))
        }
    }
    d.deserialize_map(Policy)
}

impl FromStr for Limits {
    type Err = serde_json::Error;
    fn from_str(raw: &str) -> Result<Self, Self::Err> {
        let mut d = serde_json::Deserializer::from_str(raw);
        let limits = object(&mut d)?;
        d.end()?;
        Ok(limits)
    }
}

impl Limits {
    pub(super) fn exceeds_parts(&self, count: usize) -> bool {
        self.mesh_parts.is_some_and(|max| count as u64 > max)
    }

    pub(crate) fn mobile(
        triangles: usize,
        texture: u64,
        packet: u64,
        mesh_parts: Option<u64>,
    ) -> Self {
        Self {
            triangles: Some(triangles as u64),
            texture_rgba_bytes: Some(texture),
            packet_bytes: Some(packet),
            mesh_parts,
        }
    }
    pub(super) fn empty(&self) -> bool {
        self == &Self::default()
    }
}

// Scene.luau splits each part independently at each level, even when two
// short tails would fit into a single EditableMesh.
pub(crate) fn pieces(indices: usize) -> usize {
    indices.div_ceil(48_000)
}

#[derive(Serialize)]
struct Actual {
    triangles: u64,
    mesh_parts: u64,
    texture_rgba_bytes: Option<u64>,
    packet_bytes: Option<u64>,
}

#[derive(Serialize)]
pub(super) struct Report<'a> {
    limits: &'a Limits,
    actual: Actual,
    mesh_parts_by_lod: Vec<usize>,
    violations: Vec<&'static str>,
    pub passed: bool,
}
impl<'a> Report<'a> {
    pub fn geometry(limits: &'a Limits, parts: &[Part], counts: &[usize]) -> Self {
        let mesh_parts_by_lod: Vec<usize> = (0..counts.len())
            .map(|l| parts.iter().map(|p| pieces(p.levels[l].len())).sum())
            .collect();
        let triangles = *counts.iter().max().unwrap() as u64;
        let mesh_parts = *mesh_parts_by_lod.iter().max().unwrap() as u64;
        let mut r = Self {
            limits,
            actual: Actual {
                triangles,
                mesh_parts,
                texture_rgba_bytes: None,
                packet_bytes: None,
            },
            mesh_parts_by_lod,
            violations: Vec::new(),
            passed: true,
        };
        r.check("triangles", triangles, limits.triangles);
        r.check("mesh_parts", mesh_parts, limits.mesh_parts);
        r
    }
    fn check(&mut self, field: &'static str, actual: u64, limit: Option<u64>) {
        if limit.is_some_and(|max| actual > max) {
            self.violations.push(field);
            self.passed = false;
        }
    }
    pub fn texture(&mut self, bytes: u64) -> bool {
        self.actual.texture_rgba_bytes = Some(bytes);
        self.check("texture_rgba_bytes", bytes, self.limits.texture_rgba_bytes);
        self.passed
    }
    pub fn packet(&mut self, bytes: usize) -> bool {
        self.actual.packet_bytes = Some(bytes as u64);
        self.check("packet_bytes", bytes as u64, self.limits.packet_bytes);
        self.passed
    }
    pub fn payload_exhausts_limit(&self, payload: usize) -> bool {
        // Even an exact fit leaves no room for the JSON envelope.
        self.limits
            .packet_bytes
            .is_some_and(|max| payload as u64 >= max)
    }
}

#[test]
fn policy_requires_named_unique_limits() {
    for (raw, expected) in [
        (
            r#"{"triangles":2,"triangles":1}"#,
            "duplicate field `triangles`",
        ),
        (r#"{"triangles":null}"#, "invalid type: null, expected u64"),
        (
            "[1,2,3,4]",
            "invalid type: sequence, expected a resource_limits object",
        ),
        (r#"{"triangles":1} []"#, "trailing characters"),
    ] {
        let error = raw.parse::<Limits>().unwrap_err();
        assert!(error.to_string().starts_with(expected), "{raw}: {error}");
    }
}

#[test]
fn runtime_splits_each_part() {
    assert_eq!(
        [0, 15999, 16000, 16001, 32000, 32001].map(|n| pieces(n * 3)),
        [0, 1, 1, 2, 2, 3]
    );
    let limits = Limits {
        mesh_parts: Some(1),
        ..Limits::default()
    };
    // Match the player mounts in scripts/test_player.py at the split and one triangle over.
    for (triangles, expected) in [(16_000, 1), (16_001, 2)] {
        let mut part = super::search::tests::triangle(0, false, 1);
        part.levels[0] = [0, 1, 2].repeat(triangles);
        let report = Report::geometry(&limits, &[part], &[triangles]);
        assert_eq!(report.mesh_parts_by_lod, [expected]);
        assert_eq!(report.passed, expected == 1);
    }
    let mut parts = [0, 1].map(|i| super::search::tests::triangle(i, false, 1));
    parts[1].levels[0] = [0, 1, 2].repeat(15_999);
    let report = Report::geometry(&limits, &parts, &[16_000]);
    assert_eq!(report.mesh_parts_by_lod, [2]);
    assert!(!report.passed);
    assert_eq!(report.violations, ["mesh_parts"]);
}
