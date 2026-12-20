//! Preserve extremities when reducing a disconnected assembly.

use meshopt::SimplifyVertex;

// Locking an extremal vertex alone does not force any incident triangle to
// survive. If a collapse can strand a tip, pin one original face touching
// each extremum. At most six triangles need protecting, even on large props.
pub(super) fn lock_faces(idx: &[u32], pos: &[[f32; 3]], flags: &mut [SimplifyVertex]) {
    let mut bounds = [[(idx[0], 0); 2]; 3];
    for (face, tri) in idx.chunks_exact(3).enumerate() {
        for &v in tri {
            for (axis, [min, max]) in bounds.iter_mut().enumerate() {
                let value = pos[v as usize][axis];
                if value < pos[min.0 as usize][axis] {
                    *min = (v, face);
                }
                if value > pos[max.0 as usize][axis] {
                    *max = (v, face);
                }
            }
        }
    }
    for (_, face) in bounds.into_iter().flatten() {
        for &v in &idx[face * 3..][..3] {
            flags[v as usize] = SimplifyVertex::Lock;
        }
    }
}

#[test]
fn an_extremal_vertex_keeps_a_whole_face() {
    let points = [
        [-1., -1., -1.],
        [1., 1., 1.],
        [0., 0.5, 0.],
        [2., 0., 0.],
        [1.9, 0.1, 0.],
        [1.9, 0., 0.1],
        [0., 0., 0.],
    ];
    let mut flags = vec![SimplifyVertex::Priority; points.len()];
    lock_faces(&[0, 1, 2, 3, 4, 5, 1, 2, 6], &points, &mut flags);
    assert_eq!(flags[0..6], [SimplifyVertex::Lock; 6]);
    assert_eq!(flags[6], SimplifyVertex::Priority);
}
