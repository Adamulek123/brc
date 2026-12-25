"""Compare uncached generation via the original CLI, new CLI and JSONL worker."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import time

from bench import control_flags, measure, outputs, process_memory


def request(worker, name, jobs):
    req = {'name': name, 'all': True, 'against': 'baselines/preview.json'}
    if jobs:
        req['jobs'] = jobs
    t = time.perf_counter()
    print(json.dumps(req), file=worker.stdin, flush=True)
    response = json.loads(worker.stdout.readline())
    wall = (time.perf_counter() - t) * 1000
    if response['exit'] != 0:
        raise RuntimeError(response)
    report = response['result']
    if report['reused'] or report['completed'] != report['selected'] or not report['gate_passed']:
        raise RuntimeError('Expected full, successful uncached generation')
    mem = process_memory(worker)
    result = dict(name=name, wall_ms=round(wall, 2), engine_ms=report['ms'], frames=report['frames'],
                  reused=0, peak_ws=mem.peak_ws, peak_commit=mem.peak_commit)
    print(result, flush=True)
    (Path('runs') / name / 'timing.json').write_text(json.dumps(result, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('original', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--label', required=True)
    parser.add_argument('--repeat', type=int, default=5)
    parser.add_argument('--jobs', type=int, choices=range(1, 13))
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error('--repeat must be positive')
    original_flags = control_flags(args.original)
    modes = ['original', 'cli', 'worker']
    times = {key: [] for key in modes}
    extra = ['--no-cache']
    if args.jobs:
        extra += ['--jobs', str(args.jobs)]
    startup = time.perf_counter()
    with subprocess.Popen([args.candidate, '--worker'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as worker:
        print('{"list":true}', file=worker.stdin, flush=True)
        if json.loads(worker.stdout.readline())['exit'] != 0:
            raise RuntimeError('worker did not start')
        print('Worker startup including catalog (ms)', round((time.perf_counter()-startup)*1000, 2))
        try:
            for i in range(args.repeat):
                for key in modes[::1 if i % 2 == 0 else -1]:
                    name = f'{args.label}-{key}-{i}'
                    if key == 'worker':
                        result = request(worker, name, args.jobs)
                    elif key == 'original':
                        result = measure(args.original, name, original_flags)
                    else:
                        result = measure(args.candidate, name, extra)
                    if result['reused']:
                        raise RuntimeError('Unexpected artifact reuse')
                    times[key].append(result)
        finally:
            worker.stdin.close()
    if worker.returncode:
        raise RuntimeError('Worker failed on exit')
    reference = outputs(times['original'][0]['name'])
    for key, trials in times.items():
        print(key, {k: statistics.median(t[k] for t in trials)
                    for k in ('wall_ms', 'engine_ms', 'peak_ws', 'peak_commit')})
        for row in trials:
            if outputs(row['name']) != reference:
                raise RuntimeError('Different outputs in ' + row['name'])
    print(f'{len(reference)} identical files per trial')


if __name__ == '__main__':
    main()
