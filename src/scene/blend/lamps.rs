//! Direct Blender 4.5 light tracks. Keep calibration in sync with scene_lamps.py.
use super::*;
use std::f64::consts::PI;

// Action arrays contain pointers to separate blocks, not inline structs.
fn pointers(d: &Dna<'_>, owner: u64, field: &str, ty: &str, limit: usize) -> Result<Vec<u64>> {
    let n = usize::try_from(d.i(owner, &format!("{field}_num"))?)?;
    ensure!((1..=limit).contains(&n), "unsupported {field} count");
    let bytes = d.bytes(d.ptr(owner, field)?, "")?;
    ensure!(bytes.len() == n * 8, "invalid {field} storage");
    bytes
        .chunks_exact(8)
        .map(|p| {
            let address = u64::from_le_bytes(p.try_into()?);
            d.require(address, ty)?;
            Ok(address)
        })
        .collect()
}

fn single(d: &Dna<'_>, owner: u64, field: &str, ty: &str) -> Result<u64> {
    pointers(d, owner, field, ty, 1)?
        .pop()
        .context("missing action data")
}

// Both the object and its data may use the same action. Its compatibility
// list of legacy curves only represents the first slot.
fn channels(d: &Dna<'_>, adt: u64, id: [u8; 2]) -> Result<Vec<u64>> {
    d.require(adt, "AnimData")?;
    for field in ["nla_tracks", "drivers", "overrides"] {
        ensure!(d.list(adt, field)?.is_empty(), "unsupported lamp {field}");
    }
    ensure!(
        d.ptr(adt, "tmpact")? == 0
            && d.ptr(adt, "act_track")? == 0
            && d.ptr(adt, "actstrip")? == 0
            && d.ptr(adt, "driver_array")? == 0
            && d.i(adt, "flag")? == 0
            && d.i(adt, "act_blendmode")? == 0
            && d.i(adt, "act_extendmode")? == 0
            && d.f(adt, "act_influence")? == 1.,
        "unsupported lamp action blending"
    );
    let action = d.ptr(adt, "action")?;
    d.require(action, "bAction")?;
    ensure!(
        d.ptr(action, "id.lib")? == 0
            && d.ptr(action, "id.override_library")? == 0
            && d.i(action, "flag")? & (1 << 9) == 0,
        "linked or muted lamp action"
    );
    let handle = d.i(adt, "slot_handle")?;
    let mut matched = false;
    for slot in pointers(d, action, "slot_array", "ActionSlot", 1024)? {
        if d.i(slot, "handle")? == handle {
            ensure!(
                !matched
                    && handle != 0
                    && d.i(slot, "idtype")? == i32::from(i16::from_le_bytes(id)),
                "invalid lamp action slot"
            );
            matched = true;
        }
    }
    ensure!(matched, "unbound lamp action");

    let layer = single(d, action, "layer_array", "ActionLayer")?;
    let strip = single(d, layer, "strip_array", "ActionStrip")?;
    // The default unbounded keyframe strip stores literal IEEE infinities.
    ensure!(
        d.i(layer, "layer_flags")? == 0
            && d.i(layer, "layer_mix_mode")? == 0
            && d.f(layer, "influence")? == 1.
            && d.i(strip, "strip_type")? == 0
            && d.i(strip, "data_index")? == 0
            && d.f(strip, "frame_offset")? == 0.
            && d.bytes(strip, "frame_start")? == f32::NEG_INFINITY.to_le_bytes()
            && d.bytes(strip, "frame_end")? == f32::INFINITY.to_le_bytes(),
        "unsupported lamp action layer or strip"
    );
    let data = single(
        d,
        action,
        "strip_keyframe_data_array",
        "ActionStripKeyframeData",
    )?;
    let mut selected = None;
    for bag in pointers(d, data, "channelbag_array", "ActionChannelBag", 1024)? {
        if d.i(bag, "slot_handle")? == handle {
            ensure!(selected.is_none(), "duplicate lamp channel bag");
            selected = Some(bag);
        }
    }
    pointers(
        d,
        selected.context("missing lamp channels")?,
        "fcurve_array",
        "FCurve",
        3,
    )
}

// A single source export has one sampling schedule. Multiple lights can
// reference the same F-curve. Retain only its requested samples.
pub(super) struct Curves<'a> {
    times: &'a [i32],
    samples: std::collections::BTreeMap<u64, Vec<f32>>,
    remaining: usize,
}

