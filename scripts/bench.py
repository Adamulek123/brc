"""Measure a Windows release executable, including process startup and all evidence writes."""
from ctypes import Structure, POINTER, WinError, byref, c_size_t, sizeof, windll
from ctypes.wintypes import BOOL, DWORD, HANDLE
from pathlib import Path
import argparse
import hashlib
import json
import statistics
import subprocess
import time


class Memory(Structure):
    _fields_ = [('size', DWORD), ('faults', DWORD)] + [
        (name, c_size_t) for name in ('peak_ws', 'ws', 'peak_paged', 'paged',
                                    'peak_nonpaged', 'nonpaged', 'commit', 'peak_commit')]


# Keep the signature local to this Memory type, even if loaded as __main__ too.
stats = windll.psapi['GetProcessMemoryInfo']
stats.argtypes = [HANDLE, POINTER(Memory), DWORD]
stats.restype = BOOL


def process_memory(proc):
    mem = Memory(size=sizeof(Memory))
    if not stats(int(proc._handle), byref(mem), mem.size):
        raise WinError()
    return mem


def control_flags(exe):
    # The original cfbd5cd CLI predates caching and rejects --no-cache.
    help_text = subprocess.check_output([exe, '--help'])
    return ['--no-cache'] if b'--no-cache' in help_text.split() else []


def measure(exe, name, extra):
    cmd = [exe, '--all', '--against', 'baselines/preview.json', '--name', name, *extra]
    start = time.perf_counter()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as child:
        log, _ = child.communicate()
        elapsed = (time.perf_counter() - start) * 1000
        if child.returncode:
            raise RuntimeError(log)
        mem = process_memory(child)
    root = Path('runs') / name
    report = json.loads((root / 'report.json').read_bytes())
    if not report['gate_passed'] or report['completed'] != report['selected']:
        raise RuntimeError(log)
    frames = len(json.loads((root / 'scores.json').read_bytes())['frames'])
    return record(name, elapsed, report['ms'], frames, report.get('reused', 0), mem)


def record(name, wall_ms, engine_ms, frames, reused, mem):
    result = dict(name=name, wall_ms=round(wall_ms, 2), engine_ms=engine_ms, frames=frames,
                  reused=reused, peak_ws=mem.peak_ws, peak_commit=mem.peak_commit)
    print(result, flush=True)
    (Path('runs') / name / 'timing.json').write_text(json.dumps(result, indent=2))
    return result


def medians(results):
    return {k: statistics.median(r[k] for r in results)
            for k in ('wall_ms', 'engine_ms', 'peak_ws', 'peak_commit')}


def outputs(name):
    root = Path('runs') / name
    files = {}
    for path in root.rglob('*'):
        # These three contain elapsed times or cache counters.
        if path.is_file() and path.name not in ('report.json', 'index.html', 'timing.json'):
            with path.open('rb') as f:
                files[path.relative_to(root)] = hashlib.file_digest(f, 'sha256').digest()
    return files


def verify_outputs(groups):
    names = (row['name'] for group in groups for row in group)
    reference = outputs(next(names))
    compared = False
    for name in names:
        files = outputs(name)
        diff = [str(p) for p in files.keys() | reference.keys() if files.get(p) != reference.get(p)]
        if diff:
            raise RuntimeError(f"{name} differs in {len(diff)} files, including {diff[:5]}")
        compared = True
    if compared:
        print(f'{len(reference)} identical outputs per run')
    else:
        print('Only one run, no cross-run comparison')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('executables', type=Path, nargs='+')
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--label', default='perf')
    parser.add_argument('--cold', action='store_true', help='disable cache for candidate executables')
    parser.add_argument('--both', action='store_true', help='time both uncached and warmed candidate')
    parser.add_argument('--verify', action='store_true', help='compare all output bytes after timing')
    args = parser.parse_args()
    if args.repeat < 1 or (args.both and (args.cold or len(args.executables) != 2)):
        parser.error('use positive repeats and exactly two executables with --both (without --cold)')
    modes = []
    for j, exe in enumerate(args.executables):
        if j == 0 and len(args.executables) > 1:
            flags = control_flags(exe)
        else:
            flags = ['--no-cache'] if args.cold or args.both else []
        modes.append((exe, flags))
    if args.both:
        modes.append((args.executables[1], []))
        measure(args.executables[1], f'{args.label}-prime', [])
    times = [[] for _ in modes]
    for i in range(args.repeat):
        for j in (range(len(times)) if i % 2 == 0 else reversed(range(len(times)))):
            exe, extra = modes[j]
            result = measure(exe, f'{args.label}-{j}-{i}', extra)
            warmed = args.both and j == 2
            uncached = '--no-cache' in extra or (j == 0 and len(modes) > 1)
            if (warmed or uncached) and result['reused'] != (result['frames'] if warmed else 0):
                raise RuntimeError(f"Unexpected reuse in {result['name']}")
            times[j].append(result)
    for (exe, extra), results in zip(modes, times):
        print(exe, extra, medians(results))
    if args.verify:
        verify_outputs(times)
