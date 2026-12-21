"""Run two trusted, local copies of the counter at the same cutoff. Numbers only."""
import datetime
import importlib.util
import json
import sys
from collections import Counter
import usage

def compare(old, now):
    results = {}
    for name, code in [('previous', old), ('current', usage)]:
        stats = Counter()
        cost, _ = code.scan(usage.HOME, now, stats)
        results[name] = dict(day=cost['day'], month=cost['month'], **stats)
    return results

if __name__ == '__main__':
    try:
        spec = importlib.util.spec_from_file_location('previous', sys.argv[1])
        old = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        print(json.dumps(compare(old, datetime.datetime.now()), allow_nan=False))
    except Exception:
        sys.exit(1)