impl<'a> Curves<'a> {
    pub(super) fn new(times: &'a [i32]) -> Self {
        Self {
            times,
            samples: Default::default(),
            remaining: 1_000_000,
        }
    }

    fn values(&mut self, d: &Dna<'_>, curve: u64) -> Result<&[f32]> {
        use std::collections::btree_map::Entry;
        Ok(match self.samples.entry(curve) {
            Entry::Occupied(e) => e.into_mut(),
            Entry::Vacant(e) => {
                let keys = curve_keys(d, curve, &mut self.remaining)?;
                e.insert(
                    self.times
                        .iter()
                        .map(|&time| sample(&keys, time))
                        .collect::<Result<_>>()?,
                )
            }
        })
    }
}

fn curve_keys(d: &Dna<'_>, curve: u64, remaining: &mut usize) -> Result<Vec<(f32, f32, bool)>> {
    let group = d.ptr(curve, "grp")?;
    if group != 0 {
        d.require(group, "bActionGroup")?;
        ensure!(d.i(group, "flag")? & (1 << 4) == 0, "muted lamp group");
    }
    // Allow only UI selection, visibility, active and protect flags.
    ensure!(
        d.i(curve, "flag")? & !15 == 0
            && d.ptr(curve, "driver")? == 0
            && d.ptr(curve, "fpt")? == 0
            && d.list(curve, "modifiers")?.is_empty(),
        "unsupported lamp F-curve"
    );
    let n = usize::try_from(d.i(curve, "totvert")?)?;
    ensure!(n > 0, "invalid lamp key count");
    *remaining = remaining
        .checked_sub(n)
        .context("aggregate lamp key limit")?;
    let base = d.ptr(curve, "bezt")?;
    d.item(base, "BezTriple", n - 1)?;
    let mut keys = Vec::with_capacity(n);
    let mut last = f32::NEG_INFINITY;
    for i in 0..n {
        let key = d.item(base, "BezTriple", i)?;
        let [_, _, _, time, value, ..] = d.floats::<9>(key, "vec")?;
        let ipo = d.i(key, "ipo")?;
        ensure!(time > last && (0..=12).contains(&ipo), "invalid lamp key");
        keys.push((time, value, ipo == 1)); // BEZT_IPO_LIN on the outgoing segment.
        last = time;
    }
    Ok(keys)
}

fn sample(keys: &[(f32, f32, bool)], frame: i32) -> Result<f32> {
    let t = f64::from(frame);
    let end = keys.partition_point(|&(x, _, _)| f64::from(x) < t);
    let &(x1, y1, _) = keys.get(end).context("lamp extrapolation")?;
    if f64::from(x1) == t {
        return Ok(y1);
    }
    let &(x0, y0, linear) = keys
        .get(..end)
        .and_then(|k| k.last())
        .context("lamp extrapolation")?;
    ensure!(
        linear,
        "nonlinear lamp sample between keys at frame {frame}"
    );
    let u = (t - f64::from(x0)) / (f64::from(x1) - f64::from(x0));
    Ok((f64::from(y0) * (1. - u) + f64::from(y1) * u) as f32)
}

fn animated<const N: usize>(
    d: &Dna<'_>,
    owner: u64,
    id: [u8; 2],
    path: &str,
    base: [f32; N],
    curves: &mut Curves<'_>,
) -> Result<Vec<[f32; N]>> {
    let mut result = vec![base; curves.times.len()];
    let adt = d.ptr(owner, "adt")?;
    if adt == 0 {
        return Ok(result);
    }
    let mut seen = [false; N];
    for curve in channels(d, adt, id)? {
        ensure!(
            d.text(d.ptr(curve, "rna_path")?, "")? == path,
            "unsupported lamp animation path"
        );
        let axis = usize::try_from(d.i(curve, "array_index")?)?;
        let used = seen.get_mut(axis).context("invalid lamp channel")?;
        ensure!(!*used, "duplicate lamp channel");
        *used = true;
        for (&value, values) in curves.values(d, curve)?.iter().zip(&mut result) {
            *values.get_mut(axis).context("invalid lamp channel")? = value;
        }
    }
    Ok(result)
}

fn srgb(linear: f32) -> f32 {
    let x = f64::from(linear).clamp(0., 1.);
    if x <= 0.0031308 {
        (12.92 * x) as f32
    } else {
        (1.055 * x.powf(1. / 2.4) - 0.055) as f32
    }
}

