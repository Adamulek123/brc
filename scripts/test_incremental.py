"""Check cache invalidation with a real material edit in a disposable copy."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def run(exe, cwd, name, *args):
    subprocess.run([exe, '--all', '--name', name, *args], cwd=cwd, check=True,
                   stdout=subprocess.DEVNULL)
    out = cwd / 'runs' / name
    report = json.loads((out / 'report.json').read_bytes())
    assert report['gate_passed']
    return out, report['reused']


def check(exe, work):
    shutil.copytree('fixtures', work / 'fixtures')
    shutil.copy('cases.json', work)
    before, hits = run(exe, work, 'before', '--against', Path('baselines/preview.json').resolve())
    assert hits == 0
    frame = Path('weave/16.json')
    source = work / 'fixtures' / frame
    data = json.loads(source.read_bytes())
    data['meshes'][0]['colors'][0][0] += 0.003
    source.write_text(json.dumps(data, separators=(',', ':')))
    clean, hits = run(exe, work, 'fresh', '--no-cache')
    assert hits == 0
    # A probe must neither read the old previews nor warm the edited frame.
    probe, hits = run(exe, work, 'probe', '--scores-only', '--against', clean / 'scores.json')
    assert hits == 0 and sorted(p.name for p in probe.iterdir()) == ['report.json', 'scores.json']
    assert (probe / 'scores.json').read_bytes() == (clean / 'scores.json').read_bytes()
    after, hits = run(exe, work, 'incremental', '--against', clean / 'scores.json')
    count = len(json.loads((clean / 'scores.json').read_bytes())['frames'])
    assert hits == count - 1

    def artifacts(folder):
        return {p.relative_to(folder) for p in folder.rglob('*') if p.is_file()} - {
            Path('report.json'), Path('index.html')
        }

    expected = artifacts(clean)
    actual = artifacts(after)
    assert actual == expected, actual ^ expected
    changed = set()
    for rel in sorted(expected):
        data = (clean / rel).read_bytes()
        assert data == (after / rel).read_bytes(), rel
        if data != (before / rel).read_bytes():
            changed.add(rel)
        del data
    assert changed == {frame, frame.with_suffix('.png'), frame.with_name('16-compare.png'),
                       Path('Benchmark.rbxlx'), Path('scores.json')}, changed
    print(f'One changed frame, {hits} reused, every output matches clean generation')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError("Enable assertions for incremental checks")
    Path('.local').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=Path('.local').resolve()) as temp:
        check(Path(sys.argv[1]).resolve(), Path(temp))
