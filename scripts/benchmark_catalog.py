#!/usr/bin/env python3
"""Synthetic merge/serialization benchmark; no school, personal data or service."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from sjtu_course_watch.catalog import Catalog


def run(cls, optimized, size):
    catalog = cls()
    categories = [{"id": "synthetic-category", "label": "合成测试类别"}]
    rows = [{"id": f"{i:032x}", "code": f"TEST{i}", "className": f"TEST{i}-01",
             "name": f"合成课程{i}", "categoryIds": ["synthetic-category"],
             "teachers": "合成教师", "schedule": "合成时间", "notes": "合成备注" * 20,
             "detailFields": {"上课教师": "合成教师", "选课备注": "合成备注" * 20},
             "detailsComplete": True, "observedAt": 1000} for i in range(size)]
    started = time.perf_counter()
    for start in range(0, size, 5):
        catalog.merge({"categories": categories, "courses": rows[start:start + 5]}, 1000)
        snapshot = catalog.snapshot(detached=False) if optimized else catalog.snapshot()
        output = json.dumps(snapshot, ensure_ascii=False, indent=None if optimized else 2,
                            separators=(",", ":") if optimized else None)
    elapsed = time.perf_counter() - started
    return elapsed, len(output.encode()), catalog.snapshot()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline-ref', help='Optional Git revision to compare against')
    parser.add_argument('--courses', type=int, default=1500)
    parser.add_argument('--repeats', type=int, default=3)
    args = parser.parse_args()
    new = [run(Catalog, True, args.courses) for _ in range(args.repeats)]
    if not args.baseline_ref:
        print(json.dumps({'courses': args.courses, 'batchSize': 5, 'repeats': args.repeats,
                          'seconds': round(statistics.median(x[0] for x in new), 3),
                          'bytes': new[-1][1], 'schoolRequests': 0}))
        return
    source = None
    for path in ['src/sjtu_course_watch/catalog.py', 'catalog.py']:
        result = subprocess.run(['git', 'show', f'{args.baseline_ref}:{path}'], cwd=ROOT, text=True, capture_output=True)
        if result.returncode == 0:
            source = result.stdout
            break
    if source is None:
        raise SystemExit('Catalog source not found at the requested Git revision')
    baseline = {'__name__': 'benchmark_baseline'}
    exec(compile(source, 'baseline-catalog.py', 'exec'), baseline)
    old = [run(baseline['Catalog'], False, args.courses) for _ in range(args.repeats)]
    assert old[-1][2] == new[-1][2], 'Optimization changed directory output'
    before, after = statistics.median(x[0] for x in old), statistics.median(x[0] for x in new)
    print(json.dumps({'scope': 'synthetic merge + JSON serialization, excludes disk and school latency',
                      'courses': args.courses, 'batchSize': 5, 'repeats': args.repeats,
                      'baselineSeconds': round(before, 3), 'optimizedSeconds': round(after, 3),
                      'speedup': round(before / after, 2), 'baselineBytes': old[-1][1],
                      'optimizedBytes': new[-1][1], 'sameDirectory': True}, ensure_ascii=False))


if __name__ == '__main__':
    main()