pub(super) fn read(
    d: &Dna<'_>,
    obj: u64,
    basis: Mat3,
    curves: &mut Curves<'_>,
    scale: f64,
    issues: &mut Vec<Value>,
) -> Result<Lamp> {
    let name = d
        .text(obj, "id.name")?
        .strip_prefix("OB")
        .filter(|s| !s.is_empty())
        .context("invalid lamp name")?
        .to_owned();
    let data = d.ptr(obj, "data")?;
    d.require(data, "Lamp")?;
    ensure!(
        d.ptr(data, "id.lib")? == 0
            && d.ptr(data, "id.override_library")? == 0
            && d.ptr(data, "ipo")? == 0
            && d.ptr(data, "nodetree")? == 0
            && d.i(data, "use_nodes")? == 0,
        "unsupported lamp dependency"
    );
    ensure!(scale.is_finite() && scale > 0., "invalid lamp scale");
    let (local, position) = super::local(d, obj)?;
    let rotation = super::orient(basis, local);
    // The local matrix includes positive per-axis scale. Light frames carry
    // rotation and source-space translation only, even for area emitters.
    let [a, b, c] =
        [rotation.x_axis, rotation.y_axis, rotation.z_axis].map(Vec3::normalize_or_zero);
    let locations = animated(d, obj, *b"OB", "location", position.to_array(), curves)?;
    // The field named energy in the file is a legacy compatibility value.
    let energies = animated(
        d,
        data,
        *b"LA",
        "energy",
        [d.f(data, "energy_new")?],
        curves,
    )?;
    let hidden = d.i(obj, "restrictflag")? & (1 << 2) != 0;
    let mode = d.i(data, "mode")?;
    let shadows = mode & 1 != 0;
    let scalar = |field: &str| d.f(data, field).map(f64::from);
    let color = [d.f(data, "r")?, d.f(data, "g")?, d.f(data, "b")?].map(srgb);
    let (kind, gain, radians, dimensions) = match d.i(data, "type")? {
        0 => ("POINT", 2., PI, [0.1; 2]),
        1 => ("SUN", 0., PI, [0.1; 2]),
        2 => ("SPOT", 13., scalar("spotsize")?, [0.1; 2]),
        4 => {
            let width = scalar("area_size")?;
            let height = match d.i(data, "area_shape")? {
                0 | 4 => width,
                1 | 5 => scalar("area_sizey")?,
                _ => bail!("unsupported area lamp shape"),
            };
            ("AREA", 14., scalar("area_spread")?, [width, height])
        }
        _ => bail!("unsupported lamp type"),
    };
    let cutoff = if mode & (1 << 20) != 0 {
        scalar("att_dist")?
    } else {
        0.
    };
    ensure!(
        cutoff >= 0. && radians >= 0. && dimensions.iter().all(|&x| x >= 0.),
        "invalid lamp dimensions"
    );
    let angle = radians.to_degrees().min(180.) as f32;
    let size = dimensions.map(|x| (x * scale).clamp(0.001, 2048.) as f32);
    let radius = if cutoff == 0. { 12. } else { cutoff * scale };
    let range = radius.clamp(0.01, 60.);
    let sun = kind == "SUN";
    let mut clipped = radius > 60.;
    let mut keys = Vec::with_capacity(curves.times.len());
    for (location, [energy]) in locations.into_iter().zip(energies) {
        let p = super::apply_basis(basis, Vec3::from_array(location));
        let energy = if hidden {
            0.
        } else {
            f64::from(energy).max(0.)
        };
        let power = if sun {
            energy / (PI * 0.5)
        } else {
            energy * scale.powi(2) * gain / (PI.powi(2) * range.powi(2))
        };
        ensure!(power.is_finite(), "invalid lamp brightness");
        clipped |= power > 1000.;
        let key = LampKey {
            frame: [a.x, b.x, c.x, p.x, a.y, b.y, c.y, p.y, a.z, b.z, c.z, p.z],
            color,
            brightness: power.min(1000.) as f32,
            range: range as f32,
            angle,
            size,
        };
        ensure!(key.valid(), "invalid lamp sample for {name}");
        keys.push(key);
    }
    issues.push(json!({
        "code": if sun { "sun_metadata" } else { "approximate_falloff" },
        "object": name, "clipped": clipped,
    }));
    Ok(Lamp {
        name,
        kind: kind.to_owned(),
        shadows,
        keys,
    })
}
