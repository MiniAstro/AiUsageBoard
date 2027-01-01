import base64
import datetime as dt
import http.client
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import usage as u


def _make_jwt(payload_dict):
    header = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').decode().rstrip('=')
    body = base64.urlsafe_b64encode(json.dumps(payload_dict).encode()).decode().rstrip('=')
    return f'{header}.{body}.sig'


class TestUsage(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.state = self.root / 'state'
        salt_patch = patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(self.root / 'test-hash-salt')})
        salt_patch.start()
        self.addCleanup(salt_patch.stop)

    def session(self, name, timestamps):
        folder = self.root / '.codex/sessions'
        folder.mkdir(parents=True, exist_ok=True)
        info = dict(total_token_usage=dict(total_tokens=110), last_token_usage=dict(
            total_tokens=110, input_tokens=100, cached_input_tokens=60, output_tokens=10))
        events = [dict(type='session_meta', payload=dict(id=name)),
                  dict(type='turn_context', payload=dict(model='gpt-6.3-astra'))]
        events += [dict(type='event_msg', timestamp=t.astimezone().isoformat(),
                        payload=dict(type='token_count', info=info)) for t in timestamps]
        file = folder / (name + '.jsonl')
        file.write_text('\n'.join(map(json.dumps, events)))
        return file

    def test_no_legacy_helpers_or_partial_redaction(self):
        source = Path(u.__file__).read_text(encoding='utf-8')
        lower = source.lower()
        for removed in ('team', 'dynamic_team', 'team_payload', 'team_rows', 'send_masks',
                        'masked_slots', 'aliases'):
            self.assertFalse(hasattr(u, removed), f'Legacy function must stay removed: {removed}')
        self.assertNotIn('partial', lower)
        self.assertNotIn('/users/', lower)
        self.assertNotIn(str(Path.home()).lower() + '/', lower)
        self.assertNotIn('anonymous', lower)
        self.assertIn("'--redact', 'full'", source)

        repo_root = Path(u.__file__).resolve().parent
        readme_text = (repo_root / 'README.md').read_text(encoding='utf-8')
        self.assertNotIn('개인정보는 일절 저장하지 않습니다', readme_text)
        self.assertNotIn('익명', readme_text)

    def test_claude_models_match_beta_collector(self):
        swift = (Path(u.__file__).resolve().parent / 'Beta/Collector.swift').read_text(encoding='utf-8')
        labels = dict(re.findall(r'"(claude-[\w-]+)": "([^"]+)"', swift))
        for model, label in {'claude-fable-5-2': 'Fable 5.2', 'claude-opus-5-6': 'Opus 5.6',
                             'claude-sonnet-5-6': 'Sonnet 5.6', 'claude-opus-5-5': 'Opus 5.5'}.items():
            self.assertEqual(labels[model], label)
        source = Path(u.__file__).read_text(encoding='utf-8')
        self.assertEqual(labels, dict(re.findall(r"'(claude-[\w-]+)': '([^']+)'", source)))

        # (input, output, cache read) USD per million; Haiku also has a >100k tier.
        rates = {}
        for names, values in re.findall(r'case ("claude-.+?): rates = (.+)', swift):
            tiers = [tuple(map(float, t.split(','))) for t in re.findall(r'\(([\d.,]+)\)', values)]
            for model in re.findall(r'"([^"]+)"', names):
                rates[model] = tiers
        self.assertEqual(rates['claude-fable-5-2'], [(8, 40, .2)])
        self.assertEqual(rates['claude-opus-5-6'], [(4, 20, .2)])
        self.assertEqual(rates['claude-sonnet-5-6'], [(2, 10, .1)])
        for model in labels:
            self.assertEqual(u.model_label(model, 'claude'), labels[model])
            for tier, size in enumerate((1000, 200000)):
                for field, column in (('input_tokens', 0), ('cache_read_input_tokens', 2)):
                    counts = dict(input_tokens=0, output_tokens=10, cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0)
                    counts[field] = size
                    actual = u.price(model, counts)
                    if model not in rates:
                        self.assertIsNone(actual)
                        continue
                    want = rates[model][min(tier, len(rates[model]) - 1)]
                    self.assertAlmostEqual(actual, (size * want[column] + 10 * want[1]) / 1e6, places=12)

    def test_prices(self):
        a = dict(input_tokens=100, output_tokens=10, cache_read_input_tokens=20,
                 cache_creation_input_tokens=9, cache_creation=dict(
                     ephemeral_1h_input_tokens=4, ephemeral_5m_input_tokens=5))
        for model, micros in [('claude-fable-5-2', 1318), ('claude-opus-5-6', 661), ('claude-sonnet-5-6', 330.5)]:
            self.assertAlmostEqual(u.price(model, a), micros / 1e6, places=12)
        self.assertAlmostEqual(u.price('claude-opus-5-5', a), (400 + 200 + 4 + 32 + 25) / 1e6)
        a.pop('cache_creation')
        self.assertIsNone(u.price('claude-opus-5-5', a))

        b = dict(input_tokens=100, output_tokens=10, cached_input_tokens=60)
        self.assertAlmostEqual(u.price('gpt-6.3-astra', b), 744 / 1e6)
        self.assertIsNone(u.price('unknown', b))
        b['cache_write_input_tokens'] = 5
        self.assertIsNone(u.price('gpt-6.3-astra', b))

        # Gemini 2.5 Pro <= 200k and > 200k tiers (thoughts billed as output, tool as input)
        g_small = dict(input_tokens=1000, output_tokens=200, cached_input_tokens=400, thoughts_tokens=100, tool_tokens=50)
        expected_small = ((1000 - 400 + 50) * 1.25 + (200 + 100) * 10.0 + 400 * 0.125) / 1e6
        self.assertAlmostEqual(u.price('gemini-2.5-pro', g_small), expected_small)
        self.assertAlmostEqual(u.price('gemini-2.5-pro-preview-06-05', g_small), expected_small)

        g_large = dict(input_tokens=250000, output_tokens=1000, cached_input_tokens=50000, thoughts_tokens=500, tool_tokens=0)
        expected_large = ((250000 - 50000) * 2.50 + (1000 + 500) * 15.0 + 50000 * 0.25) / 1e6
        self.assertAlmostEqual(u.price('gemini-2.5-pro', g_large), expected_large)

        # Gemini 2.5 Flash, 2.5 Flash-Lite, 2.0 Flash, unsupported Gemini model
        self.assertAlmostEqual(
            u.price('gemini-2.5-flash', g_small),
            ((650 * 0.30) + (300 * 2.50) + (400 * 0.03)) / 1e6)
        self.assertAlmostEqual(
            u.price('gemini-2.5-flash-lite', g_small),
            ((650 * 0.10) + (300 * 0.40) + (400 * 0.01)) / 1e6)
        self.assertAlmostEqual(
            u.price('gemini-2.0-flash', g_small),
            ((650 * 0.10) + (300 * 0.40) + (400 * 0.025)) / 1e6)
        g_lite = dict(input_tokens=1000, output_tokens=200, cached_input_tokens=0, thoughts_tokens=100, tool_tokens=50)
        self.assertAlmostEqual(
            u.price('gemini-2.0-flash-lite', g_lite),
            (((1000 + 50) * 0.075) + ((200 + 100) * 0.30)) / 1e6)
        self.assertAlmostEqual(
            u.price('gemini-2.0-flash-lite-001', g_lite),
            (((1000 + 50) * 0.075) + ((200 + 100) * 0.30)) / 1e6)
        # Gemini 2.0 Flash-Lite does not support context caching -> cached > 0 rejected
        self.assertIsNone(u.price('gemini-2.0-flash-lite', g_small))
        self.assertIsNone(u.price('gemini-experimental-unknown', g_small))
        # Cached > input rejected
        bad_g = dict(g_small, cached_input_tokens=2000)
        self.assertIsNone(u.price('gemini-2.5-pro', bad_g))

    def test_atomic_rollback_and_privacy(self):
        output = self.root / 'usage.json'
        u.atomic(output, dict(ok=True))
        original = output.read_bytes()
        with patch.object(u.os, 'replace', side_effect=OSError), self.assertRaises(OSError):
            u.atomic(output, {})
        self.assertEqual(output.read_bytes(), original)

    def test_codex_all_local_accounts_and_dedup(self):
        now = dt.datetime.now().astimezone().replace(hour=12)
        directory = self.root / '.codex/sessions'
        directory.mkdir(parents=True)
        path = directory / 'thread.jsonl'
        meta = dict(type='session_meta', payload=dict(id='session', creator_account_id='fixture-A'))
        context = dict(type='turn_context', payload=dict(model='gpt-6.3-astra'))

        def event(num, used, owner=None, source=None):
            info = dict(total_token_usage=dict(total_tokens=110 * num),
                        last_token_usage=dict(total_tokens=110, input_tokens=100, output_tokens=10, cached_input_tokens=60))
            limits = dict(limit_id='codex', plan_type='pro', primary=dict(used_percent=used, window_minutes=300))
            payload = dict(type='token_count', info=info, rate_limits=limits)
            if owner is not None:
                limits['account_id'] = owner
            if source is not None:
                payload['usage_source'] = source
            return dict(type='event_msg', timestamp=(now - dt.timedelta(seconds=10 - num)).isoformat(), payload=payload)

        def read(calls, count):
            path.write_text('\n'.join(map(json.dumps, [meta, context, *calls])))
            with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                    patch.object(u.dt, 'datetime', wraps=dt.datetime) as clock:
                clock.now.return_value = now
                summary = u.local()
            cost = summary['local']
            self.assertEqual(sum(cost['daily'].values()), 110 * count)
            self.assertAlmostEqual(cost['day'] or 0, .000744 * count)
            self.assertEqual(cost['month'], cost['day'])
            self.assertNotIn('fixture', json.dumps(summary))
            return summary['codex']

        first = event(1, 12, 'fixture-A', 'direct')
        second = event(2, 44)
        rows = read([first, second, second], 2)
        self.assertEqual([r['short']['left'] for r in rows], [88, 56])
        self.assertIn('generation', rows[0])
        self.assertEqual(set(rows[1]), {'accountUnverified', 'at', 'short'})
        self.assertTrue(rows[1]['accountUnverified'])

        # All local Codex calls are included regardless of historical usage_source tags
        tagged = read([first, event(2, 44, 'fixture-A', 'custom')], 2)
        self.assertEqual(len(tagged), 1)
        self.assertEqual(tagged[0]['short']['left'], 56)

        # Nanosecond ordering preserved
        base = (now - dt.timedelta(seconds=1)).isoformat(timespec='seconds')
        for owner in (None, 'fixture-A'):
            early, late = event(1, 12, owner), event(2, 44, owner)
            early['timestamp'] = base[:19] + '.123111000' + base[19:]
            late['timestamp'] = base[:19] + '.123111001' + base[19:]
            for order in ([early, late], [late, early]):
                self.assertEqual(read(order, 2)[0]['short']['left'], 56)

        conflict = event(1, 12, 'fixture-A')
        conflict['payload']['account_id'] = 'fixture-B'
        self.assertTrue(read([conflict], 1)[0]['accountUnverified'])
        self.assertTrue(read([event(1, 12, '   ')], 1)[0]['accountUnverified'])

    def test_cli_single_snapshot(self):
        short = dict(windowDurationMins=300, usedPercent=12)
        week = dict(windowDurationMins=10080, usedPercent=44, resetsAt=1800000000)

        def read(a, b, key='private-A', plan='pro', limit='codex'):
            return u.cli_quota(dict(accountId=key, rateLimits=dict(
                limitId=limit, planType=plan, primary=a, secondary=b),
                rateLimitsByLimitId={'codex': dict(primary=short, secondary=week)}), 123)

        full = read(short, week)
        self.assertEqual(full, read(week, short))
        self.assertEqual(full['short'], dict(left=88, reset=None))
        self.assertEqual(full['week'], dict(left=56, reset=1800000000))
        self.assertEqual(full['codexPlan'], 'Pro')
        for slot in (0, 1):
            for win, name, absent in [(short, 'short', 'week'), (week, 'week', 'short')]:
                args = [None, None]
                args[slot] = win
                value = read(*args)
                self.assertEqual(value[name], full[name])
                self.assertNotIn(absent, value)
        self.assertIsNone(read(short, week, key=' '))
        self.assertIsNone(read(short, week, limit='other'))
        self.assertIsNone(read(short, dict(short, usedPercent=89)))
        self.assertIsNone(read(None, dict(short, usedPercent=True)))
        self.assertIsNone(read(None, dict(short, windowDurationMins=60)))
        self.assertNotIn('codexPlan', read(short, None, plan='private'))

        logs = [dict(_hash=full['_hash'], week=full['week']), dict(accountUnverified=True, short=full['short'])]
        single = read(short, None)
        self.assertEqual(u.with_current_quota(logs, single), [single])
        self.assertEqual(u.with_current_quota(logs, None), logs)
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.object(u, 'fetch_teamai_usage', return_value=None), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex') as cli:
            def refresh(value):
                cli.return_value = value
                result = u.local(read_cli=True)
                self.assertNotIn('private', json.dumps(result))
                self.assertNotIn('_hash', json.dumps(result))
                return result['codex']
            first, = refresh(read(short, None))
            second, = refresh(read(None, week, key='private-B', plan=None))
            self.assertNotEqual(first['generation'], second['generation'])
            self.assertNotIn('short', second)
            self.assertNotIn('codexPlan', second)
            self.assertEqual(refresh(None), [])
            self.assertEqual(refresh(read(short, None)), [first])
            self.assertEqual(cli.call_count, 4)

    def test_cli_read_only_stdio(self):
        import sys
        binary = self.root / 'codex'
        binary.write_text('#!' + sys.executable + ' -I\n' + r'''
import sys,json,os,time
assert sys.argv[1:] == ['app-server','--stdio']
init = json.loads(input())
assert init['method'] == 'initialize'
print(json.dumps(dict(id=init['id'],result={})),flush=True)
assert json.loads(input())['method'] == 'initialized'
read = json.loads(input())
assert read['method'] == 'account/rateLimits/read'
mode = os.environ['MODE']
if mode == 'hang': time.sleep(2)
if mode == 'switch': print(json.dumps(dict(method='account/updated')),flush=True)
if mode == 'error': print(json.dumps(dict(id=read['id'],error={})),flush=True)
print(json.dumps(dict(id=read['id'], result=dict(
    accountId='fake-owner',rateLimits=dict(limitId='codex',planType='pro',
        secondary=dict(windowDurationMins=300, usedPercent=12))))),flush=True)
''')
        binary.chmod(0o700)

        def query(mode, timeout=3):
            return u.cli_read(dict(PATH=str(self.root), MODE=mode), timeout=timeout)

        self.assertEqual(query('ok')['short'], dict(left=88, reset=None))
        for mode in ('error', 'switch'):
            with self.assertRaises(ValueError):
                query(mode)
        with self.assertRaises(TimeoutError):
            query('hang', timeout=.2)

    def test_duplicate(self):
        now = dt.datetime.now()
        self.assertIsNone(u.scan(self.root, now)[0]['month'])
        path = self.root / '.codex/sessions'
        path.mkdir(parents=True)
        info = dict(total_token_usage=dict(total_tokens=110),
                    last_token_usage=dict(total_tokens=110, input_tokens=100, cached_input_tokens=60, output_tokens=10))
        events = [dict(type='session_meta', payload=dict(id='session')),
                  dict(type='turn_context', payload=dict(model='gpt-6.3-astra')),
                  dict(type='event_msg', timestamp=now.astimezone().isoformat(),
                       payload=dict(type='token_count', info=info))]
        for name in ('a', 'b'):
            (path / (name + '.jsonl')).write_text('\n'.join(map(json.dumps, events + events[-1:])))
        self.assertAlmostEqual(u.scan(self.root, now)[0]['day'], 744 / 1e6)
        q = u.quota(dict(primary=dict(used_percent=80, window_minutes=10080)), 1)
        self.assertEqual(q['week']['left'], 20)
        self.assertNotIn('short', q)
        audit = u.Counter()
        result = u.scan(self.root, now, audit)
        self.assertEqual(audit['codex_before_events'], 4)
        self.assertEqual(audit['codex_events'], 1)
        self.assertAlmostEqual(audit['codex_before_usd'], 4 * audit['codex_usd'])
        self.assertEqual(result, u.scan(self.root, now))

    def test_claude_repeat(self):
        now = dt.datetime.now()
        path = self.root / '.claude/projects'
        path.mkdir(parents=True)
        data = dict(type='assistant', timestamp=now.astimezone().isoformat(),
                    message=dict(model='claude-opus-5-5', id='x', usage=dict(
                        input_tokens=100, output_tokens=10, cache_read_input_tokens=20,
                        cache_creation_input_tokens=0)))
        file = path / 'sample.jsonl'
        file.write_text(json.dumps(data))
        baseline = u.scan(self.root, now)
        file.write_text((json.dumps(data) + '\n') * 3)
        audit = u.Counter()
        self.assertEqual(baseline, u.scan(self.root, now, audit))
        self.assertEqual(audit['claude_before_events'], 3)
        self.assertEqual(audit['claude_events'], 1)
        self.assertAlmostEqual(audit['claude_before_usd'], 3 * audit['claude_usd'])

    def test_offline_empty(self):
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                patch.object(u.subprocess, 'run', side_effect=OSError), \
                patch.object(u.subprocess, 'Popen', side_effect=OSError):
            result = u.local(read_cli=True)
            self.assertEqual(result['rows'], [])
            self.assertEqual(result['codex'], [])
            self.assertEqual(result['sessions'], [])
            self.assertIsNone(result['local']['day'])

    def test_month_repeat_and_bridge(self):
        now = dt.datetime(2026, 12, 20, 12)
        self.session('a', [dt.datetime(2026, 11, 30, 23), now])
        cost = u.scan(self.root, now)[0]
        self.assertIsNone(cost['month'])
        self.assertIsNone(cost['day'])

        d2 = self.root / 'bridge'
        a_dir = d2 / '.codex/sessions'
        a_dir.mkdir(parents=True)
        with patch.object(self, 'root', d2):
            a = self.session('a', [now - dt.timedelta(seconds=5), now])
            b = self.session('b', [now])
            for order in ([a, b], [b, a]):
                with patch.object(Path, 'rglob', lambda p, _: order if p.name == 'sessions' else []):
                    self.assertAlmostEqual(u.scan(d2, now)[0]['day'], .000744)

    def both_orders(self, now, a, b, expected):
        for order in ([a, b], [b, a]):
            with self.subTest(first=order[0].name), patch.object(
                    Path, 'rglob', lambda p, _: order if p.name == 'sessions' else []):
                cost = u.scan(self.root, now)[0]
                self.assertEqual(cost['month'], expected)
                self.assertEqual(cost['day'], expected)

    def test_separate_month_files(self):
        now = dt.datetime(2026, 12, 20, 12)
        last = dt.datetime(2026, 11, 30, 23)
        old = self.session('a', [last]).rename(self.root / 'old.jsonl')
        os.utime(old, (last.timestamp(), last.timestamp()))
        new = self.session('a', [now])
        self.both_orders(now, old, new, None)
        lines = new.read_text().splitlines()
        event = json.loads(lines[-1])
        event['payload']['info']['total_token_usage']['total_tokens'] = 220
        new.write_text('\n'.join(lines[:-1] + [json.dumps(event)]))
        self.both_orders(now, old, new, .000744)
        event['payload']['info']['total_token_usage']['total_tokens'] = 111
        new.write_text('\n'.join(lines[:-1] + [json.dumps(event)]))
        self.both_orders(now, old, new, None)

    def test_priced_replica_and_boundaries(self):
        from itertools import permutations, product
        now = dt.datetime(2026, 12, 20, 12)
        a, b = self.session('a', [now]), self.session('b', [now])
        b.write_text('\n'.join(line for line in b.read_text().splitlines() if 'turn_context' not in line))
        self.both_orders(now, a, b, .000744)

        root2 = self.root / 'bounds'
        path = root2 / '.codex/sessions'
        path.mkdir(parents=True)

        def write(name, session, when, total, missing):
            info = dict(total_token_usage=dict(total_tokens=total))
            if missing != 'absent':
                info['last_token_usage'] = None if missing == 'null' else dict(
                    total_tokens=110, input_tokens=100, cached_input_tokens=60, output_tokens=10)
            rows = [dict(type='session_meta', payload=dict(id=session))]
            if missing != 'model':
                rows.append(dict(type='turn_context', payload=dict(model='gpt-6.3-astra')))
            rows.append(dict(type='event_msg', timestamp=when.astimezone().isoformat(),
                             payload=dict(type='token_count', info=info)))
            file = path / name
            file.write_text('\n'.join(map(json.dumps, rows)))
            return file

        for date, total, prior, missing, copies in product(
                [dt.datetime(2026, 11, 30, 23), now - dt.timedelta(days=1)],
                [110, 111, 220], ['null', 'absent', 'model', 'full'], ['full', 'null', 'absent', 'model'], range(3)):
            files = [write('prior', 'a', date, 110, prior), write('new', 'a', now, total, missing)]
            files.extend(write('copy' + str(i), str(i), now, total, 'full') for i in range(copies))
            actual = total == 220 and (copies or missing == 'full')
            expected_day = .000744 if actual else None
            expected_month = (int(bool(actual)) + int(date.month == now.month and prior == 'full')) * .000744
            for order in permutations(files):
                with self.subTest(date=date, total=total, prior=prior, missing=missing, copies=copies,
                                  order=[p.name for p in order]), patch.object(
                        Path, 'rglob', lambda p, _: order if p.name == 'sessions' else []):
                    cost = u.scan(root2, now)[0]
                    self.assertEqual((cost['day'], cost['month']), (expected_day, expected_month or None))

    def test_codex_slot_stability_and_registry(self):
        path = self.root / 'slots'

        def slots(keys):
            rows = u.codex_slots([dict(_hash=u.digest(k)) for k in keys], path)
            self.assertNotIn('_hash', json.dumps(rows))
            return [row['slot'] for row in rows]

        self.assertEqual(slots(['b']), [0])
        self.assertEqual(slots(['a', 'b']), [0, 1])
        self.assertEqual(slots(['a']), [1])
        self.assertEqual(slots(['b']), [0])

        reg = self.root / 'registry'
        u.atomic(reg, dict(x=dict(code='ABC123', generation='a' * 32, private='hidden', week=9)))
        rows = [{}]
        u.bind_rows(rows, [], {0: 'x'}, reg)
        self.assertEqual(set(rows[0]), {'code', 'generation'})

        registry = self.root / 'display-codes.json'
        rows2 = [{}, {}]
        u.bind_rows(rows2, [], {0: 'a', 1: 'b'}, registry)
        original = dict(rows2[1])
        u.atomic(self.root / 'Menu/names.json', dict(labels=[original['code']]))
        u.bind_rows(rows2, [], {0: 'a'}, registry)
        u.bind_rows(rows2, [], {0: 'a', 1: 'b'}, registry)
        self.assertNotEqual(rows2[1]['code'], original['code'])
        self.assertEqual(rows2[1]['generation'], original['generation'])
        self.assertNotEqual(rows2[1]['code'], rows2[0]['code'])

    def test_daily_counts_and_conflicting_cache(self):
        zone = dt.timezone(dt.timedelta(hours=9))
        now = dt.datetime(2026, 12, 20, 0, 10, tzinfo=zone)
        path = self.root / '.claude/projects'
        path.mkdir(parents=True)

        def event(key, when, n):
            return json.dumps(dict(type='assistant', timestamp=when.astimezone(dt.timezone.utc).isoformat(),
                message=dict(id=key, model='unknown', usage=dict(input_tokens=n, output_tokens=n,
                    cache_creation_input_tokens=n, cache_read_input_tokens=n))))

        data = [event('x', now, 3), event('x', now, 3), event('zero', now - dt.timedelta(minutes=11), 0),
                event('first', now - dt.timedelta(days=83), 1), event('past', now - dt.timedelta(days=84), 2)]
        (path / 'test.jsonl').write_text('\n'.join(data))
        self.session('a', [now, now])
        self.session('b', [now])
        costs = u.scan(self.root, now)[0]
        self.assertEqual(costs['daily'], {'2026-12-20': 122, '2026-12-19': 0, '2026-09-28': 4})
        self.assertEqual(costs['day'], .000744)
        self.assertEqual(costs['month'], .000744)

        root2 = self.root / 'conflict'
        with patch.object(self, 'root', root2):
            a = self.session('a', [now])
            b = self.session('b', [now])
            b.write_text(b.read_text().replace('"cached_input_tokens": 60', '"cached_input_tokens": 50'))
            for files in ([a, b], [b, a]):
                with patch.object(Path, 'rglob', lambda p, _: files if p.name == 'sessions' else []):
                    cost = u.scan(root2, now)[0]
                    self.assertIsNone(cost['day'])
                    self.assertEqual(cost['daily'], {now.date().isoformat(): 110})

    def test_month_boundary_exhausted_codex_quota_lookback(self):
        zone = dt.timezone(dt.timedelta(hours=9))
        now = dt.datetime(2026, 12, 1, 10, 0, tzinfo=zone)
        observed = dt.datetime(2026, 11, 30, 19, 0, tzinfo=zone)
        future_reset = int((now + dt.timedelta(days=5)).timestamp())
        directory = self.root / '.codex/sessions'
        directory.mkdir(parents=True)
        events = [
            dict(type='session_meta', payload=dict(id='cross-month')),
            dict(type='turn_context', payload=dict(model='gpt-6.3-astra')),
            dict(type='event_msg', timestamp=observed.isoformat(), payload=dict(
                type='token_count',
                rate_limits=dict(
                    limit_id='codex',
                    account_id='cross-month-owner',
                    secondary=dict(window_minutes=10080, used_percent=100, resets_at=future_reset),
                ),
                info=dict(
                    total_token_usage=dict(total_tokens=110),
                    last_token_usage=dict(total_tokens=110, input_tokens=100, output_tokens=10, cached_input_tokens=60),
                ),
            )),
        ]
        (directory / 'cross.jsonl').write_text('\n'.join(map(json.dumps, events)))
        _, quotas = u.scan(self.root, now)
        self.assertEqual(len(quotas), 1)
        self.assertEqual(quotas[0]['week'], dict(left=0, reset=future_reset))
        self.assertEqual(quotas[0]['_hash'], u.digest('cross-month-owner'))

    def test_standalone_claude_oauth_multi_profile_and_fallbacks(self):
        claude_dir = self.root / '.claude'
        claude_dir.mkdir(parents=True)
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)
        secret_token = 'sk-ant-oat01-super-secret-token-value'
        cred_payload = dict(claudeAiOauth=dict(
            accessToken=secret_token,
            refreshToken='sk-ant-ort01-secret-refresh',
            expiresAt=future_ms,
            subscriptionType='pro',
            rateLimitTier='default_claude_pro',
            accountUuid='acct-uuid-private-1111',
            organizationUuid='org-uuid-private-2222',
            email='private-owner@example.invalid',
        ))
        (claude_dir / '.credentials.json').write_text(json.dumps(cred_payload))
        api_response = dict(
            five_hour=dict(utilization=25.0, resets_at='2026-12-21T12:00:00+00:00', extra='secret-field'),
            seven_day=dict(utilization=100.0, resets_at='2026-12-25T00:00:00+00:00'),
            account_email='private-owner@example.invalid',
        )
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                patch.object(u, 'fetch_teamai_usage', return_value=None), \
                patch.object(u, 'current_codex', return_value=None), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=api_response) as fetch:
            summary = u.local(read_cli=True)
            fetch.assert_called_once_with(secret_token)
        serialized = json.dumps(summary)
        for leaked in (secret_token, 'secret-refresh', 'acct-uuid-private', 'org-uuid-private', 'private-owner', 'secret-field', '_hash'):
            self.assertNotIn(leaked, serialized)
        self.assertEqual(len(summary['rows']), 1)
        row = summary['rows'][0]
        self.assertEqual(row['service'], 'Claude')
        self.assertEqual(row['sourceLabel'], 'Claude Code')
        self.assertEqual(row['claudePlan'], 'Pro')
        self.assertEqual(row['short']['left'], 75.0)
        self.assertEqual(row['week']['left'], 0.0)
        self.assertRegex(row['code'], r'^(?=.*[A-Z])(?=.*[0-9])[A-Z0-9]{6}$')

        # Second Claude profile via CLAUDE_CONFIG_DIR
        extra_dir = self.root / 'claude-work'
        extra_dir.mkdir()
        work_cred = dict(claudeAiOauth=dict(
            accessToken='sk-ant-oat01-work-secret-token',
            expiresAt=future_ms,
            subscriptionType='max',
            rateLimitTier='default_claude_max_20x',
            accountUuid='acct-uuid-work-3333',
            organizationUuid='org-uuid-work-4444',
        ))
        (extra_dir / '.credentials.json').write_text(json.dumps(work_cred))
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(extra_dir)}), \
                patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                patch.object(u, 'fetch_teamai_usage', return_value=None), \
                patch.object(u, 'current_codex', return_value=None), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=api_response) as fetch:
            multi = u.local(read_cli=True)
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(multi['rows']), 2)
        self.assertEqual(len({r['code'] for r in multi['rows']}), 2)
        self.assertEqual(len({r['generation'] for r in multi['rows']}), 2)

        # Expired token skipped without calling API
        cred_payload['claudeAiOauth']['expiresAt'] = int((dt.datetime.now().timestamp() - 60) * 1000)
        (claude_dir / '.credentials.json').write_text(json.dumps(cred_payload))
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                patch.object(u, 'fetch_teamai_usage', return_value=None), \
                patch.object(u, 'current_codex', return_value=None), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'fetch_claude_oauth_usage') as fetch, \
                patch.object(u.subprocess, 'run', side_effect=OSError):
            expired_summary = u.local(read_cli=True)
            fetch.assert_not_called()
        self.assertEqual(expired_summary['rows'], [])

        # Symlinked ~/.claude directory and symlinked/relative CLAUDE_CONFIG_DIR must be rejected
        sym_home = self.root / 'sym-home'
        sym_home.mkdir()
        real_claude = self.root / 'real-claude'
        real_claude.mkdir()
        cred_payload['claudeAiOauth']['expiresAt'] = future_ms
        (real_claude / '.credentials.json').write_text(json.dumps(cred_payload))
        (sym_home / '.claude').symlink_to(real_claude)
        with patch.object(u.subprocess, 'run', side_effect=OSError):
            self.assertIsNone(u.read_claude_oauth_credentials(home=sym_home, state_dir=self.root))
        sym_extra = self.root / 'sym-extra'
        sym_extra.symlink_to(extra_dir)
        for bad_cfg in ('relative/claude-dir', str(sym_extra)):
            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': bad_cfg}), \
                    patch.object(u.subprocess, 'run', side_effect=OSError):
                self.assertEqual(u.read_all_claude_oauth_credentials(home=sym_home, state_dir=self.root), [])

        # Keychain timeout records backoff and skips retries
        (claude_dir / '.credentials.json').unlink()
        state_kc = self.root / 'kc-state'
        with patch.object(u.sys, 'platform', 'darwin'), \
                patch.object(u.subprocess, 'run', side_effect=u.subprocess.TimeoutExpired(['security'], 2)) as run:
            self.assertIsNone(u.read_claude_oauth_credentials(home=self.root, state_dir=state_kc, now=1000.0))
            self.assertEqual(run.call_count, 1)
            self.assertTrue((state_kc / '.claude-keychain-backoff').exists())
            self.assertIsNone(u.read_claude_oauth_credentials(home=self.root, state_dir=state_kc, now=1500.0))
            self.assertEqual(run.call_count, 1)

    def test_keychain_deny_backoff_and_oauth_edge_cases(self):
        state_deny = self.root / 'deny-state'
        responses = [SimpleNamespace(returncode=0, stdout=b''), SimpleNamespace(returncode=128, stdout=b'')]
        with patch.object(u.sys, 'platform', 'darwin'), \
                patch.object(u.subprocess, 'run', side_effect=responses) as run:
            self.assertIsNone(u.read_claude_oauth_credentials(home=self.root, state_dir=state_deny, now=2000.0))
            self.assertEqual(run.call_count, 2)
            backoff = state_deny / '.claude-keychain-backoff'
            self.assertTrue(backoff.exists())
            self.assertEqual(backoff.stat().st_mode & 0o777, 0o600)
            self.assertIsNone(u.read_claude_oauth_credentials(home=self.root, state_dir=state_deny, now=2500.0))
            self.assertEqual(run.call_count, 2)

        # epoch() 1..9 digit fractional seconds
        base_epoch = u.epoch('2026-12-21T12:00:00+00:00')
        self.assertIsNotNone(base_epoch)
        self.assertAlmostEqual(u.epoch('2026-12-21T12:00:00.5Z'), base_epoch + 0.5, places=6)
        self.assertAlmostEqual(u.epoch('2026-12-21T12:00:00.12+00:00'), base_epoch + 0.12, places=6)
        self.assertAlmostEqual(u.epoch('2026-12-21T12:00:00.12345+00:00'), base_epoch + 0.12345, places=6)
        self.assertAlmostEqual(u.epoch('2026-12-21T12:00:00.123456789+00:00'), base_epoch + 0.123456, places=6)
        self.assertIsNone(u.epoch('2026-12-21T12:00:00.1234567890+00:00'))

        for bad_exp in (float('nan'), float('inf'), float('-inf'), True, 'bad'):
            raw = dict(claudeAiOauth=dict(accessToken='tok-valid', expiresAt=bad_exp))
            self.assertIsNone(u._extract_claude_oauth(raw, now=1000.0))

        for exc in (http.client.RemoteDisconnected('closed'), http.client.IncompleteRead(b'partial')):
            with patch.object(u.urllib.request, 'urlopen', side_effect=exc):
                self.assertIsNone(u.fetch_claude_oauth_usage('tok-valid'))

    def test_gemini_oauth_credentials_security_and_quota_parsing(self):
        gem_dir = self.root / '.gemini'
        gem_dir.mkdir(parents=True)
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)
        secret_tok = 'ya29.a0-super-secret-gemini-access-token'
        secret_ref = '1//04-super-secret-gemini-refresh-token'
        secret_email = 'gemini-private@example.invalid'
        id_tok = _make_jwt(dict(sub='google-sub-999999', email=secret_email))

        # 1. Symlink blocked
        target = self.root / 'real_oauth.json'
        target.write_text(json.dumps(dict(access_token=secret_tok, expiry_date=future_ms)))
        (gem_dir / 'oauth_creds.json').symlink_to(target)
        self.assertIsNone(u.read_gemini_oauth_credentials(home=self.root))
        (gem_dir / 'oauth_creds.json').unlink()

        # 2. NaN / Inf / bool / expired rejected
        for bad_exp in (float('nan'), float('inf'), float('-inf'), True, '2026-01-01', int((dt.datetime.now().timestamp() - 60) * 1000)):
            self.assertIsNone(u._extract_gemini_oauth(dict(access_token=secret_tok, expiry_date=bad_exp), now=dt.datetime.now().timestamp()))

        # 3. Valid credentials + flat retrieveUserQuota buckets (picks most conservative + handles variable fractional seconds + 0% exhausted)
        (gem_dir / 'oauth_creds.json').write_text(json.dumps(dict(
            access_token=secret_tok,
            refresh_token=secret_ref,
            id_token=id_tok,
            expiry_date=future_ms,
        )))
        (gem_dir / 'google_accounts.json').write_text(json.dumps(dict(active=secret_email)))

        creds = u.read_gemini_oauth_credentials(home=self.root)
        self.assertIsNotNone(creds)
        self.assertEqual(creds['token'], secret_tok)
        self.assertEqual(creds['hash'], u.digest('gemini-jwt-sub:google-sub-999999'))

        flat_quota = dict(buckets=[
            dict(modelId='gemini-2.5-flash', remainingFraction=0.82, resetTime='2026-12-22T05:00:00.5Z'),
            dict(modelId='gemini-2.5-pro', remainingFraction=0.0, resetTime='2026-12-22T05:00:00.12345Z'),
            dict(modelId='claude-opus', remainingFraction=0.99, resetTime='2026-12-22T05:00:00Z'),
        ])
        parsed_flat = u.parse_gemini_oauth_quota(
            flat_quota, at=1000.0, account_hash=creds['hash'], plan_fields=dict(geminiPlan='AI Pro'))
        self.assertEqual(parsed_flat['service'], 'Gemini')
        self.assertEqual(parsed_flat['sourceLabel'], 'Gemini CLI')
        self.assertEqual(parsed_flat['geminiPlan'], 'AI Pro')
        self.assertEqual(parsed_flat['short']['left'], 0.0)
        self.assertAlmostEqual(parsed_flat['short']['reset'], u.epoch('2026-12-22T05:00:00.12345Z'), places=6)
        self.assertIsNone(parsed_flat['week'])

        # 4. Grouped retrieveUserQuota response (5h + weekly)
        grouped_quota = dict(groups=[
            dict(displayName='Gemini Models', buckets=[
                dict(bucketId='gemini-5h', window='5h', remainingFraction=0.65, resetTime='2026-12-22T06:00:00.12Z'),
                dict(bucketId='gemini-weekly', window='weekly', remainingFraction=0.40, resetTime='2026-12-27T00:00:00Z'),
            ]),
            dict(displayName='Claude and GPT models', buckets=[
                dict(bucketId='3p-5h', window='5h', remainingFraction=0.01, resetTime='2026-12-22T06:00:00Z'),
            ]),
        ])
        parsed_group = u.parse_gemini_oauth_quota(grouped_quota, at=1000.0, account_hash=creds['hash'])
        self.assertEqual(parsed_group['short']['left'], 65.0)
        self.assertEqual(parsed_group['week']['left'], 40.0)

        # 5. Full local(read_cli=True) integration: no secret/email/project leakage
        fetched_mock = dict(
            payload=grouped_quota,
            project_hash=u.digest('gemini-project:secret-gcp-project-id'),
            plan_fields=u.gemini_plan_fields(dict(id='standard-tier', name='Standard')),
        )
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.object(u, 'fetch_teamai_usage', return_value=None), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_codex', return_value=None), \
                patch.object(u, 'fetch_gemini_oauth_quota', return_value=fetched_mock) as fetch_g:
            summary = u.local(read_cli=True)
            fetch_g.assert_called_once_with(secret_tok)
        serialized = json.dumps(summary)
        for leaked in (secret_tok, secret_ref, id_tok, secret_email, 'google-sub-999999', 'secret-gcp-project-id', '_hash'):
            self.assertNotIn(leaked, serialized)
        self.assertEqual(len(summary['rows']), 1)
        g_row = summary['rows'][0]
        self.assertEqual(g_row['service'], 'Gemini')
        self.assertEqual(g_row['sourceLabel'], 'Gemini CLI')
        self.assertEqual(g_row['geminiPlan'], 'Business')
        self.assertEqual(g_row['short']['left'], 65.0)
        self.assertEqual(g_row['week']['left'], 40.0)
        self.assertRegex(g_row['code'], r'^(?=.*[A-Z])(?=.*[0-9])[A-Z0-9]{6}$')

        # 6. Network / HTTPException / timeout fallback returns None on first failure without redundant second POST
        for exc in (http.client.RemoteDisconnected('closed'), TimeoutError('timed out')):
            with patch.object(u.urllib.request, 'urlopen', side_effect=exc) as mocked_open:
                self.assertIsNone(u.fetch_gemini_oauth_quota(secret_tok))
                self.assertEqual(mocked_open.call_count, 1)

    def test_gemini_local_sessions_tokens_cost_heatmap_and_privacy(self):
        zone = dt.timezone(dt.timedelta(hours=9))
        now = dt.datetime(2026, 12, 22, 10, 0, tzinfo=zone)
        # Project 1: SHA-256 hash dir with .project_root containing /Users/<user>/...
        p1_dir = self.root / '.gemini/tmp' / ('a' * 64)
        (p1_dir / 'chats').mkdir(parents=True)
        (p1_dir / '.project_root').write_text('/Users/john.doe/projects/gemini-app\n')
        session_json = dict(
            sessionId='gem-sess-1',
            messages=[
                dict(id='u1', timestamp=(now - dt.timedelta(minutes=20)).isoformat(),
                     type='user', content='TOP SECRET USER PROMPT DO NOT LEAK'),
                dict(id='m1', timestamp=(now - dt.timedelta(minutes=15)).isoformat(),
                     type='gemini', model='gemini-2.5-pro', content='SECRET ASSISTANT REPLY',
                     tokens=dict(input=1000, output=200, cached=400, thoughts=100, tool=50, total=1350)),
                # Duplicate message id should be counted once
                dict(id='m1', timestamp=(now - dt.timedelta(minutes=15)).isoformat(),
                     type='gemini', model='gemini-2.5-pro',
                     tokens=dict(input=1000, output=200, cached=400, thoughts=100, tool=50, total=1350)),
            ],
        )
        (p1_dir / 'chats/session-2026-12-22.json').write_text(json.dumps(session_json))

        # Project 2: JSONL format with unsupported Gemini model + private username dir (must fall back to 세션 <8hex>)
        p2_dir = self.root / '.gemini/tmp/john.doe-secret'
        (p2_dir / 'chats').mkdir(parents=True)
        (p2_dir / '.project_root').write_text('/Users/john.doe/john-doe-private\n')
        jsonl_lines = [
            json.dumps(dict(sessionId='gem-sess-2', type='session_start')),
            json.dumps(dict(
                id='m2', timestamp=(now - dt.timedelta(minutes=5)).isoformat(),
                role='model', model='gemini-experimental-next',
                usageMetadata=dict(promptTokenCount=500, candidatesTokenCount=100,
                                   cachedContentTokenCount=0, thoughtsTokenCount=50, toolUsePromptTokenCount=0),
            )),
        ]
        (p2_dir / 'chats/session-2.jsonl').write_text('\n'.join(jsonl_lines))

        # Symlinked chat file must be ignored
        outside = self.root / 'outside.json'
        outside.write_text(json.dumps(dict(sessionId='symlink-sess', messages=[
            dict(id='msym', timestamp=(now - dt.timedelta(minutes=1)).isoformat(),
                 type='gemini', model='gemini-2.5-pro', tokens=dict(input=9999, output=9999, cached=0))
        ])))
        (p1_dir / 'chats/session-link.json').symlink_to(outside)

        sessions = []
        audit = u.Counter()
        with patch.object(Path, 'name', new_callable=lambda: property(lambda p: 'john.doe' if p == self.root else os.path.basename(str(p)))):
            cost, _ = u.scan(self.root, now, audit=audit, sessions_out=sessions)

        serialized = json.dumps(sessions)
        for forbidden in ('/Users/', 'john.doe', 'john-doe', 'TOP SECRET', 'SECRET ASSISTANT', 'symlink-sess'):
            self.assertNotIn(forbidden, serialized)

        self.assertEqual(len(sessions), 2)
        s_pro = next(s for s in sessions if s['projectName'] == 'gemini-app')
        s_unsup = next(s for s in sessions if s['projectName'].startswith('세션 '))
        self.assertEqual(s_pro['provider'], 'gemini')
        self.assertEqual(s_pro['model'], 'Gemini 2.5 Pro')
        self.assertEqual(s_pro['tokens'], 1350)
        self.assertEqual(s_pro['calls'], 1)
        expected_pro_cost = ((1000 - 400 + 50) * 1.25 + (200 + 100) * 10.0 + 400 * 0.125) / 1e6
        self.assertAlmostEqual(s_pro['cost'], expected_pro_cost)

        # Unsupported Gemini model: tokens included in heatmap & session, cost is None ("단가 미지원")
        self.assertEqual(s_unsup['provider'], 'gemini')
        self.assertEqual(s_unsup['tokens'], 650)
        self.assertIsNone(s_unsup['cost'])
        self.assertEqual(cost['daily'][now.date().isoformat()], 1350 + 650)
        self.assertAlmostEqual(cost['day'], expected_pro_cost)
        self.assertAlmostEqual(cost['month'], expected_pro_cost)
        self.assertEqual(audit['gemini_events'], 2)
        self.assertEqual(audit['gemini_excluded'], 1)
        self.assertEqual(audit['gemini_duplicates'], 1)

    def test_gemini_null_optional_tokens_and_privacy_no_fallback(self):
        # 1. Explicit null optional fields normalize to 0; bool/str/negative/overflow still rejected
        self.assertEqual(
            u._normalize_gemini_tokens(dict(tokens=dict(
                input=500, output=100, cached=None, thoughts=None, tool=None))),
            dict(input_tokens=500, output_tokens=100, cached_input_tokens=0, thoughts_tokens=0, tool_tokens=0))
        self.assertEqual(
            u._normalize_gemini_tokens(dict(usageMetadata=dict(
                promptTokenCount=500, candidatesTokenCount=100,
                cachedContentTokenCount=None, thoughtsTokenCount=None, toolUsePromptTokenCount=None))),
            dict(input_tokens=500, output_tokens=100, cached_input_tokens=0, thoughts_tokens=0, tool_tokens=0))
        for bad_val in (True, False, '0', -1, 10**10 + 1):
            self.assertIsNone(u._normalize_gemini_tokens(dict(tokens=dict(input=500, output=100, cached=bad_val))))
            self.assertIsNone(u._normalize_gemini_tokens(dict(tokens=dict(input=500, output=100, thoughts=bad_val))))
            self.assertIsNone(u._normalize_gemini_tokens(dict(usageMetadata=dict(
                promptTokenCount=500, candidatesTokenCount=100, toolUsePromptTokenCount=bad_val))))

        # 2. Privacy-rejected .project_root must NOT fall back to proj_dir.name
        for slug, root_path in (
            ('otheruser-slug', '/Users/otheruser\n'),
            ('otheruser-app', '/Users/otheruser/otheruser-app\n'),
            ('hidden-slug', '/Users/exampleuser/.ssh\n'),
        ):
            d = self.root / 'proj-check' / slug
            d.mkdir(parents=True, exist_ok=True)
            (d / '.project_root').write_text(root_path)
            self.assertIsNone(u.project_from_gemini_dir(d, current_user='exampleuser'))

        # 3. Privacy-rejected explicit cwd / projectRoot inside chat logs must NOT fall back to dir_project
        zone = dt.timezone(dt.timedelta(hours=9))
        now = dt.datetime(2026, 12, 22, 10, 0, tzinfo=zone)
        for idx, (slug, bad_cwd) in enumerate((
            ('safe-looking-slug-a', '/Users/otheruser'),
            ('safe-looking-slug-b', '/Users/exampleuser/.ssh'),
        )):
            p_dir = self.root / '.gemini/tmp' / slug
            (p_dir / 'chats').mkdir(parents=True, exist_ok=True)
            doc = dict(
                sessionId=f'priv-gem-{idx}',
                messages=[
                    dict(id=f'm-{idx}-1', timestamp=(now - dt.timedelta(minutes=2)).isoformat(),
                         type='gemini', model='gemini-2.5-flash', cwd=bad_cwd,
                         tokens=dict(input=100, output=50, cached=None, thoughts=None, tool=None)),
                    dict(id=f'm-{idx}-2', timestamp=(now - dt.timedelta(minutes=1)).isoformat(),
                         type='gemini', model='gemini-2.5-flash',
                         tokens=dict(input=100, output=50, cached=None, thoughts=None, tool=None)),
                ],
            )
            (p_dir / 'chats' / f'session-{idx}.json').write_text(json.dumps(doc))

        sessions = []
        with patch.object(Path, 'name', new_callable=lambda: property(lambda p: 'exampleuser' if p == self.root else os.path.basename(str(p)))):
            u.scan(self.root, now, sessions_out=sessions)
        self.assertEqual(len(sessions), 2)
        for s in sessions:
            self.assertTrue(s['projectName'].startswith('세션 '), f"Unexpected fallback name: {s['projectName']}")
            self.assertNotIn('safe-looking-slug', s['projectName'])
            self.assertEqual(s['tokens'], 300)
            self.assertEqual(s['calls'], 2)

    def test_sessions_privacy_dedup_and_determinism(self):
        self.assertEqual(u.project_from_cwd('/Users/exampleuser/workspace/projects/demo-app', 'exampleuser'), 'demo-app')
        self.assertIsNone(u.project_from_cwd('/Users/exampleuser', 'exampleuser'))
        self.assertIsNone(u.project_from_cwd('/', 'exampleuser'))
        self.assertIsNone(u.project_from_cwd('/Users/exampleuser/.claude', 'exampleuser'))
        self.assertIsNone(u.project_from_cwd('/System/Volumes/Data/Users/otheruser', 'exampleuser'))
        self.assertEqual(u.project_from_cwd('/System/Volumes/Data/Users/otheruser/projects/my-app', 'exampleuser'), 'my-app')
        self.assertIsNone(u.project_from_cwd('/System/Volumes/Data/Users/otheruser/otheruser-app', 'exampleuser'))
        self.assertIsNone(u.project_from_cwd('/Users/john.doe/john-doe-repo', 'john.doe'))
        self.assertEqual(u.project_from_cwd('/Users/john-doe/projects/my-app', 'john-doe'), 'my-app')
        self.assertEqual(u.project_from_claude_dir('-System-Volumes-Data-Users-otheruser-projects-my-app', 'exampleuser'), 'my-app')
        self.assertIsNone(u.project_from_claude_dir('-System-Volumes-Data-Users-otheruser', 'exampleuser'))
        self.assertEqual(u.project_from_claude_dir('-Users-john-doe-projects-my-app', 'john.doe'), 'my-app')
        self.assertIsNone(u.project_from_claude_dir('-Users-john-doe', 'john.doe'))
        self.assertIsNone(u.project_from_claude_dir('-Users-john-doe-john-doe-repo', 'john.doe'))
        self.assertIsNone(u.project_from_claude_dir('-Users-exampleuser--ssh', 'exampleuser'))
        self.assertIsNone(u.project_from_claude_dir('-Users-exampleuser--claude', 'exampleuser'))
        self.assertIsNone(u.project_from_claude_dir('-Users-exampleuser--github', 'exampleuser'))
        self.assertEqual(u.project_from_claude_dir('-Users-exampleuser--github-repos-builder', 'exampleuser'), 'builder')
        self.assertIsNone(u.project_from_claude_dir('-Users', 'exampleuser'))
        self.assertIsNone(u.project_from_claude_dir('-tmp-secret', 'exampleuser'))
        self.assertEqual(u.project_from_claude_dir('projA', 'exampleuser'), 'projA')

        zone = dt.timezone(dt.timedelta(hours=9))
        now = dt.datetime(2026, 12, 21, 6, 0, tzinfo=zone)
        c_dir = self.root / '.claude/projects/-Users-exampleuser-projects-web-portal'
        c_dir.mkdir(parents=True)
        tie_ts = (now - dt.timedelta(hours=1)).isoformat()
        old_ts = (now - dt.timedelta(days=35)).isoformat()
        c_events = [
            dict(type='assistant', timestamp=tie_ts, sessionId='claude-s1',
                 message=dict(id='m1', model='claude-sonnet-5-5', usage=dict(input_tokens=1000, output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0))),
            dict(type='assistant', timestamp=tie_ts, sessionId='claude-s1',
                 message=dict(id='m2', model='claude-opus-5-5', usage=dict(input_tokens=1000, output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0))),
            dict(type='assistant', timestamp=old_ts, sessionId='claude-old', cwd='/Users/exampleuser/work/old-proj',
                 message=dict(id='m-old', model='claude-opus-5-5', usage=dict(input_tokens=500, output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0))),
        ]
        (c_dir / 's1.jsonl').write_text('\n'.join(map(json.dumps, c_events)))
        for folder_name in ('.codex/sessions', '.codex/archived_sessions'):
            d = self.root / folder_name
            d.mkdir(parents=True, exist_ok=True)
            codex_events = [
                dict(type='session_meta', payload=dict(id='codex-dup', cwd='/Users/exampleuser/repos/backend-api')),
                dict(type='turn_context', payload=dict(model='gpt-6.3-astra')),
                dict(type='event_msg', timestamp=(now - dt.timedelta(minutes=10)).isoformat(), payload=dict(
                    type='token_count',
                    info=dict(total_token_usage=dict(total_tokens=1100),
                              last_token_usage=dict(total_tokens=1100, input_tokens=1000, output_tokens=100, cached_input_tokens=0)),
                )),
            ]
            (d / 'dup.jsonl').write_text('\n'.join(map(json.dumps, codex_events)))
        sessions = []
        u.scan(self.root, now, sessions_out=sessions)
        self.assertEqual(len(sessions), 2)
        self.assertNotIn('/Users/', json.dumps(sessions))
        self.assertNotIn('exampleuser', json.dumps(sessions))
        codex_s = next(s for s in sessions if s['provider'] == 'codex')
        claude_s = next(s for s in sessions if s['provider'] == 'claude')
        self.assertEqual(codex_s['projectName'], 'backend-api')
        self.assertEqual(codex_s['tokens'], 1100)
        self.assertEqual(codex_s['calls'], 1)
        self.assertEqual(codex_s['model'], 'Astra 6.3')
        self.assertEqual(claude_s['projectName'], 'web-portal')
        self.assertEqual(claude_s['tokens'], 2000)
        self.assertEqual(claude_s['calls'], 2)
        self.assertEqual(claude_s['model'], 'Opus 5.5')

    def _make_teamai_payload(self, count, *, include_gemini=True, include_codex=True, gemini_error=False):
        accounts = []
        for i in range(count):
            au = f'acct-uuid-{i:04d}-1111-2222-333344445555'
            ou = f'org-uuid-{i:04d}-aaaa-bbbb-ccccddddeeee'
            windows = {
                '7d': dict(usage=1 if i == count - 1 else round(0.1 * ((i % 5) + 1), 2),
                           resetsAt='2026-12-27T20:00:00.5Z'),
            }
            if i != count - 1:
                windows['5h'] = dict(usage=0.25, resetsAt='2026-12-22T05:00:00.12345Z')
            accounts.append(dict(
                id=f'{au}:{ou}',
                label=f'account #{i + 1}',
                email=f'leaked-user-{i}@example.invalid',
                enabled=True,
                plan='default_claude_max_20x' if i == count - 1 else ('default_claude_max_5x' if i % 2 == 0 else 'default_claude_pro'),
                measuredAt='2026-12-21T16:00:00.500Z',
                windows=windows,
                error=None,
                measureError=None,
            ))
        providers = dict(claude=dict(accounts=accounts))
        if include_codex:
            providers['codex'] = dict(accounts=[dict(
                id='codex-teamai-must-ignore',
                label='account #1',
                enabled=True,
                plan='pro',
                measuredAt='2026-12-21T16:00:00.500Z',
                windows=dict(primary=dict(usage=0.5, resetsAt='2026-12-27T00:00:00Z')),
            )])
        payload = dict(source='live', generatedAt='2026-12-21T16:00:01Z', providers=providers)
        if include_gemini:
            payload['gemini'] = dict(
                measuredAt='2026-12-21T16:00:00.250Z',
                measureError='failed' if gemini_error else None,
                groups=[
                    dict(name='Gemini Models', windows=dict(
                        **{'5h': dict(usage=0.15, resetsAt='2026-12-21T20:00:00.5Z')},
                        weekly=dict(usage=0.77, resetsAt='2026-12-27T05:00:00.12Z'),
                    )),
                    dict(name='Claude and GPT models', windows=dict(
                        **{'5h': dict(usage=0.99, resetsAt='2026-12-21T20:00:00Z')},
                        weekly=dict(usage=0.99, resetsAt='2026-12-27T05:00:00Z'),
                    )),
                ],
            )
        return payload

    def test_teamai_absent_standalone_only(self):
        empty_bin = self.root / 'empty-bin'
        empty_bin.mkdir()
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)
        claude_dir = self.root / '.claude'
        claude_dir.mkdir()
        (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-solo-only',
            expiresAt=future_ms,
            subscriptionType='pro',
            rateLimitTier='default_claude_pro',
            accountUuid='solo-au-1',
            organizationUuid='solo-ou-1',
        ))))
        gem_dir = self.root / '.gemini'
        gem_dir.mkdir()
        (gem_dir / 'oauth_creds.json').write_text(json.dumps(dict(
            access_token='ya29.solo-gemini-token',
            id_token=_make_jwt(dict(sub='solo-gem-sub')),
            expiry_date=future_ms,
        )))
        claude_resp = dict(five_hour=dict(utilization=20.0, resets_at='2026-12-22T05:00:00Z'))
        gem_resp = dict(
            payload=dict(buckets=[dict(modelId='gemini-2.5-pro', remainingFraction=0.75, resetTime='2026-12-22T05:00:00Z')]),
            project_hash=None,
            plan_fields=dict(geminiPlan='AI Pro'),
        )
        codex_row = u.cli_quota(dict(accountId='solo-codex', rateLimits=dict(
            limitId='codex', planType='pro',
            secondary=dict(windowDurationMins=10080, usedPercent=100, resetsAt=1900000000),
        )), 1000.0)
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.dict(os.environ, {'PATH': str(empty_bin)}, clear=False), \
                patch.object(u, 'find_teamai', return_value=None), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=claude_resp), \
                patch.object(u, 'fetch_gemini_oauth_quota', return_value=gem_resp), \
                patch.object(u, 'current_codex', return_value=codex_row):
            summary = u.local(read_cli=True)
        self.assertEqual([r['service'] for r in summary['rows']], ['Claude', 'Gemini'])
        self.assertEqual(summary['rows'][0]['sourceLabel'], 'Claude Code')
        self.assertEqual(summary['rows'][1]['sourceLabel'], 'Gemini CLI')
        self.assertEqual(len(summary['codex']), 1)
        self.assertEqual(summary['codex'][0]['week']['left'], 0)
        self.assertNotIn(None, summary['rows'])

    def test_teamai_dynamic_accounts_and_gemini_privacy(self):
        for n in (2, 5, 9):
            with self.subTest(account_count=n):
                sub_state = self.root / f'state-{n}'
                payload = self._make_teamai_payload(n, include_gemini=True, include_codex=True)
                # Pre-populate display-codes.json to verify existing 6-char codes and generations are preserved
                first_id = payload['providers']['claude']['accounts'][0]['id']
                existing_reg = {
                    'claude:' + u.digest(first_id): dict(code='K9M2P4', generation='a' * 32),
                    'gemini:models': dict(code='G7H8J9', generation='b' * 32),
                }
                u.atomic(sub_state / 'display-codes.json', existing_reg)
                with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', sub_state), \
                        patch.object(u, 'fetch_teamai_usage', return_value=payload), \
                        patch.object(u, 'current_claude_accounts', return_value=[]), \
                        patch.object(u, 'current_gemini_oauth') as gem_oauth, \
                        patch.object(u, 'current_codex', return_value=None):
                    summary = u.local(read_cli=True)
                    gem_oauth.assert_not_called()
                serialized = json.dumps(summary)
                for forbidden in ('leaked-user', '@example.invalid', 'acct-uuid-', 'org-uuid-', 'codex-teamai', '_hash'):
                    self.assertNotIn(forbidden, serialized)
                claude_rows = [r for r in summary['rows'] if r['service'] == 'Claude']
                gemini_rows = [r for r in summary['rows'] if r['service'] == 'Gemini']
                self.assertEqual(len(claude_rows), n)
                self.assertEqual(len(gemini_rows), 1)
                self.assertEqual(summary['codex'], [])
                self.assertEqual(claude_rows[0]['code'], 'K9M2P4')
                self.assertEqual(claude_rows[0]['generation'], 'a' * 32)
                self.assertEqual(claude_rows[0]['claudeTier'], 'Max5x')
                self.assertEqual(claude_rows[-1]['claudeTier'], 'Max')
                self.assertEqual(claude_rows[-1]['week']['left'], 0)
                self.assertAlmostEqual(claude_rows[-1]['week']['reset'], u.epoch('2026-12-27T20:00:00.5Z'), places=6)
                self.assertIsNone(claude_rows[-1]['short'])
                self.assertEqual(gemini_rows[0]['code'], 'G7H8J9')
                self.assertEqual(gemini_rows[0]['generation'], 'b' * 32)
                self.assertAlmostEqual(gemini_rows[0]['short']['left'], 85.0)
                self.assertAlmostEqual(gemini_rows[0]['week']['left'], 23.0)

    def test_teamai_standalone_merge_and_dedup(self):
        payload = self._make_teamai_payload(2, include_gemini=True)
        dup_au, dup_ou = payload['providers']['claude']['accounts'][0]['id'].split(':', 1)
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)

        # Primary ~/.claude matches TeamAI account #1 -> must be deduplicated without calling Anthropic API
        claude_dir = self.root / '.claude'
        claude_dir.mkdir()
        (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-dup-token',
            expiresAt=future_ms,
            subscriptionType='max',
            rateLimitTier='default_claude_max_5x',
            accountUuid=dup_au,
            organizationUuid=dup_ou,
        ))))

        # Secondary CLAUDE_CONFIG_DIR is an unregistered distinct account -> must be fetched and appended
        extra_dir = self.root / 'claude-unregistered'
        extra_dir.mkdir()
        (extra_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-extra-unique-token',
            expiresAt=future_ms,
            subscriptionType='pro',
            rateLimitTier='default_claude_pro',
            accountUuid='unregistered-au-9999',
            organizationUuid='unregistered-ou-9999',
        ))))

        # Standalone Gemini CLI also exists -> deduplicated when TeamAI Gemini exists
        gem_dir = self.root / '.gemini'
        gem_dir.mkdir()
        (gem_dir / 'oauth_creds.json').write_text(json.dumps(dict(
            access_token='ya29.dup-gemini-token',
            id_token=_make_jwt(dict(sub='gem-sub-dup')),
            expiry_date=future_ms,
        )))

        oauth_resp = dict(
            five_hour=dict(utilization=10.0, resets_at='2026-12-22T05:00:00Z'),
            seven_day=dict(utilization=30.0, resets_at='2026-12-28T00:00:00Z'),
        )
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(extra_dir)}), \
                patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.object(u, 'fetch_teamai_usage', return_value=payload), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=oauth_resp) as fetch_c, \
                patch.object(u, 'fetch_gemini_oauth_quota') as fetch_g, \
                patch.object(u, 'current_codex', return_value=None):
            summary = u.local(read_cli=True)
            fetch_c.assert_called_once_with('sk-ant-extra-unique-token')
            fetch_g.assert_not_called()

        claude_rows = [r for r in summary['rows'] if r['service'] == 'Claude']
        gemini_rows = [r for r in summary['rows'] if r['service'] == 'Gemini']
        self.assertEqual(len(claude_rows), 3)
        self.assertEqual(len(gemini_rows), 1)
        solo_rows = [r for r in claude_rows if r.get('sourceLabel') == 'Claude Code']
        self.assertEqual(len(solo_rows), 1)
        self.assertEqual(solo_rows[0]['claudePlan'], 'Pro')
        self.assertEqual(solo_rows[0]['short']['left'], 90.0)

        # Partial identity (au-only, ou-only) and identity-less local token are also deduplicated against TeamAI
        for case_oauth in (
            dict(accessToken='tok-au', expiresAt=future_ms, accountUuid=dup_au),
            dict(accessToken='tok-ou', expiresAt=future_ms, organizationUuid=dup_ou),
            dict(accessToken='tok-anon', expiresAt=future_ms),
        ):
            (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=case_oauth)))
            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': ''}), \
                    patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                    patch.object(u, 'fetch_teamai_usage', return_value=payload), \
                    patch.object(u, 'fetch_claude_oauth_usage', return_value=oauth_resp) as fetch_c, \
                    patch.object(u, 'current_codex', return_value=None):
                deduped = u.local(read_cli=True)
                fetch_c.assert_not_called()
            self.assertEqual(len([r for r in deduped['rows'] if r['service'] == 'Claude']), 2)

        # When TeamAI Gemini has measureError (or is absent), standalone Gemini CLI OAuth takes over
        gem_err_payload = self._make_teamai_payload(2, include_gemini=True, gemini_error=True)
        gem_oauth_resp = dict(
            payload=dict(buckets=[dict(modelId='gemini-2.5-flash', remainingFraction=0.6, resetTime='2026-12-22T05:00:00Z')]),
            project_hash=None,
            plan_fields=dict(geminiPlan='AI Pro'),
        )
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.object(u, 'fetch_teamai_usage', return_value=gem_err_payload), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=None), \
                patch.object(u, 'fetch_gemini_oauth_quota', return_value=gem_oauth_resp) as fetch_g, \
                patch.object(u, 'current_codex', return_value=None):
            fallback_gem = u.local(read_cli=True)
            fetch_g.assert_called_once_with('ya29.dup-gemini-token')
        gemini_rows = [r for r in fallback_gem['rows'] if r['service'] == 'Gemini']
        self.assertEqual(len(gemini_rows), 1)
        self.assertEqual(gemini_rows[0]['sourceLabel'], 'Gemini CLI')
        self.assertEqual(gemini_rows[0]['geminiPlan'], 'AI Pro')

    def test_teamai_discovery_security_and_failure_fallbacks(self):
        import sys
        # 1. Symlink to valid 0o755 executable in mise node bin is accepted
        mise_bin = self.root / '.local/share/mise/installs/node/v24/bin'
        mise_bin.mkdir(parents=True)
        real_cli = self.root / 'teamai_real.py'
        real_cli.write_text('#!' + sys.executable + ' -I\n' + r'''
import json, os, sys, time
assert sys.argv[1:] == ['usage', '--json', '--redact', 'full']
mode = os.environ.get('TEAMAI_TEST_MODE', 'ok')
if mode == 'fail':
    sys.exit(1)
if mode == 'hang':
    time.sleep(2)
if mode == 'badjson':
    print('{not-json')
    sys.exit(0)
print(json.dumps({'providers': {'claude': {'accounts': []}}}))
''')
        real_cli.chmod(0o755)
        link = mise_bin / 'teamai'
        link.symlink_to(real_cli)

        env = dict(PATH=f'relative/bin:{mise_bin}')
        self.assertEqual(u.find_teamai(env), str(link))

        # World-writable target rejected
        real_cli.chmod(0o777)
        self.assertIsNone(u.find_teamai(env))
        real_cli.chmod(0o755)

        # Broken symlink rejected
        broken_dir = self.root / 'broken-bin'
        broken_dir.mkdir()
        (broken_dir / 'teamai').symlink_to(self.root / 'nonexistent-target')
        self.assertIsNone(u.find_teamai(dict(PATH=str(broken_dir))))

        # 2. Execution success, failure, invalid JSON, timeout
        with patch.object(u, 'HOME', self.root):
            with patch.dict(os.environ, {'TEAMAI_TEST_MODE': 'ok', 'PATH': str(mise_bin)}):
                self.assertEqual(u.fetch_teamai_usage(timeout=3), {'providers': {'claude': {'accounts': []}}})
            for mode in ('fail', 'badjson'):
                with patch.dict(os.environ, {'TEAMAI_TEST_MODE': mode, 'PATH': str(mise_bin)}):
                    self.assertIsNone(u.fetch_teamai_usage(timeout=3))
            with patch.dict(os.environ, {'TEAMAI_TEST_MODE': 'hang', 'PATH': str(mise_bin)}):
                self.assertIsNone(u.fetch_teamai_usage(timeout=0.2))

        # 3. Failure/timeout falls back cleanly to standalone Claude Code account
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)
        claude_dir = self.root / '.claude'
        claude_dir.mkdir()
        (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-fallback-token',
            expiresAt=future_ms,
            subscriptionType='pro',
            accountUuid='fb-au',
            organizationUuid='fb-ou',
        ))))
        oauth_resp = dict(five_hour=dict(utilization=15.0, resets_at='2026-12-22T05:00:00Z'))
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.dict(os.environ, {'TEAMAI_TEST_MODE': 'fail', 'PATH': str(mise_bin)}), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=oauth_resp), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            summary = u.local(read_cli=True)
        self.assertEqual(len(summary['rows']), 1)
        self.assertEqual(summary['rows'][0]['sourceLabel'], 'Claude Code')
        self.assertEqual(summary['rows'][0]['short']['left'], 85.0)

    def test_claude_json_oauth_account_fallback_and_profile_isolation(self):
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)
        payload = self._make_teamai_payload(2, include_gemini=False)
        team_au, team_ou = payload['providers']['claude']['accounts'][0]['id'].split(':', 1)
        oauth_resp = dict(
            five_hour=dict(utilization=20.0, resets_at='2026-12-22T05:00:00Z'),
            seven_day=dict(utilization=40.0, resets_at='2026-12-28T00:00:00Z'),
        )

        # 1. Standard macOS Keychain stores token only; ~/.claude.json oauthAccount supplies accountUuid/organizationUuid.
        keychain_token_only = json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-kc-unregistered',
            expiresAt=future_ms,
            subscriptionType='pro',
            rateLimitTier='default_claude_pro',
        ))).encode('utf-8')
        (self.root / '.claude.json').write_text(json.dumps(dict(oauthAccount=dict(
            accountUuid='solo-macos-au-1111',
            organizationUuid='solo-macos-ou-2222',
            emailAddress='secret-macos-user@example.invalid',
            displayName='Secret Person',
        ))))

        def fake_security(cmd, **kwargs):
            if '-s' in cmd and cmd[cmd.index('-s') + 1] == 'Claude Code-credentials':
                if '-w' in cmd:
                    return SimpleNamespace(returncode=0, stdout=keychain_token_only)
                return SimpleNamespace(returncode=0, stdout=b'')
            return SimpleNamespace(returncode=44, stdout=b'')

        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u.sys, 'platform', 'darwin'), \
                patch.object(u.subprocess, 'run', side_effect=fake_security), \
                patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.object(u, 'fetch_teamai_usage', return_value=payload), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=oauth_resp) as fetch_c, \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            summary = u.local(read_cli=True)
            fetch_c.assert_called_once_with('sk-ant-kc-unregistered')
        serialized = json.dumps(summary)
        for forbidden in ('secret-macos-user', 'Secret Person', 'solo-macos-au', 'solo-macos-ou', 'sk-ant-kc'):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(len(summary['rows']), 3)
        solo = [r for r in summary['rows'] if r.get('sourceLabel') == 'Claude Code']
        self.assertEqual(len(solo), 1)
        self.assertEqual(solo[0]['short']['left'], 80.0)

        # 2. When ~/.claude.json oauthAccount matches a TeamAI account, Keychain token-only credential is deduplicated.
        (self.root / '.claude.json').write_text(json.dumps(dict(oauthAccount=dict(
            accountUuid=team_au,
            organizationUuid=team_ou,
            emailAddress='secret-dup@example.invalid',
        ))))
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u.sys, 'platform', 'darwin'), \
                patch.object(u.subprocess, 'run', side_effect=fake_security), \
                patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.object(u, 'fetch_teamai_usage', return_value=payload), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=oauth_resp) as fetch_c, \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            deduped = u.local(read_cli=True)
            fetch_c.assert_not_called()
        self.assertEqual(len(deduped['rows']), 2)

        # 3. Custom CLAUDE_CONFIG_DIR uses ONLY its own .claude.json and never borrows ~/.claude.json.
        extra_dir = self.root / 'claude-custom-profile'
        extra_dir.mkdir()
        (extra_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-custom-no-ids',
            expiresAt=future_ms,
            subscriptionType='pro',
        ))))
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(extra_dir)}), \
                patch.object(u.subprocess, 'run', side_effect=OSError):
            found = u.read_all_claude_oauth_credentials(home=self.root, state_dir=self.state)
        self.assertEqual(len(found), 1)
        self.assertFalse(found[0]['has_identity'])
        self.assertEqual(found[0]['hash'], u.digest('claude-oauth:local'))

        (extra_dir / '.claude.json').write_text(json.dumps(dict(oauthAccount=dict(
            accountUuid='custom-dir-au',
            organizationUuid='custom-dir-ou',
            emailAddress='custom-secret@example.invalid',
        ))))
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(extra_dir)}), \
                patch.object(u.subprocess, 'run', side_effect=OSError):
            found_with_cfg = u.read_all_claude_oauth_credentials(home=self.root, state_dir=self.state)
        self.assertEqual(len(found_with_cfg), 1)
        self.assertTrue(found_with_cfg[0]['has_identity'])
        self.assertEqual(found_with_cfg[0]['hash'], u.digest('custom-dir-au:custom-dir-ou'))

        # 4. Symlinked ~/.claude.json is rejected.
        real_cfg = self.root / 'real_claude.json'
        real_cfg.write_text(json.dumps(dict(oauthAccount=dict(accountUuid='sym-au', organizationUuid='sym-ou'))))
        (self.root / '.claude.json').unlink()
        (self.root / '.claude.json').symlink_to(real_cfg)
        self.assertIsNone(u._read_claude_account_ids(self.root / '.claude.json'))

        # 5. CLAUDE_CONFIG_DIR Keychain fallback works when .credentials.json is absent OR corrupt,
        #    and pairs with $CLAUDE_CONFIG_DIR/.claude.json oauthAccount (never ~/.claude.json).
        kc_dir = self.root / 'claude-kc-profile'
        kc_dir.mkdir()
        (kc_dir / '.claude.json').write_text(json.dumps(dict(oauthAccount=dict(
            accountUuid='kc-custom-au',
            organizationUuid='kc-custom-ou',
            emailAddress='kc-custom-secret@example.invalid',
        ))))
        kc_service = 'Claude Code-credentials-' + u.hashlib.sha256(str(kc_dir.resolve()).encode()).hexdigest()[:8]
        kc_secret = json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-kc-custom-dir-token',
            expiresAt=future_ms,
            subscriptionType='max',
            rateLimitTier='default_claude_max_20x',
        ))).encode('utf-8')

        def fake_custom_kc(cmd, **kwargs):
            if '-s' in cmd and cmd[cmd.index('-s') + 1] == kc_service:
                if '-w' in cmd:
                    return SimpleNamespace(returncode=0, stdout=kc_secret)
                return SimpleNamespace(returncode=0, stdout=b'')
            return SimpleNamespace(returncode=44, stdout=b'')

        for cred_content in (None, '{corrupt-json'):
            cred_file = kc_dir / '.credentials.json'
            if cred_content is None:
                cred_file.unlink(missing_ok=True)
            else:
                cred_file.write_text(cred_content)
            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(kc_dir)}), \
                    patch.object(u.sys, 'platform', 'darwin'), \
                    patch.object(u.subprocess, 'run', side_effect=fake_custom_kc):
                kc_found = u.read_all_claude_oauth_credentials(home=self.root, state_dir=self.state)
            self.assertEqual(len(kc_found), 1)
            self.assertEqual(kc_found[0]['token'], 'sk-ant-kc-custom-dir-token')
            self.assertTrue(kc_found[0]['has_identity'])
            self.assertEqual(kc_found[0]['hash'], u.digest('kc-custom-au:kc-custom-ou'))
            self.assertEqual(kc_found[0]['plan_fields'], dict(claudeTier='Max', claudePlan='Max'))

    def test_teamai_missing_measured_at_and_single_uuid_dedup(self):
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)
        # 1. Missing/invalid measuredAt on TeamAI Claude & Gemini rows are skipped so standalone OAuth can take over.
        bad_payload = dict(
            providers=dict(claude=dict(accounts=[
                dict(id='bad-au:bad-ou', enabled=True, measuredAt=None,
                     windows={'5h': dict(usage=0.2, resetsAt='2026-12-22T05:00:00Z')}),
                dict(id='bad-au-2:bad-ou-2', enabled=True, measuredAt='not-a-timestamp',
                     windows={'5h': dict(usage=0.3, resetsAt='2026-12-22T05:00:00Z')}),
            ])),
            gemini=dict(
                measuredAt=None,
                measureError=None,
                groups=[dict(name='Gemini Models', windows={'5h': dict(usage=0.1, resetsAt='2026-12-22T05:00:00Z')})],
            ),
        )
        c_rows, g_row, dedup = u.parse_teamai_usage(bad_payload)
        self.assertEqual(c_rows, [])
        self.assertIsNone(g_row)
        self.assertEqual(dedup, set())

        claude_dir = self.root / '.claude'
        claude_dir.mkdir()
        (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-fallback-bad-ts',
            expiresAt=future_ms,
            accountUuid='bad-au',
            organizationUuid='bad-ou',
        ))))
        gem_dir = self.root / '.gemini'
        gem_dir.mkdir()
        (gem_dir / 'oauth_creds.json').write_text(json.dumps(dict(
            access_token='ya29.fallback-gem-bad-ts',
            id_token=_make_jwt(dict(sub='gem-sub-fb')),
            expiry_date=future_ms,
        )))
        claude_resp = dict(five_hour=dict(utilization=10.0, resets_at='2026-12-22T05:00:00Z'))
        gem_resp = dict(
            payload=dict(buckets=[dict(modelId='gemini-2.5-pro', remainingFraction=0.9, resetTime='2026-12-22T05:00:00Z')]),
            project_hash=None,
            plan_fields=dict(geminiPlan='AI Pro'),
        )
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.object(u, 'fetch_teamai_usage', return_value=bad_payload), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=claude_resp) as fetch_c, \
                patch.object(u, 'fetch_gemini_oauth_quota', return_value=gem_resp) as fetch_g, \
                patch.object(u, 'current_codex', return_value=None):
            summary = u.local(read_cli=True)
            fetch_c.assert_called_once_with('sk-ant-fallback-bad-ts')
            fetch_g.assert_called_once_with('ya29.fallback-gem-bad-ts')
        self.assertEqual([(r['service'], r.get('sourceLabel')) for r in summary['rows']],
                         [('Claude', 'Claude Code'), ('Gemini', 'Gemini CLI')])

        # 2. Single-UUID TeamAI Claude id (no ':') deduplicates against standalone au-only credentials.
        single_uuid = 'single-acct-uuid-1234-5678'
        single_payload = dict(providers=dict(claude=dict(accounts=[dict(
            id=single_uuid, enabled=True, measuredAt='2026-12-21T16:00:00Z',
            windows={'5h': dict(usage=0.2, resetsAt='2026-12-22T05:00:00Z')},
        )])))
        _, _, single_dedup = u.parse_teamai_usage(single_payload)
        self.assertIn(u.digest(single_uuid), single_dedup)
        self.assertIn(u.digest('claude-oauth:' + single_uuid), single_dedup)
        (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-au-only-dup',
            expiresAt=future_ms,
            accountUuid=single_uuid,
        ))))
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.object(u, 'fetch_teamai_usage', return_value=single_payload), \
                patch.object(u, 'fetch_claude_oauth_usage') as fetch_c, \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            deduped = u.local(read_cli=True)
            fetch_c.assert_not_called()
        self.assertEqual(len(deduped['rows']), 1)

    def test_find_teamai_world_writable_dir_and_timeout_killpg(self):
        import signal
        import sys
        import time as _time

        # 1. World-writable candidate directory (0o777) containing a 0o755 executable must be rejected.
        ww_dir = self.root / 'world-writable-bin'
        ww_dir.mkdir()
        ww_exe = ww_dir / 'teamai'
        ww_exe.write_text('#!/bin/sh\necho "{}"\n')
        ww_exe.chmod(0o755)
        ww_dir.chmod(0o777)
        try:
            self.assertIsNone(u.find_teamai(dict(PATH=str(ww_dir))))
            # Symlink from safe dir into world-writable target parent must also be rejected.
            safe_dir = self.root / 'safe-bin'
            safe_dir.mkdir(mode=0o755)
            (safe_dir / 'teamai').symlink_to(ww_exe)
            self.assertIsNone(u.find_teamai(dict(PATH=str(safe_dir))))
        finally:
            ww_dir.chmod(0o755)

        # 2. Timeout kills entire process group (wrapper + spawned child) via os.killpg(SIGKILL).
        pg_dir = self.root / 'pg-bin'
        pg_dir.mkdir(mode=0o755)
        pid_file = self.root / 'child.pid'
        wrapper = pg_dir / 'teamai'
        wrapper.write_text('#!' + sys.executable + ' -I\n' + r'''
import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
with open(os.environ['CHILD_PID_FILE'], 'w') as f:
    f.write(str(child.pid))
time.sleep(30)
''')
        wrapper.chmod(0o755)

        with patch.object(u, 'HOME', self.root), \
                patch.dict(os.environ, {'PATH': str(pg_dir), 'CHILD_PID_FILE': str(pid_file)}), \
                patch.object(u.os, 'killpg', wraps=os.killpg) as mock_killpg:
            self.assertIsNone(u.fetch_teamai_usage(timeout=0.35))
            self.assertGreaterEqual(mock_killpg.call_count, 1)
            self.assertEqual(mock_killpg.call_args[0][1], signal.SIGKILL)

        if pid_file.exists():
            child_pid = int(pid_file.read_text().strip())
            # Give the OS a brief moment to finish reaping the killed process group.
            alive = True
            for _ in range(20):
                try:
                    os.kill(child_pid, 0)
                    _time.sleep(0.05)
                except ProcessLookupError:
                    alive = False
                    break
            self.assertFalse(alive, f'Child process {child_pid} survived timeout killpg')

    def test_quota_history_record_debounce_prune_and_extract(self):
        import stat
        hist_dir = self.root / 'AiUsageBoard'
        hist_file = hist_dir / 'quota-history.json'
        key = 'claude:' + u.digest('acct-a:org-a')
        base = 1_766_350_000.0
        s_res = base + 14_400.0  # 4h remaining in 5h window
        w_res = base + 400_000.0

        def run_once(at, s_left, w_left, cur_s_res=s_res, cur_w_res=w_res, now_ts=None):
            row = dict(
                at=at,
                service='Claude',
                short=dict(left=s_left, reset=cur_s_res),
                week=dict(left=w_left, reset=cur_w_res),
            )
            u.update_quota_history(
                [row], [], {0: key}, codex_base=1,
                now_ts=at if now_ts is None else now_ts,
                history_file=hist_file,
            )
            return row

        # 1. Initial record creates 0o700 dir and 0o600 file
        r1 = run_once(base, 80.0, 90.0)
        self.assertTrue(hist_file.exists())
        self.assertEqual(stat.S_IMODE(hist_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(hist_file.stat().st_mode), 0o600)
        self.assertEqual(r1['shortHistory'], [dict(at=base, rem=80.0)])
        self.assertEqual(r1['weekHistory'], [dict(at=base, rem=90.0)])

        # 2. Within 60s with identical rem/reset -> debounced (not duplicated)
        r2 = run_once(base + 30.0, 80.0, 90.0)
        self.assertEqual(len(r2['shortHistory']), 1)

        # 3. Within 60s with rem change -> recorded immediately
        r3 = run_once(base + 45.0, 76.0, 90.0)
        self.assertEqual(len(r3['shortHistory']), 2)
        self.assertEqual(r3['shortHistory'][-1]['rem'], 76.0)

        # 4. Within 60s with reset change -> recorded immediately & filters out old window
        new_s_res = base + 55.0 + 17_900.0
        r4 = run_once(base + 55.0, 98.0, 90.0, cur_s_res=new_s_res)
        self.assertEqual(r4['shortHistory'], [dict(at=base + 55.0, rem=98.0)])
        self.assertEqual(len(r4['weekHistory']), 3)

        # 5. >= 60s with unchanged values -> recorded
        r5 = run_once(base + 125.0, 98.0, 90.0, cur_s_res=new_s_res)
        self.assertEqual(len(r5['shortHistory']), 2)

        # 6. 8-day (192h) pruning + 300-point storage cap + 48-point output cap
        old_ts = base - (8 * 86400 + 120)
        many_pts = [dict(at=old_ts, s_rem=50.0, s_res=s_res, w_rem=50.0, w_res=w_res)]
        # Add 320 valid recent points in the same weekly window
        start_recent = base - 320 * 120.0
        for idx in range(320):
            t = start_recent + idx * 120.0
            many_pts.append(dict(
                at=t,
                s_rem=max(0.0, 100.0 - idx * 0.2),
                s_res=s_res,
                w_rem=max(0.0, 95.0 - idx * 0.1),
                w_res=w_res,
            ))
        u.save_quota_history(hist_file, {key: many_pts})
        r6 = run_once(base + 200.0, 30.0, 60.0, cur_s_res=s_res, cur_w_res=w_res)
        stored, writable = u._load_quota_history_with_meta(hist_file)[:2]
        self.assertTrue(writable)
        self.assertLessEqual(len(stored[key]), u.HISTORY_MAX_POINTS)
        self.assertTrue(all(p['at'] >= (base + 200.0) - u.HISTORY_RETENTION_SECONDS for p in stored[key]))
        self.assertLessEqual(len(r6['shortHistory']), u.HISTORY_OUTPUT_MAX_POINTS)
        self.assertLessEqual(len(r6['weekHistory']), u.HISTORY_OUTPUT_MAX_POINTS)
        self.assertEqual(r6['weekHistory'][-1], dict(at=base + 200.0, rem=60.0))
        self.assertEqual(r6['weekHistory'][0]['at'], stored[key][0]['at'])

    def test_quota_history_security_symlinks_corrupt_and_privacy(self):
        # 1. Symlinked history file is rejected on both read & write
        real_target = self.root / 'sensitive.json'
        real_target.write_text('{"sentinel":true}')
        sym_file = self.root / 'sym-history.json'
        sym_file.symlink_to(real_target)
        loaded, writable = u._load_quota_history_with_meta(sym_file)[:2]
        self.assertEqual(loaded, {})
        self.assertFalse(writable)
        self.assertFalse(u.save_quota_history(sym_file, {'claude:' + u.digest('x'): [dict(at=1000.0, s_rem=50.0)]}))
        self.assertEqual(real_target.read_text(), '{"sentinel":true}')

        # 2. Symlinked parent directory is rejected on both read & write
        real_dir = self.root / 'real-dir'
        real_dir.mkdir()
        sym_dir = self.root / 'sym-dir'
        sym_dir.symlink_to(real_dir)
        sym_dir_file = sym_dir / 'quota-history.json'
        loaded_dir, writable_dir = u._load_quota_history_with_meta(sym_dir_file)[:2]
        self.assertEqual(loaded_dir, {})
        self.assertFalse(writable_dir)
        self.assertFalse(u.save_quota_history(sym_dir_file, {'claude:' + u.digest('x'): [dict(at=1000.0, s_rem=50.0)]}))
        self.assertFalse((real_dir / 'quota-history.json').exists())

        # 3. Corrupt JSON recovers safely to empty history
        corrupt_file = self.root / 'corrupt-history.json'
        corrupt_file.write_text('{not valid json!!!')
        loaded_corrupt, writable_corrupt = u._load_quota_history_with_meta(corrupt_file)[:2]
        self.assertEqual(loaded_corrupt, {})
        self.assertTrue(writable_corrupt)

        # 4. Oversized file (> 2 MiB) recovers safely
        big_file = self.root / 'big-history.json'
        big_file.write_bytes(b' ' * (u.MAX_HISTORY_BYTES + 16))
        loaded_big, writable_big = u._load_quota_history_with_meta(big_file)[:2]
        self.assertEqual(loaded_big, {})
        self.assertTrue(writable_big)

        # 5. Non-hashed keys (emails/paths/tokens) are rejected on save/load
        priv_file = self.root / 'priv-history.json'
        good_key = 'codex:' + u.digest('fake-account-1')
        self.assertTrue(u.save_quota_history(priv_file, {
            'user@example.invalid': [dict(at=1000.0, s_rem=50.0)],
            'claude:/Users/alice': [dict(at=1000.0, s_rem=50.0)],
            good_key: [dict(at=1000.0, s_rem=75.0, s_res=19000.0)],
        }))
        raw_text = priv_file.read_text(encoding='utf-8')
        self.assertNotIn('@', raw_text)
        self.assertNotIn('/Users/', raw_text)
        self.assertIn(good_key, raw_text)

        # 6. End-to-end local() with AIUSAGEBOARD_HISTORY_FILE isolates from HOME & emits shortHistory/weekHistory
        isolated_hist = self.root / 'isolated' / 'quota-history.json'
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)
        claude_dir = self.root / '.claude'
        claude_dir.mkdir(exist_ok=True)
        (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-secret-token-xyz',
            expiresAt=future_ms,
            subscriptionType='pro',
            accountUuid='raw-uuid-secret-111',
            organizationUuid='raw-org-secret-222',
        ))))
        now_dt = dt.datetime.now(dt.timezone.utc)
        s_reset_iso = (now_dt + dt.timedelta(hours=3)).isoformat().replace('+00:00', 'Z')
        w_reset_iso = (now_dt + dt.timedelta(days=4)).isoformat().replace('+00:00', 'Z')
        oauth_resp = dict(
            five_hour=dict(utilization=25.0, resets_at=s_reset_iso),
            seven_day=dict(utilization=40.0, resets_at=w_reset_iso),
        )
        with patch.dict(os.environ, {'AIUSAGEBOARD_HISTORY_FILE': str(isolated_hist), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.state), \
                patch.object(u, 'fetch_teamai_usage', return_value=None), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=oauth_resp), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            summary = u.local(read_cli=True)

        self.assertTrue(isolated_hist.exists())
        self.assertFalse((self.root / 'Library/Application Support/AiUsageBoard/quota-history.json').exists())
        hist_text = isolated_hist.read_text(encoding='utf-8')
        for secret in ('sk-ant-secret', 'raw-uuid-secret', 'raw-org-secret', '@'):
            self.assertNotIn(secret, hist_text)
        self.assertEqual(len(summary['rows']), 1)
        row = summary['rows'][0]
        self.assertEqual(len(row.get('shortHistory', [])), 1)
        self.assertEqual(row['shortHistory'][0]['rem'], 75.0)
        self.assertEqual(len(row.get('weekHistory', [])), 1)
        self.assertEqual(row['weekHistory'][0]['rem'], 60.0)

    def test_quota_history_intermediate_symlink_override_lock_and_limits(self):
        import fcntl
        import stat

        # [M1] Intermediate symlink rejection for BOTH existing subdir and not-yet-created subdir
        real_mid = self.root / 'real-mid'
        (real_mid / 'sub').mkdir(parents=True)
        sym_mid = self.root / 'sym-mid'
        sym_mid.symlink_to(real_mid)

        existing_sub_hist = sym_mid / 'sub' / 'quota-history.json'
        new_sub_hist = sym_mid / 'sub' / 'newdir' / 'quota-history.json'
        sample_acct = {'claude:' + u.digest('mid-test'): [dict(at=1000.0, s_rem=50.0)]}

        for candidate in (existing_sub_hist, new_sub_hist):
            loaded, writable = u._load_quota_history_with_meta(candidate)[:2]
            self.assertEqual(loaded, {})
            self.assertFalse(writable)
            self.assertFalse(u.save_quota_history(candidate, sample_acct))
        self.assertFalse((real_mid / 'sub' / 'quota-history.json').exists())
        self.assertFalse((real_mid / 'sub' / 'newdir').exists())

        # [L1] AIUSAGEBOARD_HISTORY_FILE rejects relative paths and '..' segments without falling back to HOME
        default_home_hist = self.root / 'Library/Application Support/AiUsageBoard/quota-history.json'
        now_ts = 1_766_350_000.0
        for bad_env in ('relative/history.json', './history.json', str(self.root / 'a' / '..' / 'b.json')):
            with patch.dict(os.environ, {'AIUSAGEBOARD_HISTORY_FILE': bad_env}), \
                    patch.object(u, 'HOME', self.root):
                self.assertIsNone(u.history_file_path())
                row = dict(at=now_ts, service='Claude', short=dict(left=80.0, reset=now_ts + 10_000.0))
                u.update_quota_history([row], [], {0: 'claude:' + u.digest('rel-test')}, codex_base=1, now_ts=now_ts)
                self.assertNotIn('shortHistory', row)
        self.assertFalse(default_home_hist.exists())
        self.assertIsNone(u.history_file_path('relative.json'))
        self.assertIsNone(u.history_file_path(str(self.root / '..' / 'escape.json')))

        # [L2] Sibling lock file symlink rejected & held flock safely skips without raising
        lock_dir = self.root / 'lock-test'
        lock_dir.mkdir()
        locked_hist = lock_dir / 'quota-history.json'
        lock_file = lock_dir / '.quota-history.lock'
        sentinel = self.root / 'lock-sentinel.txt'
        sentinel.write_text('untouched')
        lock_file.symlink_to(sentinel)

        row_sym_lock = dict(at=now_ts, service='Claude', short=dict(left=70.0, reset=now_ts + 10_000.0))
        u.update_quota_history(
            [row_sym_lock], [], {0: 'claude:' + u.digest('lock-sym')},
            codex_base=1, now_ts=now_ts, history_file=locked_hist,
        )
        self.assertFalse(locked_hist.exists())
        self.assertEqual(sentinel.read_text(), 'untouched')
        lock_file.unlink()

        # Held flock causes safe skip without exception; after release, normal write succeeds with 0o600 lock
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(u, '_file_lock', wraps=u._file_lock):
                with u._file_lock(locked_hist, timeout=0.05) as acquired:
                    self.assertFalse(acquired)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

        row_ok_lock = dict(at=now_ts, service='Claude', short=dict(left=70.0, reset=now_ts + 10_000.0))
        u.update_quota_history(
            [row_ok_lock], [], {0: 'claude:' + u.digest('lock-ok')},
            codex_base=1, now_ts=now_ts, history_file=locked_hist,
        )
        self.assertTrue(locked_hist.exists())
        self.assertEqual(stat.S_IMODE(lock_file.stat().st_mode), 0o600)

        # OSError raised inside `with _file_lock(...)` propagates as original OSError (not RuntimeError)
        # and cleanly releases the flock so another descriptor can immediately re-acquire it.
        with self.assertRaisesRegex(OSError, 'body-io-error'):
            with u._file_lock(locked_hist, timeout=0.5) as acquired:
                self.assertTrue(acquired)
                raise OSError('body-io-error')
        probe_fd = os.open(lock_file, os.O_RDWR)
        try:
            fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(probe_fd, fcntl.LOCK_UN)
        finally:
            os.close(probe_fd)

        # [L3] Recency-based 100-account cap & graceful size trimming under MAX_HISTORY_BYTES
        recency_file = self.root / 'recency-history.json'
        many_accounts = {}
        for idx in range(110):
            k = f'claude:acct_{idx:03d}'
            many_accounts[k] = [dict(at=1_766_000_000.0 + idx * 10.0, s_rem=50.0)]
        self.assertTrue(u.save_quota_history(recency_file, many_accounts))
        loaded_rec, _ = u._load_quota_history_with_meta(recency_file)[:2]
        self.assertEqual(len(loaded_rec), u.HISTORY_MAX_ACCOUNTS)
        # Most recent 100 accounts (010..109) kept; oldest 10 (000..009) evicted
        self.assertIn('claude:acct_109', loaded_rec)
        self.assertIn('claude:acct_010', loaded_rec)
        self.assertNotIn('claude:acct_000', loaded_rec)
        self.assertNotIn('claude:acct_009', loaded_rec)

        # Gradual trimming when serialized payload exceeds MAX_HISTORY_BYTES
        trim_file = self.root / 'trim-history.json'
        big_accts = {
            f'claude:trim_{i:02d}': [
                dict(at=1_766_000_000.0 + j * 60.0, s_rem=80.0, s_res=1_766_100_000.0, w_rem=60.0, w_res=1_766_500_000.0)
                for j in range(40)
            ]
            for i in range(10)
        }
        with patch.object(u, 'MAX_HISTORY_BYTES', 4096):
            self.assertTrue(u.save_quota_history(trim_file, big_accts))
            self.assertLessEqual(trim_file.stat().st_size, 4096)
            trimmed_doc = json.loads(trim_file.read_text(encoding='utf-8'))
            self.assertTrue(trimmed_doc['accounts'])
            # Newest point of kept accounts is preserved
            for pts in trimmed_doc['accounts'].values():
                self.assertEqual(pts[-1]['at'], 1_766_000_000.0 + 39 * 60.0)

        # [L4] Row with older measuredAt excludes future history points from shortHistory
        l4_file = self.root / 'l4-history.json'
        l4_key = 'claude:' + u.digest('l4-acct')
        res_ts = now_ts + 10_000.0
        u.save_quota_history(l4_file, {
            l4_key: [
                dict(at=now_ts - 1200.0, s_rem=80.0, s_res=res_ts),
                dict(at=now_ts - 600.0, s_rem=70.0, s_res=res_ts),
                dict(at=now_ts, s_rem=55.0, s_res=res_ts),
            ]
        })
        older_row = dict(at=now_ts - 600.0, service='Claude', short=dict(left=70.0, reset=res_ts))
        u.update_quota_history(
            [older_row], [], {0: l4_key}, codex_base=1, now_ts=now_ts, history_file=l4_file,
        )
        self.assertTrue(all(pt['at'] <= now_ts - 600.0 for pt in older_row['shortHistory']))
        self.assertEqual(older_row['shortHistory'][-1], dict(at=now_ts - 600.0, rem=70.0))

    def test_device_salt_creation_race_security_and_offline_resistance(self):
        import stat
        import threading

        # 1. Default salt path under STATE creates 0o700 dir and 0o600 64-hex (32-byte) file
        default_state = self.root / 'UsageBoard'
        with patch.object(u, 'STATE', default_state), patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': ''}):
            resolved = u.salt_file_path()
            self.assertEqual(resolved, default_state / 'hash-salt')
            salt1, persistent1 = u.load_or_create_salt()
            self.assertTrue(persistent1)
            self.assertEqual(len(salt1), 32)
            self.assertTrue(resolved.exists())
            self.assertEqual(stat.S_IMODE(default_state.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(resolved.stat().st_mode), 0o600)
            raw_hex = resolved.read_text(encoding='ascii')
            self.assertRegex(raw_hex, r'^[0-9a-f]{64}$')
            self.assertEqual(bytes.fromhex(raw_hex), salt1)
            # Re-reading returns exact same salt
            salt1_again, persistent1_again = u.load_or_create_salt()
            self.assertTrue(persistent1_again)
            self.assertEqual(salt1_again, salt1)

        # 2. Verify temp file O_CREAT|O_EXCL|O_NOFOLLOW|O_WRONLY (0o600) + fsync + os.link atomic publish & cleanup
        open_calls = []
        link_calls = []
        real_open = os.open
        real_link = os.link

        def spy_open(path, flags, *args, **kwargs):
            open_calls.append((Path(path), flags, args))
            return real_open(path, flags, *args, **kwargs)

        def spy_link(src, dst):
            link_calls.append((Path(src), Path(dst)))
            return real_link(src, dst)

        excl_salt_path = self.root / 'excl-dir' / 'hash-salt'
        with patch.object(u.os, 'open', side_effect=spy_open), \
                patch.object(u.os, 'link', side_effect=spy_link):
            salt_excl, pers_excl = u.load_or_create_salt(salt_file=excl_salt_path)
        self.assertTrue(pers_excl)
        self.assertEqual(len(salt_excl), 32)
        expected_flags = os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | os.O_WRONLY
        self.assertTrue(any(
            p.parent == excl_salt_path.parent and p != excl_salt_path and (fl & expected_flags) == expected_flags
            for p, fl, _ in open_calls
        ))
        self.assertEqual(len(link_calls), 1)
        self.assertEqual(link_calls[0][1], excl_salt_path)
        self.assertEqual([p.name for p in excl_salt_path.parent.iterdir()], ['hash-salt'])

        # Multi-threaded concurrent creation race: all threads get identical 32-byte salt and no temp files remain
        race_path = self.root / 'race-dir' / 'hash-salt'
        barrier = threading.Barrier(8)
        results = []
        lock = threading.Lock()

        def worker():
            barrier.wait()
            res = u.load_or_create_salt(salt_file=race_path)
            with lock:
                results.append(res)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 8)
        self.assertTrue(all(p for _, p in results))
        self.assertEqual(len({s for s, _ in results}), 1)
        self.assertEqual(stat.S_IMODE(race_path.stat().st_mode), 0o600)
        self.assertEqual([p.name for p in race_path.parent.iterdir()], ['hash-salt'])

        # Simulated os.link FileExistsError race: concurrent creator publishes salt just before os.link,
        # loser immediately reads complete winner salt and cleans up its temp file.
        winner_salt = os.urandom(32)
        race_sim_path = self.root / 'race-sim' / 'hash-salt'
        race_sim_path.parent.mkdir(mode=0o700)

        def racing_link(src, dst):
            fd = os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, winner_salt.hex().encode('ascii'))
            finally:
                os.close(fd)
            return real_link(src, dst)  # raises FileExistsError

        with patch.object(u.os, 'link', side_effect=racing_link):
            got_salt, got_pers = u.load_or_create_salt(salt_file=race_sim_path)
        self.assertTrue(got_pers)
        self.assertEqual(got_salt, winner_salt)
        self.assertEqual([p.name for p in race_sim_path.parent.iterdir()], ['hash-salt'])

        # Failure during os.write leaves neither temp file nor 0-byte salt file at target path
        fail_salt_path = self.root / 'fail-write-dir' / 'hash-salt'
        with patch.object(u.os, 'write', side_effect=OSError('disk full')):
            ephem_fail, pers_fail = u.load_or_create_salt(salt_file=fail_salt_path)
        self.assertFalse(pers_fail)
        self.assertEqual(len(ephem_fail), 32)
        self.assertFalse(fail_salt_path.exists())
        self.assertEqual(list(fail_salt_path.parent.iterdir()), [])

        # 3. Relative paths and '..' segments blocked without falling back to default STATE salt
        untouched_state = self.root / 'untouched-state'
        for bad_path in ('relative/salt', './hash-salt', str(self.root / 'a' / '..' / 'salt')):
            with patch.object(u, 'STATE', untouched_state), \
                    patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': bad_path}):
                self.assertIsNone(u.salt_file_path())
                ephem, pers = u.load_or_create_salt()
                self.assertFalse(pers)
                self.assertEqual(len(ephem), 32)
            self.assertIsNone(u.salt_file_path(bad_path))
        self.assertFalse((untouched_state / 'hash-salt').exists())

        # 4. Symlink salt file, symlink ancestor, corrupt salt rejected; own valid loose salt auto-repaired to 0o600
        sentinel = self.root / 'salt-sentinel.txt'
        sentinel.write_text('a' * 64)
        sentinel.chmod(0o644)
        sym_salt = self.root / 'sym-hash-salt'
        sym_salt.symlink_to(sentinel)
        _, pers_sym, status_sym = u.resolve_salt(salt_file=sym_salt)
        self.assertFalse(pers_sym)
        self.assertEqual(status_sym, 'symlink')
        self.assertEqual(sentinel.read_text(), 'a' * 64)
        self.assertEqual(stat.S_IMODE(sentinel.stat().st_mode), 0o644)

        real_dir = self.root / 'real-salt-dir'
        real_dir.mkdir(mode=0o700)
        sym_dir = self.root / 'sym-salt-dir'
        sym_dir.symlink_to(real_dir)
        _, pers_sym_dir, status_sym_dir = u.resolve_salt(salt_file=sym_dir / 'sub' / 'hash-salt')
        self.assertFalse(pers_sym_dir)
        self.assertEqual(status_sym_dir, 'symlink')
        self.assertFalse((real_dir / 'sub').exists())

        loose_salt = self.root / 'loose-salt'
        loose_salt.write_text('b' * 64)
        loose_salt.chmod(0o644)
        repaired_bytes, pers_loose, status_loose = u.resolve_salt(salt_file=loose_salt)
        self.assertTrue(pers_loose)
        self.assertEqual(status_loose, 'permissions_repaired')
        self.assertEqual(repaired_bytes, bytes.fromhex('b' * 64))
        self.assertEqual(stat.S_IMODE(loose_salt.stat().st_mode), 0o600)

        corrupt_salt = self.root / 'corrupt-salt'
        corrupt_salt.write_text('not-hex-salt')
        corrupt_salt.chmod(0o644)
        _, pers_corrupt, status_corrupt = u.resolve_salt(salt_file=corrupt_salt)
        self.assertFalse(pers_corrupt)
        self.assertEqual(status_corrupt, 'corrupt')
        self.assertEqual(stat.S_IMODE(corrupt_salt.stat().st_mode), 0o644)

        # 5. Ephemeral fallback when salt cannot be created/read: local() succeeds without polluting disk
        ro_state = self.root / 'ro-state'
        ro_state.mkdir(mode=0o700)
        existing_display = {'claude:' + u.legacy_digest('ro-au:ro-ou'): dict(code='R1A2B3', generation='9' * 32)}
        u.atomic(ro_state / 'display-codes.json', existing_display)
        ro_hist = self.root / 'ro-hist' / 'quota-history.json'
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)
        claude_dir = self.root / '.claude'
        claude_dir.mkdir(exist_ok=True)
        (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-ro-token',
            expiresAt=future_ms,
            accountUuid='ro-au',
            organizationUuid='ro-ou',
        ))))
        oauth_resp = dict(five_hour=dict(utilization=30.0, resets_at='2026-12-22T08:00:00Z'))
        # Block salt via symlinked salt file so persistent=False
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', ro_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(sym_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=None), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=oauth_resp), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            summary = u.local(read_cli=True, history_file=ro_hist)
        self.assertEqual(len(summary['rows']), 1)
        self.assertEqual(summary['rows'][0]['code'], 'R1A2B3')
        self.assertEqual(summary['rows'][0]['generation'], '9' * 32)
        self.assertEqual(json.loads((ro_state / 'display-codes.json').read_text()), existing_display)
        self.assertFalse((ro_state / 'claude-slots.json').exists())
        self.assertFalse(ro_hist.exists())

        # 6. Different device salts -> different HMAC digests, neither equals unsalted SHA-256 (offline email guess resistant)
        salt_a, _ = u.load_or_create_salt(salt_file=self.root / 'dev-a' / 'hash-salt')
        salt_b, _ = u.load_or_create_salt(salt_file=self.root / 'dev-b' / 'hash-salt')
        self.assertNotEqual(salt_a, salt_b)
        email_key = 'gemini-account:alice@example.invalid'
        hmac_a = u.digest(email_key, salt=salt_a)
        hmac_b = u.digest(email_key, salt=salt_b)
        unsalted = u.legacy_digest(email_key)
        self.assertRegex(hmac_a, r'^[0-9a-f]{64}$')
        self.assertNotEqual(hmac_a, hmac_b)
        self.assertNotEqual(hmac_a, unsalted)
        self.assertNotEqual(hmac_b, unsalted)

    def test_hmac_teamai_and_standalone_dedup_consistency(self):
        payload = self._make_teamai_payload(2, include_gemini=True)
        dup_au, dup_ou = payload['providers']['claude']['accounts'][0]['id'].split(':', 1)
        future_ms = int((dt.datetime.now().timestamp() + 3600) * 1000)

        claude_dir = self.root / '.claude'
        claude_dir.mkdir(exist_ok=True)
        extra_dir = self.root / 'claude-extra-hmac'
        extra_dir.mkdir()
        (extra_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-hmac-unique',
            expiresAt=future_ms,
            subscriptionType='pro',
            accountUuid='unique-hmac-au',
            organizationUuid='unique-hmac-ou',
        ))))
        gem_dir = self.root / '.gemini'
        gem_dir.mkdir(exist_ok=True)
        (gem_dir / 'oauth_creds.json').write_text(json.dumps(dict(
            access_token='ya29.hmac-gem-tok',
            expiry_date=future_ms,
        )))
        (gem_dir / 'google_accounts.json').write_text(json.dumps(dict(active='gem-user@example.invalid')))

        oauth_resp = dict(five_hour=dict(utilization=15.0, resets_at='2026-12-22T09:00:00Z'))
        stored_keys_by_device = []
        for dev in ('device-1', 'device-2'):
            dev_state = self.root / dev / 'state'
            dev_salt = self.root / dev / 'hash-salt'
            dev_hist = self.root / dev / 'quota-history.json'
            (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
                accessToken='sk-ant-hmac-dup',
                expiresAt=future_ms,
                accountUuid=dup_au,
                organizationUuid=dup_ou,
            ))))
            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(extra_dir), 'AIUSAGEBOARD_SALT_FILE': str(dev_salt)}), \
                    patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', dev_state), \
                    patch.object(u, 'fetch_teamai_usage', return_value=payload), \
                    patch.object(u, 'fetch_claude_oauth_usage', return_value=oauth_resp) as fetch_c, \
                    patch.object(u, 'fetch_gemini_oauth_quota') as fetch_g, \
                    patch.object(u, 'current_codex', return_value=None):
                summary = u.local(read_cli=True, history_file=dev_hist)
                fetch_c.assert_called_once_with('sk-ant-hmac-unique')
                fetch_g.assert_not_called()
            self.assertNotIn('_hash', json.dumps(summary))
            self.assertNotIn('_legacy_hash', json.dumps(summary))
            claude_rows = [r for r in summary['rows'] if r['service'] == 'Claude']
            gemini_rows = [r for r in summary['rows'] if r['service'] == 'Gemini']
            self.assertEqual(len(claude_rows), 3)
            self.assertEqual(len(gemini_rows), 1)
            reg = json.loads((dev_state / 'display-codes.json').read_text())
            claude_keys = {k for k in reg if k.startswith('claude:')}
            self.assertNotIn('claude:' + u.legacy_digest(f'{dup_au}:{dup_ou}'), claude_keys)
            self.assertNotIn('claude:' + u.legacy_digest('unique-hmac-au:unique-hmac-ou'), claude_keys)
            stored_keys_by_device.append(claude_keys)

        # Distinct devices produce completely disjoint HMAC keys for the exact same accounts
        self.assertTrue(stored_keys_by_device[0].isdisjoint(stored_keys_by_device[1]))

    def test_lossless_legacy_sha256_to_hmac_migration(self):
        import stat

        mig_state = self.root / 'mig-state'
        mig_state.mkdir(mode=0o700)
        mig_salt = mig_state / 'hash-salt'
        mig_hist = self.root / 'mig-AiUsageBoard' / 'quota-history.json'

        now_dt = dt.datetime.now(dt.timezone.utc)
        now_ts = now_dt.timestamp()
        s_res_dt = now_dt + dt.timedelta(hours=3)
        w_res_dt = now_dt + dt.timedelta(days=4)
        s_res = s_res_dt.timestamp()
        w_res = w_res_dt.timestamp()
        s_res_iso = s_res_dt.isoformat().replace('+00:00', 'Z')
        w_res_iso = w_res_dt.isoformat().replace('+00:00', 'Z')

        # Legacy unsalted SHA-256 hashes (v1.2.0~v1.3.0 format)
        c1_raw = 'acct-c1:org-c1'
        c_unobs_raw = 'acct-unobs:org-unobs'
        c2_raw = 'acct-c2:org-c2'
        g1_email = 'gemini-owner@example.invalid'
        g1_raw = 'gemini-account:' + g1_email
        g_unobs_raw = 'gemini-account:other-gem@example.invalid'
        x1_raw = 'codex-acct-1'
        x_unobs_raw = 'codex-acct-unobs'

        leg_c1 = u.legacy_digest(c1_raw)
        leg_c_unobs = u.legacy_digest(c_unobs_raw)
        leg_c2 = u.legacy_digest(c2_raw)
        leg_g1 = u.legacy_digest(g1_raw)
        leg_g_unobs = u.legacy_digest(g_unobs_raw)
        leg_x1 = u.legacy_digest(x1_raw)
        leg_x_unobs = u.legacy_digest(x_unobs_raw)

        # Pre-populate v1.3.0 slots, display-codes, Menu/names.json (aliases), and quota-history.json
        u.atomic(mig_state / 'claude-slots.json', {leg_c1: 0, leg_c_unobs: 1, leg_c2: 2})
        u.atomic(mig_state / 'gemini-slots.json', {leg_g1: 0, leg_g_unobs: 1})
        u.atomic(mig_state / 'codex-slots.json', {leg_x1: 0, leg_x_unobs: 1})
        u.atomic(mig_state / 'display-codes.json', {
            'claude:' + leg_c1: dict(code='C1A2B3', generation='11' * 16),
            'claude:' + leg_c_unobs: dict(code='C9Z8Y7', generation='22' * 16),
            'claude:' + leg_c2: dict(code='C2D3E4', generation='33' * 16),
            'gemini:' + leg_g1: dict(code='G1H2J3', generation='44' * 16),
            'gemini:' + leg_g_unobs: dict(code='G9K8L7', generation='55' * 16),
            'codex:' + leg_x1: dict(code='X1M2N3', generation='66' * 16),
            'codex:' + leg_x_unobs: dict(code='X9P8Q7', generation='77' * 16),
        })
        u.atomic(mig_state / 'Menu/names.json', dict(
            version=3,
            labels=[''] * 6,
            bindings=[''] * 6,
            custom={'11' * 16: '메인클로드', '44' * 16: '보조제미니', '66' * 16: '내코덱스'},
        ))
        u.save_quota_history(mig_hist, {
            'claude:' + leg_c1: [
                dict(at=now_ts - 1800, s_rem=90.0, s_res=s_res, w_rem=85.0, w_res=w_res),
                dict(at=now_ts - 900, s_rem=82.0, s_res=s_res, w_rem=82.0, w_res=w_res),
            ],
            'claude:' + leg_c_unobs: [
                dict(at=now_ts - 1200, s_rem=70.0, s_res=s_res, w_rem=70.0, w_res=w_res),
            ],
            'gemini:' + leg_g1: [
                dict(at=now_ts - 1500, s_rem=88.0, s_res=s_res, w_rem=92.0, w_res=w_res),
            ],
            'codex:' + leg_x1: [
                dict(at=now_ts - 1000, s_rem=75.0, s_res=s_res, w_rem=80.0, w_res=w_res),
            ],
        })

        # Set up observed accounts: TeamAI Claude (c1, c2), standalone Gemini email (g1), Codex CLI (x1)
        future_ms = int((now_ts + 3600) * 1000)
        gem_dir = self.root / '.gemini'
        gem_dir.mkdir(exist_ok=True)
        (gem_dir / 'oauth_creds.json').write_text(json.dumps(dict(
            access_token='ya29.mig-gem-token',
            expiry_date=future_ms,
        )))
        (gem_dir / 'google_accounts.json').write_text(json.dumps(dict(active=g1_email)))

        team_payload = dict(providers=dict(claude=dict(accounts=[
            dict(id=c2_raw, enabled=True, measuredAt=now_dt.isoformat().replace('+00:00', 'Z'),
                 plan='default_claude_max_5x',
                 windows={'5h': dict(usage=0.40, resetsAt=s_res_iso), '7d': dict(usage=0.30, resetsAt=w_res_iso)}),
            dict(id=c1_raw, enabled=True, measuredAt=now_dt.isoformat().replace('+00:00', 'Z'),
                 plan='default_claude_max_20x',
                 windows={'5h': dict(usage=0.25, resetsAt=s_res_iso), '7d': dict(usage=0.20, resetsAt=w_res_iso)}),
        ])))
        gem_quota_resp = dict(
            payload=dict(groups=[dict(displayName='Gemini Models', buckets=[
                dict(bucketId='g-5h', window='5h', remainingFraction=0.72, resetTime=s_res_iso),
                dict(bucketId='g-7d', window='weekly', remainingFraction=0.80, resetTime=w_res_iso),
            ])]),
            project_hash=None,
            legacy_project_hash=None,
            plan_fields=dict(geminiPlan='AI Pro'),
        )

        def make_codex_cli():
            return u.cli_quota(dict(accountId=x1_raw, rateLimits=dict(
                limitId='codex', planType='pro',
                primary=dict(windowDurationMins=300, usedPercent=35, resetsAt=int(s_res)),
                secondary=dict(windowDurationMins=10080, usedPercent=25, resetsAt=int(w_res)),
            )), now_ts)

        def run_migration(payload_override=None):
            with patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': '', 'CLAUDE_CONFIG_DIR': ''}), \
                    patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', mig_state), \
                    patch.object(u, 'fetch_teamai_usage', return_value=team_payload if payload_override is None else payload_override), \
                    patch.object(u, 'current_claude_accounts', return_value=[]), \
                    patch.object(u, 'fetch_gemini_oauth_quota', return_value=gem_quota_resp), \
                    patch.object(u, 'current_codex', side_effect=make_codex_cli):
                return u.local(read_cli=True, history_file=mig_hist)

        # First run after upgrade: migrates observed accounts cleanly without false salt-loss alert
        summary1 = run_migration()
        self.assertTrue(mig_salt.exists())
        self.assertEqual(stat.S_IMODE(mig_salt.stat().st_mode), 0o600)
        self.assertNotIn('saltNotice', summary1)
        salt_bytes, pers = u.load_or_create_salt(salt_file=mig_salt)
        self.assertTrue(pers)

        hmac_c1 = u.digest(c1_raw, salt=salt_bytes)
        hmac_c2 = u.digest(c2_raw, salt=salt_bytes)
        hmac_c_unobs = u.digest(c_unobs_raw, salt=salt_bytes)
        hmac_g1 = u.digest(g1_raw, salt=salt_bytes)
        hmac_x1 = u.digest(x1_raw, salt=salt_bytes)

        # Output preserves exact ordering (c1 slot 0 before c2 slot 2), display codes, generations (aliases!), and history
        claude_rows = [r for r in summary1['rows'] if r['service'] == 'Claude']
        gemini_rows = [r for r in summary1['rows'] if r['service'] == 'Gemini']
        codex_rows = summary1['codex']
        self.assertEqual([r['code'] for r in claude_rows], ['C1A2B3', 'C2D3E4'])
        self.assertEqual([r['generation'] for r in claude_rows], ['11' * 16, '33' * 16])
        self.assertEqual(len(claude_rows[0]['shortHistory']), 3)
        self.assertEqual([pt['rem'] for pt in claude_rows[0]['shortHistory']], [90.0, 82.0, 75.0])
        self.assertEqual(gemini_rows[0]['code'], 'G1H2J3')
        self.assertEqual(gemini_rows[0]['generation'], '44' * 16)
        self.assertEqual([pt['rem'] for pt in gemini_rows[0]['shortHistory']], [88.0, 72.0])
        self.assertEqual(codex_rows[0]['slot'], 0)
        self.assertEqual(codex_rows[0]['code'], 'X1M2N3')
        self.assertEqual(codex_rows[0]['generation'], '66' * 16)
        self.assertEqual([pt['rem'] for pt in codex_rows[0]['shortHistory']], [75.0, 65.0])

        # Verify on-disk files: 0o600 perms, legacy observed keys removed, unobserved legacy keys preserved
        for fname in ('claude-slots.json', 'gemini-slots.json', 'codex-slots.json', 'display-codes.json'):
            fpath = mig_state / fname
            self.assertEqual(stat.S_IMODE(fpath.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(mig_hist.stat().st_mode), 0o600)

        c_slots = json.loads((mig_state / 'claude-slots.json').read_text())
        self.assertEqual(c_slots, {hmac_c1: 0, leg_c_unobs: 1, hmac_c2: 2})
        g_slots = json.loads((mig_state / 'gemini-slots.json').read_text())
        self.assertEqual(g_slots, {hmac_g1: 0, leg_g_unobs: 1})
        x_slots = json.loads((mig_state / 'codex-slots.json').read_text())
        self.assertEqual(x_slots, {hmac_x1: 0, leg_x_unobs: 1})

        reg = json.loads((mig_state / 'display-codes.json').read_text())
        self.assertNotIn('claude:' + leg_c1, reg)
        self.assertNotIn('claude:' + leg_c2, reg)
        self.assertNotIn('gemini:' + leg_g1, reg)
        self.assertNotIn('codex:' + leg_x1, reg)
        self.assertEqual(reg['claude:' + hmac_c1], dict(code='C1A2B3', generation='11' * 16, saltVersion=1))
        self.assertEqual(reg['claude:' + hmac_c2], dict(code='C2D3E4', generation='33' * 16, saltVersion=1))
        self.assertEqual(reg['gemini:' + hmac_g1], dict(code='G1H2J3', generation='44' * 16, saltVersion=1))
        self.assertEqual(reg['codex:' + hmac_x1], dict(code='X1M2N3', generation='66' * 16, saltVersion=1))
        # Unobserved legacy entries remain untouched (no premature saltVersion marker)
        self.assertEqual(reg['claude:' + leg_c_unobs], dict(code='C9Z8Y7', generation='22' * 16))
        self.assertEqual(reg['gemini:' + leg_g_unobs], dict(code='G9K8L7', generation='55' * 16))
        self.assertEqual(reg['codex:' + leg_x_unobs], dict(code='X9P8Q7', generation='77' * 16))
        self.assertEqual(json.loads(mig_hist.read_text()).get('saltVersion'), 1)

        hist_after, _ = u._load_quota_history_with_meta(mig_hist)[:2]
        self.assertNotIn('claude:' + leg_c1, hist_after)
        self.assertNotIn('gemini:' + leg_g1, hist_after)
        self.assertNotIn('codex:' + leg_x1, hist_after)
        self.assertIn('claude:' + hmac_c1, hist_after)
        self.assertIn('gemini:' + hmac_g1, hist_after)
        self.assertIn('codex:' + hmac_x1, hist_after)
        self.assertIn('claude:' + leg_c_unobs, hist_after)
        # No raw email or internal hash fields leaked anywhere
        for blob in (json.dumps(summary1), mig_hist.read_text(), (mig_state / 'display-codes.json').read_text()):
            self.assertNotIn(g1_email, blob)
            self.assertNotIn('_legacy_hash', blob)

        # Second run: idempotent
        summary2 = run_migration()
        self.assertEqual([r['code'] for r in summary2['rows'] if r['service'] == 'Claude'], ['C1A2B3', 'C2D3E4'])
        self.assertEqual(len([r for r in summary2['rows'] if r['service'] == 'Claude'][0]['shortHistory']), 3)

        # Third run: previously unobserved account appears -> migrates seamlessly keeping slot 1, code, generation, history
        payload_with_unobs = dict(providers=dict(claude=dict(accounts=[
            dict(id=c_unobs_raw, enabled=True, measuredAt=now_dt.isoformat().replace('+00:00', 'Z'),
                 windows={'5h': dict(usage=0.35, resetsAt=s_res_iso), '7d': dict(usage=0.35, resetsAt=w_res_iso)}),
            dict(id=c1_raw, enabled=True, measuredAt=now_dt.isoformat().replace('+00:00', 'Z'),
                 windows={'5h': dict(usage=0.25, resetsAt=s_res_iso), '7d': dict(usage=0.20, resetsAt=w_res_iso)}),
        ])))
        summary3 = run_migration(payload_override=payload_with_unobs)
        c_rows3 = [r for r in summary3['rows'] if r['service'] == 'Claude']
        self.assertEqual([r['code'] for r in c_rows3], ['C1A2B3', 'C9Z8Y7'])
        self.assertEqual([r['generation'] for r in c_rows3], ['11' * 16, '22' * 16])
        self.assertEqual([pt['rem'] for pt in c_rows3[1]['shortHistory']], [70.0, 65.0])
        c_slots3 = json.loads((mig_state / 'claude-slots.json').read_text())
        self.assertEqual(c_slots3, {hmac_c1: 0, hmac_c_unobs: 1, hmac_c2: 2})
        reg3 = json.loads((mig_state / 'display-codes.json').read_text())
        self.assertNotIn('claude:' + leg_c_unobs, reg3)
        self.assertEqual(reg3['claude:' + hmac_c_unobs], dict(code='C9Z8Y7', generation='22' * 16, saltVersion=1))
        hist3, _ = u._load_quota_history_with_meta(mig_hist)[:2]
        self.assertNotIn('claude:' + leg_c_unobs, hist3)
        self.assertIn('claude:' + hmac_c_unobs, hist3)

        # Deleting hash-salt AFTER v1.3.1 HMAC migration is a real salt loss and MUST emit recreated
        mig_salt.unlink()
        summary_after_loss = run_migration(payload_override=payload_with_unobs)
        self.assertEqual(summary_after_loss.get('saltNotice'), dict(code='recreated', persistent=True))

        # Edge case: BOTH legacy and new HMAC keys already present -> preserves new value, removes legacy, compacts slots, deduplicates timestamps
        both_dir = self.root / 'both-exist'
        both_dir.mkdir(mode=0o700)
        both_slots = both_dir / 'claude-slots.json'
        u.atomic(both_slots, {leg_c1: 0, leg_c_unobs: 1, hmac_c1: 2})
        ordered = u.service_slots([dict(_hash=hmac_c1, _legacy_hash=leg_c1)], both_slots)
        self.assertEqual(len(ordered), 1)
        compacted = json.loads(both_slots.read_text())
        self.assertNotIn(leg_c1, compacted)
        self.assertEqual(sorted(compacted.values()), [0, 1])
        self.assertEqual(compacted, {leg_c_unobs: 0, hmac_c1: 1})

        both_reg = both_dir / 'display-codes.json'
        u.atomic(both_reg, {
            'claude:' + leg_c1: dict(code='OLD123', generation='aa' * 16),
            'claude:' + hmac_c1: dict(code='NEW456', generation='bb' * 16),
        })
        b_rows = [{}]
        u.bind_rows(b_rows, [], {0: 'claude:' + hmac_c1}, both_reg,
                    legacy_map={'claude:' + hmac_c1: 'claude:' + leg_c1})
        self.assertEqual(b_rows[0], dict(code='NEW456', generation='bb' * 16))
        reg_merged = json.loads(both_reg.read_text())
        self.assertEqual(reg_merged, {'claude:' + hmac_c1: dict(code='NEW456', generation='bb' * 16, saltVersion=1)})

        both_hist = both_dir / 'quota-history.json'
        u.save_quota_history(both_hist, {
            'claude:' + leg_c1: [
                dict(at=now_ts - 2000, s_rem=95.0, s_res=s_res),
                dict(at=now_ts - 1000, s_rem=81.0, s_res=s_res),  # collides with existing
            ],
            'claude:' + hmac_c1: [
                dict(at=now_ts - 1000, s_rem=80.0, s_res=s_res),  # existing preferred
                dict(at=now_ts - 500, s_rem=70.0, s_res=s_res),
            ],
        })
        h_row = dict(at=now_ts, service='Claude', short=dict(left=60.0, reset=s_res))
        u.update_quota_history(
            [h_row], [], {0: 'claude:' + hmac_c1}, codex_base=1, now_ts=now_ts,
            history_file=both_hist, legacy_map={'claude:' + hmac_c1: 'claude:' + leg_c1},
        )
        self.assertEqual([pt['rem'] for pt in h_row['shortHistory']], [95.0, 80.0, 70.0, 60.0])
        merged_hist, _ = u._load_quota_history_with_meta(both_hist)[:2]
        self.assertNotIn('claude:' + leg_c1, merged_hist)
        self.assertEqual(len(merged_hist['claude:' + hmac_c1]), 4)

        # Symlinked slots / display-codes files are never overwritten
        sym_target = self.root / 'protected-target.json'
        sym_target.write_text('{"sentinel":1}')
        sym_slots = both_dir / 'sym-slots.json'
        sym_slots.symlink_to(sym_target)
        u.service_slots([dict(_hash=hmac_c1, _legacy_hash=leg_c1)], sym_slots)
        self.assertEqual(sym_target.read_text(), '{"sentinel":1}')
        sym_reg = both_dir / 'sym-display.json'
        sym_reg.symlink_to(sym_target)
        with self.assertRaises(OSError):
            u.bind_rows([{}], [], {0: 'claude:' + hmac_c1}, sym_reg)
        self.assertEqual(sym_target.read_text(), '{"sentinel":1}')

    def test_slots_atomic_failure_no_mutation_or_slot_leak(self):
        # 1. service_slots() must not leak temporary '_slot' key on atomic() OSError
        s_path = self.root / 'fail-slots' / 'claude-slots.json'
        s_rows = [
            dict(_hash=u.digest('svc-a'), _legacy_hash=u.legacy_digest('svc-a'), service='Claude'),
            dict(_hash=u.digest('svc-b'), _legacy_hash=u.legacy_digest('svc-b'), service='Claude'),
        ]
        with patch.object(u, 'atomic', side_effect=OSError('write failed')):
            with self.assertRaises(OSError):
                u.service_slots(s_rows, s_path)
        for row in s_rows:
            self.assertNotIn('_slot', row)
            self.assertIn('_hash', row)
            self.assertIn('_legacy_hash', row)

        # 2. codex_slots() must not pop hashes or pollute bindings/legacy_bindings when atomic() raises OSError
        c_path = self.root / 'fail-slots' / 'codex-slots.json'
        c_rows = [
            dict(_hash=u.digest('cx-a'), _legacy_hash=u.legacy_digest('cx-a'), at=1000.0),
            dict(_hash=u.digest('cx-b'), _legacy_hash=u.legacy_digest('cx-b'), at=1001.0),
        ]
        bindings = {0: 'claude:existing'}
        legacy_bindings = {'claude:existing': 'claude:old'}
        with patch.object(u, 'atomic', side_effect=OSError('write failed')):
            with self.assertRaises(OSError):
                u.codex_slots(c_rows, c_path, bindings=bindings, base=1, legacy_bindings=legacy_bindings)
        self.assertEqual(bindings, {0: 'claude:existing'})
        self.assertEqual(legacy_bindings, {'claude:existing': 'claude:old'})
        for row in c_rows:
            self.assertNotIn('slot', row)
            self.assertIn('_hash', row)
            self.assertIn('_legacy_hash', row)

    def test_salt_recovery_fresh_recreated_permission_repair_and_stable_fallback(self):
        import stat
        import subprocess
        import sys

        now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
        future_ms = int((now_ts + 3600) * 1000)
        s_res_iso = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3)).isoformat().replace('+00:00', 'Z')
        oauth_resp = dict(five_hour=dict(utilization=25.0, resets_at=s_res_iso))

        claude_dir = self.root / '.claude'
        claude_dir.mkdir(exist_ok=True)
        (claude_dir / '.credentials.json').write_text(json.dumps(dict(claudeAiOauth=dict(
            accessToken='sk-ant-rec-token',
            expiresAt=future_ms,
            accountUuid='rec-au',
            organizationUuid='rec-ou',
        ))))

        def run_local(state_dir, salt_path, hist_path, *, fallback_salt=None):
            with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', state_dir), \
                    patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(salt_path), 'CLAUDE_CONFIG_DIR': ''}), \
                    patch.object(u, 'fetch_teamai_usage', return_value=None), \
                    patch.object(u, 'fetch_claude_oauth_usage', return_value=oauth_resp), \
                    patch.object(u, 'current_gemini_oauth', return_value=None), \
                    patch.object(u, 'current_codex', return_value=None):
                return u.local(read_cli=True, history_file=hist_path, fallback_salt=fallback_salt)

        # 1. Fresh install (no existing persistent data): creates salt, NO saltNotice
        fresh_state = self.root / 'fresh-state'
        fresh_salt = fresh_state / 'hash-salt'
        fresh_hist = self.root / 'fresh-hist' / 'quota-history.json'
        first = run_local(fresh_state, fresh_salt, fresh_hist)
        self.assertTrue(fresh_salt.exists())
        self.assertEqual(stat.S_IMODE(fresh_salt.stat().st_mode), 0o600)
        self.assertNotIn('saltNotice', first)
        self.assertEqual(len(first['rows']), 1)
        orig_salt_hex = fresh_salt.read_text(encoding='ascii')

        # Empty persistent files must not trigger false salt recreation warning
        empty_state = self.root / 'empty-data-state'
        empty_state.mkdir(mode=0o700)
        u.atomic(empty_state / 'claude-slots.json', {})
        u.atomic(empty_state / 'display-codes.json', {})
        empty_hist = self.root / 'empty-hist' / 'quota-history.json'
        u.save_quota_history(empty_hist, {})
        empty_run = run_local(empty_state, empty_state / 'hash-salt', empty_hist)
        self.assertNotIn('saltNotice', empty_run)

        # 2. Deleting hash-salt when persistent data exists -> recreates salt + reports recreated (once)
        fresh_salt.unlink()
        recreated = run_local(fresh_state, fresh_salt, fresh_hist)
        self.assertTrue(fresh_salt.exists())
        self.assertEqual(stat.S_IMODE(fresh_salt.stat().st_mode), 0o600)
        new_salt_hex = fresh_salt.read_text(encoding='ascii')
        self.assertNotEqual(new_salt_hex, orig_salt_hex)
        self.assertEqual(recreated.get('saltNotice'), dict(code='recreated', persistent=True))
        # Subsequent run finds healthy salt -> no saltNotice
        after_recreate = run_local(fresh_state, fresh_salt, fresh_hist)
        self.assertNotIn('saltNotice', after_recreate)
        self.assertEqual(after_recreate['rows'][0]['code'], recreated['rows'][0]['code'])
        self.assertEqual(after_recreate['rows'][0]['generation'], recreated['rows'][0]['generation'])

        # Verify each persistent file type individually triggers recreated detection for matching service
        for idx, kind in enumerate(('claude-slots', 'gemini-slots', 'codex-slots', 'display-codes', 'quota-history')):
            t_state = self.root / f'trigger-{idx}'
            t_state.mkdir(mode=0o700)
            t_salt = t_state / 'hash-salt'
            t_hist = self.root / f'trigger-hist-{idx}' / 'quota-history.json'
            if kind.endswith('-slots'):
                u.atomic(t_state / f'{kind}.json', {'a' * 64: 0})
            elif kind == 'display-codes':
                u.atomic(t_state / 'display-codes.json', {'claude:' + 'a' * 64: dict(code='A1B2C3', generation='1' * 32)})
            else:
                u.save_quota_history(t_hist, {'claude:' + 'a' * 64: [dict(at=now_ts - 60, s_rem=80.0)]})
            if kind == 'gemini-slots':
                gem_row = lambda _home: dict(
                    _hash=u.digest('gemini-account:trigger@example.invalid'),
                    _legacy_hash=u.legacy_digest('gemini-account:trigger@example.invalid'),
                    at=now_ts, service='Gemini', sourceLabel='Gemini CLI',
                    short=dict(left=80.0, reset=now_ts + 3600), week=None,
                )
                with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', t_state), \
                        patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(t_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                        patch.object(u, 'fetch_teamai_usage', return_value=None), \
                        patch.object(u, 'current_claude_accounts', return_value=[]), \
                        patch.object(u, 'current_gemini_oauth', side_effect=gem_row), \
                        patch.object(u, 'current_codex', return_value=None):
                    res = u.local(read_cli=True, history_file=t_hist)
            elif kind == 'codex-slots':
                cx_row = lambda: u.cli_quota(dict(accountId='trigger-cx', rateLimits=dict(
                    limitId='codex', planType='pro',
                    primary=dict(windowDurationMins=300, usedPercent=20, resetsAt=int(now_ts + 3600)),
                )), now_ts)
                with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', t_state), \
                        patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(t_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                        patch.object(u, 'fetch_teamai_usage', return_value=None), \
                        patch.object(u, 'current_claude_accounts', return_value=[]), \
                        patch.object(u, 'current_gemini_oauth', return_value=None), \
                        patch.object(u, 'current_codex', side_effect=cx_row):
                    res = u.local(read_cli=True, history_file=t_hist)
            else:
                res = run_local(t_state, t_salt, t_hist)
            self.assertEqual(res.get('saltNotice'), dict(code='recreated', persistent=True), f'failed for {kind}')

        # Zero observed accounts with salted (v1.3.2+) persistent files + missing hash-salt -> MUST report recreated
        zero_obs_state = self.root / 'zero-obs-state'
        zero_obs_state.mkdir(mode=0o700)
        u.atomic(zero_obs_state / 'display-codes.json', {
            'claude:' + 'e' * 64: dict(code='Z1Y2X3', generation='2' * 32, saltVersion=1),
        })
        zero_obs_salt = zero_obs_state / 'hash-salt'
        zero_obs_hist = self.root / 'zero-obs-hist' / 'quota-history.json'
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', zero_obs_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(zero_obs_salt), 'CLAUDE_CONFIG_DIR': ''}):
            zero_obs_res = u.local(read_cli=False, history_file=zero_obs_hist)
        self.assertEqual(zero_obs_res.get('saltNotice'), dict(code='recreated', persistent=True))

        # Mixed state (one legacy SHA-256 account + one v1.3.2 salted HMAC account, both observed) -> MUST report recreated
        mixed_state = self.root / 'mixed-loss-state'
        mixed_state.mkdir(mode=0o700)
        mixed_salt = mixed_state / 'hash-salt'
        mixed_hist = self.root / 'mixed-loss-hist' / 'quota-history.json'
        leg_id = 'mix-leg-au:mix-leg-ou'
        lost_id = 'mix-lost-au:mix-lost-ou'
        old_lost_hmac = u.digest(lost_id, salt=b'\x99' * 32)
        u.atomic(mixed_state / 'claude-slots.json', {u.legacy_digest(leg_id): 0, old_lost_hmac: 1})
        u.atomic(mixed_state / 'display-codes.json', {
            'claude:' + u.legacy_digest(leg_id): dict(code='M1A2B3', generation='3' * 32),
            'claude:' + old_lost_hmac: dict(code='M2C3D4', generation='4' * 32, saltVersion=1),
        })
        mixed_team = dict(providers=dict(claude=dict(accounts=[
            dict(id=leg_id, enabled=True, measuredAt=dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00', 'Z'),
                 windows={'5h': dict(usage=0.20, resetsAt=s_res_iso)}),
            dict(id=lost_id, enabled=True, measuredAt=dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00', 'Z'),
                 windows={'5h': dict(usage=0.30, resetsAt=s_res_iso)}),
        ])))
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', mixed_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(mixed_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=mixed_team), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            mixed_res = u.local(read_cli=True, history_file=mixed_hist)
        self.assertEqual(mixed_res.get('saltNotice'), dict(code='recreated', persistent=True))

        # 3. Current UID + valid 64-hex + loose permissions (0o644) -> auto-repaired to 0o600 keeping salt & code
        keep_code = after_recreate['rows'][0]['code']
        keep_gen = after_recreate['rows'][0]['generation']
        fresh_salt.chmod(0o644)
        repaired = run_local(fresh_state, fresh_salt, fresh_hist)
        self.assertEqual(stat.S_IMODE(fresh_salt.stat().st_mode), 0o600)
        self.assertEqual(fresh_salt.read_text(encoding='ascii'), new_salt_hex)
        self.assertEqual(repaired.get('saltNotice'), dict(code='permissions_repaired', persistent=True))
        self.assertEqual(repaired['rows'][0]['code'], keep_code)
        self.assertEqual(repaired['rows'][0]['generation'], keep_gen)
        # Next refresh clears the one-time repair notice
        after_repair = run_local(fresh_state, fresh_salt, fresh_hist)
        self.assertNotIn('saltNotice', after_repair)
        self.assertEqual(after_repair['rows'][0]['code'], keep_code)

        # If os.fchmod fails on loose permissions -> persistent=False, unsafe_permissions, stable code across 2 runs
        fresh_salt.chmod(0o644)
        display_before = (fresh_state / 'display-codes.json').read_text()
        with patch.object(u.os, 'fchmod', side_effect=PermissionError('chmod denied')):
            fchmod_run1 = run_local(fresh_state, fresh_salt, fresh_hist)
            u._EPHEMERAL_SALT = None
            fchmod_run2 = run_local(fresh_state, fresh_salt, fresh_hist)
        self.assertEqual(fchmod_run1.get('saltNotice'), dict(code='unsafe_permissions', persistent=False))
        self.assertEqual(fchmod_run2.get('saltNotice'), dict(code='unsafe_permissions', persistent=False))
        self.assertEqual(fchmod_run1['rows'][0]['code'], fchmod_run2['rows'][0]['code'])
        self.assertEqual(fchmod_run1['rows'][0]['generation'], fchmod_run2['rows'][0]['generation'])
        self.assertEqual((fresh_state / 'display-codes.json').read_text(), display_before)
        fresh_salt.chmod(0o600)

        # 4a. Other UID owned salt file -> NEVER fchmod, disk untouched, stable code across 2 runs, unsafe_owner
        uid_state = self.root / 'uid-state'
        uid_state.mkdir(mode=0o700)
        uid_salt = uid_state / 'hash-salt'
        uid_salt.write_text('c' * 64)
        uid_salt.chmod(0o644)
        uid_hist = self.root / 'uid-hist' / 'quota-history.json'
        real_fstat = os.fstat

        def fake_other_uid_fstat(fd):
            st = real_fstat(fd)
            if st.st_ino == os.lstat(uid_salt).st_ino:
                return SimpleNamespace(st_mode=st.st_mode, st_uid=os.geteuid() + 1, st_size=st.st_size)
            return st

        with patch.object(u.os, 'fstat', side_effect=fake_other_uid_fstat), \
                patch.object(u.os, 'fchmod', wraps=os.fchmod) as spy_fchmod:
            uid_r1 = run_local(uid_state, uid_salt, uid_hist)
            u._EPHEMERAL_SALT = None
            uid_r2 = run_local(uid_state, uid_salt, uid_hist)
        self.assertEqual(uid_r1.get('saltNotice'), dict(code='unsafe_owner', persistent=False))
        self.assertEqual(uid_r2.get('saltNotice'), dict(code='unsafe_owner', persistent=False))
        self.assertEqual(uid_r1['rows'][0]['code'], uid_r2['rows'][0]['code'])
        self.assertEqual(uid_r1['rows'][0]['generation'], uid_r2['rows'][0]['generation'])
        self.assertEqual(stat.S_IMODE(uid_salt.stat().st_mode), 0o644)
        spy_fchmod.assert_not_called()
        self.assertFalse((uid_state / 'display-codes.json').exists())
        self.assertFalse((uid_state / 'claude-slots.json').exists())
        self.assertFalse(uid_hist.exists())

        # 4b. Symlink salt file -> NEVER fchmod target, disk untouched, stable code across 2 runs, symlink
        sym_state = self.root / 'sym-rec-state'
        sym_state.mkdir(mode=0o700)
        sym_target = self.root / 'sym-rec-target'
        sym_target.write_text('d' * 64)
        sym_target.chmod(0o644)
        sym_salt = sym_state / 'hash-salt'
        sym_salt.symlink_to(sym_target)
        sym_hist = self.root / 'sym-rec-hist' / 'quota-history.json'
        sym_r1 = run_local(sym_state, sym_salt, sym_hist)
        u._EPHEMERAL_SALT = None
        sym_r2 = run_local(sym_state, sym_salt, sym_hist)
        self.assertEqual(sym_r1.get('saltNotice'), dict(code='symlink', persistent=False))
        self.assertEqual(sym_r2.get('saltNotice'), dict(code='symlink', persistent=False))
        self.assertEqual(sym_r1['rows'][0]['code'], sym_r2['rows'][0]['code'])
        self.assertEqual(sym_r1['rows'][0]['generation'], sym_r2['rows'][0]['generation'])
        self.assertEqual(stat.S_IMODE(sym_target.stat().st_mode), 0o644)
        self.assertFalse((sym_state / 'display-codes.json').exists())
        self.assertFalse(sym_hist.exists())

        # 4c. Corrupt salt file -> NEVER overwritten/chmodded, disk untouched, stable code across 2 runs, corrupt
        bad_state = self.root / 'corrupt-rec-state'
        bad_state.mkdir(mode=0o700)
        bad_salt = bad_state / 'hash-salt'
        bad_salt.write_text('corrupted-not-hex')
        bad_salt.chmod(0o644)
        bad_hist = self.root / 'corrupt-rec-hist' / 'quota-history.json'
        bad_r1 = run_local(bad_state, bad_salt, bad_hist)
        u._EPHEMERAL_SALT = None
        bad_r2 = run_local(bad_state, bad_salt, bad_hist)
        self.assertEqual(bad_r1.get('saltNotice'), dict(code='corrupt', persistent=False))
        self.assertEqual(bad_r2.get('saltNotice'), dict(code='corrupt', persistent=False))
        self.assertEqual(bad_r1['rows'][0]['code'], bad_r2['rows'][0]['code'])
        self.assertEqual(bad_r1['rows'][0]['generation'], bad_r2['rows'][0]['generation'])
        self.assertEqual(bad_salt.read_text(), 'corrupted-not-hex')
        self.assertEqual(stat.S_IMODE(bad_salt.stat().st_mode), 0o644)
        self.assertFalse((bad_state / 'display-codes.json').exists())
        self.assertFalse(bad_hist.exists())

        # Explicit Swift session fallback_salt stays stable across runs and differs from another session salt
        sess_a = bytes.fromhex('11' * 32)
        sess_b = bytes.fromhex('22' * 32)
        sr1 = run_local(bad_state, bad_salt, bad_hist, fallback_salt=sess_a)
        sr2 = run_local(bad_state, bad_salt, bad_hist, fallback_salt=sess_a)
        sr3 = run_local(bad_state, bad_salt, bad_hist, fallback_salt=sess_b)
        self.assertEqual(sr1['rows'][0]['code'], sr2['rows'][0]['code'])
        self.assertEqual(sr1['rows'][0]['generation'], sr2['rows'][0]['generation'])
        self.assertNotEqual(sr1['rows'][0]['generation'], sr3['rows'][0]['generation'])

        # Separate subprocess invocation with --fallback-salt-stdin on isolated HOME reports corrupt without writing
        iso_home = self.root / 'iso-cli-home'
        iso_state = iso_home / 'Library/Application Support/UsageBoard'
        iso_state.mkdir(parents=True, mode=0o700)
        iso_salt = iso_state / 'hash-salt'
        iso_salt.write_text('bad-salt')
        iso_salt.chmod(0o600)
        env = dict(os.environ, HOME=str(iso_home), AIUSAGEBOARD_SALT_FILE=str(iso_salt),
                   AIUSAGEBOARD_HISTORY_FILE=str(iso_home / 'hist.json'), CLAUDE_CONFIG_DIR='')
        proc = subprocess.run(
            [sys.executable, '-I', str(Path(u.__file__).resolve()), 'local', '--fallback-salt-stdin'],
            input=('33' * 32 + '\n').encode('ascii'),
            capture_output=True,
            env=env,
            timeout=15,
            check=True,
        )
        cli_out = json.loads(proc.stdout.decode('utf-8'))
        self.assertEqual(cli_out.get('saltNotice'), dict(code='corrupt', persistent=False))
        self.assertFalse((iso_state / 'display-codes.json').exists())
        self.assertFalse((iso_home / 'hist.json').exists())

        # README must honestly describe local salt storage scope without overstating offline local resistance
        readme_text = (Path(u.__file__).resolve().parent / 'README.md').read_text(encoding='utf-8')
        self.assertNotIn('로컬 파일만으로 이메일 후보 대조를 할 수 없도록', readme_text)
        self.assertIn('0700', readme_text)
        self.assertIn('0600', readme_text)

    def test_upgrade_salt_version_marker_and_no_false_recreated_notice(self):
        now_dt = dt.datetime.now(dt.timezone.utc)
        now_ts = now_dt.timestamp()
        s_res_dt = now_dt + dt.timedelta(hours=3)
        w_res_dt = now_dt + dt.timedelta(days=4)
        s_res = s_res_dt.timestamp()
        w_res = w_res_dt.timestamp()
        s_res_iso = s_res_dt.isoformat().replace('+00:00', 'Z')
        w_res_iso = w_res_dt.isoformat().replace('+00:00', 'Z')

        def make_team_payload(account_ids):
            return dict(providers=dict(claude=dict(accounts=[
                dict(
                    id=aid,
                    enabled=True,
                    measuredAt=now_dt.isoformat().replace('+00:00', 'Z'),
                    plan='default_claude_max_5x',
                    windows={
                        '5h': dict(usage=0.25, resetsAt=s_res_iso),
                        '7d': dict(usage=0.20, resetsAt=w_res_iso),
                    },
                )
                for aid in account_ids
            ])))

        def make_codex_fn(account_id):
            def _fn():
                return u.cli_quota(dict(accountId=account_id, rateLimits=dict(
                    limitId='codex', planType='pro',
                    primary=dict(windowDurationMins=300, usedPercent=30, resetsAt=int(s_res)),
                    secondary=dict(windowDurationMins=10080, usedPercent=20, resetsAt=int(w_res)),
                )), now_ts)
            return _fn

        # Scenario 1: <= v1.3.0 unsalted data -> v1.3.2 OFFLINE (0 accounts) first refresh -> ONLINE second refresh
        s1_state = self.root / 'upg-s1-state'
        s1_state.mkdir(mode=0o700)
        s1_salt = s1_state / 'hash-salt'
        s1_hist = self.root / 'upg-s1-hist' / 'quota-history.json'
        c_a = 'upg-c-a:upg-o-a'
        x_a = 'upg-cx-a'
        leg_c_a = u.legacy_digest(c_a)
        leg_x_a = u.legacy_digest(x_a)
        u.atomic(s1_state / 'claude-slots.json', {leg_c_a: 0})
        u.atomic(s1_state / 'codex-slots.json', {leg_x_a: 0})
        u.atomic(s1_state / 'display-codes.json', {
            'claude:' + leg_c_a: dict(code='A1B2C3', generation='aa' * 16),
            'codex:' + leg_x_a: dict(code='X1Y2Z3', generation='bb' * 16),
        })
        u.atomic(s1_state / 'Menu/names.json', dict(
            version=3, labels=[''] * 6, bindings=[''] * 6,
            custom={'aa' * 16: '기존클로드', 'bb' * 16: '기존코덱스'},
        ))
        # Include both an expired (>8d) point and recent points to ensure pruning during offline run
        # does not prematurely stamp saltVersion: 1 onto an unmigrated <= v1.3.0 history file.
        u.save_quota_history(s1_hist, {
            'claude:' + leg_c_a: [
                dict(at=now_ts - 10 * 86400, s_rem=99.0, s_res=s_res - 10 * 86400),
                dict(at=now_ts - 1200, s_rem=88.0, s_res=s_res, w_rem=90.0, w_res=w_res),
            ],
            'codex:' + leg_x_a: [
                dict(at=now_ts - 1000, s_rem=81.0, s_res=s_res, w_rem=85.0, w_res=w_res),
            ],
        })

        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s1_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s1_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=None), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            s1_offline = u.local(read_cli=True, history_file=s1_hist)
        self.assertTrue(s1_salt.exists())
        self.assertNotIn('saltNotice', s1_offline)
        # Legacy entries and absence of saltVersion marker must be preserved after offline run
        s1_reg_off = json.loads((s1_state / 'display-codes.json').read_text())
        self.assertIn('claude:' + leg_c_a, s1_reg_off)
        self.assertNotIn('saltVersion', s1_reg_off['claude:' + leg_c_a])
        s1_hist_doc_off = json.loads(s1_hist.read_text())
        self.assertNotIn('saltVersion', s1_hist_doc_off)
        self.assertIn('claude:' + leg_c_a, s1_hist_doc_off['accounts'])

        # Second refresh online: seamlessly migrates all legacy slots, codes, generations (aliases), history
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s1_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s1_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=make_team_payload([c_a])), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', side_effect=make_codex_fn(x_a)):
            s1_online = u.local(read_cli=True, history_file=s1_hist)
        self.assertNotIn('saltNotice', s1_online)
        self.assertEqual(s1_online['rows'][0]['code'], 'A1B2C3')
        self.assertEqual(s1_online['rows'][0]['generation'], 'aa' * 16)
        self.assertEqual([p['rem'] for p in s1_online['rows'][0]['shortHistory']], [88.0, 75.0])
        self.assertEqual(s1_online['codex'][0]['slot'], 0)
        self.assertEqual(s1_online['codex'][0]['code'], 'X1Y2Z3')
        self.assertEqual(s1_online['codex'][0]['generation'], 'bb' * 16)
        self.assertEqual([p['rem'] for p in s1_online['codex'][0]['shortHistory']], [81.0, 70.0])
        s1_salt_bytes, _ = u.load_or_create_salt(salt_file=s1_salt)
        s1_reg_on = json.loads((s1_state / 'display-codes.json').read_text())
        self.assertEqual(s1_reg_on['claude:' + u.digest(c_a, salt=s1_salt_bytes)].get('saltVersion'), 1)
        self.assertEqual(json.loads(s1_hist.read_text()).get('saltVersion'), 1)

        # Scenario 2: <= v1.3.0 unsalted data (Account A) -> v1.3.2 upgrade observing Account A + new Account B
        s2_state = self.root / 'upg-s2-state'
        s2_state.mkdir(mode=0o700)
        s2_salt = s2_state / 'hash-salt'
        s2_hist = self.root / 'upg-s2-hist' / 'quota-history.json'
        c_old = 'upg-s2-old:org-1'
        c_new = 'upg-s2-new:org-2'
        leg_old = u.legacy_digest(c_old)
        u.atomic(s2_state / 'claude-slots.json', {leg_old: 0})
        u.atomic(s2_state / 'display-codes.json', {
            'claude:' + leg_old: dict(code='C1D2E3', generation='cc' * 16),
        })
        u.save_quota_history(s2_hist, {
            'claude:' + leg_old: [dict(at=now_ts - 900, s_rem=91.0, s_res=s_res)],
        })
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s2_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s2_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=make_team_payload([c_old, c_new])), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            s2_res = u.local(read_cli=True, history_file=s2_hist)
        self.assertNotIn('saltNotice', s2_res)
        self.assertEqual(len(s2_res['rows']), 2)
        self.assertEqual(s2_res['rows'][0]['code'], 'C1D2E3')
        self.assertEqual(s2_res['rows'][0]['generation'], 'cc' * 16)
        self.assertEqual([p['rem'] for p in s2_res['rows'][0]['shortHistory']], [91.0, 75.0])
        self.assertNotEqual(s2_res['rows'][1]['code'], 'C1D2E3')
        self.assertNotEqual(s2_res['rows'][1]['generation'], 'cc' * 16)

        # Scenario 3: <= v1.3.0 unsalted data (Claude only) -> v1.3.2 upgrade with Claude offline & new Codex online
        s3_state = self.root / 'upg-s3-state'
        s3_state.mkdir(mode=0o700)
        s3_salt = s3_state / 'hash-salt'
        s3_hist = self.root / 'upg-s3-hist' / 'quota-history.json'
        c_only = 'upg-s3-c:org-3'
        leg_c_only = u.legacy_digest(c_only)
        u.atomic(s3_state / 'claude-slots.json', {leg_c_only: 0})
        u.atomic(s3_state / 'display-codes.json', {
            'claude:' + leg_c_only: dict(code='F1G2H3', generation='dd' * 16),
        })
        u.save_quota_history(s3_hist, {
            'claude:' + leg_c_only: [dict(at=now_ts - 800, s_rem=84.0, s_res=s_res)],
        })
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s3_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s3_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=None), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', side_effect=make_codex_fn('upg-s3-cx')):
            s3_first = u.local(read_cli=True, history_file=s3_hist)
        self.assertNotIn('saltNotice', s3_first)
        self.assertEqual(len(s3_first['codex']), 1)
        # Legacy Claude data remains intact on disk
        self.assertIn(leg_c_only, json.loads((s3_state / 'claude-slots.json').read_text()))
        self.assertIn('claude:' + leg_c_only, json.loads((s3_state / 'display-codes.json').read_text()))
        s3_hist_mid, _ = u._load_quota_history_with_meta(s3_hist)[:2]
        self.assertIn('claude:' + leg_c_only, s3_hist_mid)
        # When Claude comes back online next refresh, it migrates losslessly with no saltNotice
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s3_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s3_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=make_team_payload([c_only])), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', side_effect=make_codex_fn('upg-s3-cx')):
            s3_second = u.local(read_cli=True, history_file=s3_hist)
        self.assertNotIn('saltNotice', s3_second)
        self.assertEqual(s3_second['rows'][0]['code'], 'F1G2H3')
        self.assertEqual(s3_second['rows'][0]['generation'], 'dd' * 16)
        self.assertEqual([p['rem'] for p in s3_second['rows'][0]['shortHistory']], [84.0, 75.0])

        # Scenario 4: v1.3.1 salted data (no saltVersion marker) -> hash-salt deleted -> online rerun emits recreated
        s4_state = self.root / 'upg-s4-state'
        s4_state.mkdir(mode=0o700)
        s4_salt = s4_state / 'hash-salt'
        s4_hist = self.root / 'upg-s4-hist' / 'quota-history.json'
        c_v131 = 'upg-s4-c:org-4'
        v131_salt = bytes.fromhex('55' * 32)
        v131_hmac = u.digest(c_v131, salt=v131_salt)
        u.atomic(s4_state / 'claude-slots.json', {v131_hmac: 0})
        u.atomic(s4_state / 'display-codes.json', {
            'claude:' + v131_hmac: dict(code='J1K2L3', generation='ee' * 16),
        })
        u.save_quota_history(s4_hist, {
            'claude:' + v131_hmac: [dict(at=now_ts - 600, s_rem=77.0, s_res=s_res)],
        })
        # Also verify healthy v1.3.1 -> v1.3.2 upgrade first (with hash-salt present) keeps data & stamps saltVersion: 1
        s4_healthy_state = self.root / 'upg-s4-healthy'
        s4_healthy_state.mkdir(mode=0o700)
        s4_healthy_salt = s4_healthy_state / 'hash-salt'
        s4_healthy_salt.write_text(v131_salt.hex(), encoding='ascii')
        s4_healthy_salt.chmod(0o600)
        s4_healthy_hist = self.root / 'upg-s4-healthy-hist' / 'quota-history.json'
        u.atomic(s4_healthy_state / 'claude-slots.json', {v131_hmac: 0})
        u.atomic(s4_healthy_state / 'display-codes.json', {
            'claude:' + v131_hmac: dict(code='J1K2L3', generation='ee' * 16),
        })
        # Debounced (<60s identical) point verifies saltVersion: 1 is stamped even when no new point is appended
        u.save_quota_history(s4_healthy_hist, {
            'claude:' + v131_hmac: [dict(at=now_ts - 10, s_rem=75.0, s_res=s_res, w_rem=80.0, w_res=w_res)],
        })
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s4_healthy_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s4_healthy_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=make_team_payload([c_v131])), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            s4_healthy_res = u.local(read_cli=True, history_file=s4_healthy_hist)
        self.assertNotIn('saltNotice', s4_healthy_res)
        self.assertEqual(s4_healthy_res['rows'][0]['code'], 'J1K2L3')
        self.assertEqual(s4_healthy_res['rows'][0]['generation'], 'ee' * 16)
        self.assertEqual(
            json.loads((s4_healthy_state / 'display-codes.json').read_text())['claude:' + v131_hmac].get('saltVersion'),
            1,
        )
        self.assertEqual(json.loads(s4_healthy_hist.read_text()).get('saltVersion'), 1)

        # Now test deleted hash-salt on unmarked v1.3.1 store -> online rerun MUST emit recreated
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s4_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s4_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=make_team_payload([c_v131])), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            s4_lost = u.local(read_cli=True, history_file=s4_hist)
        self.assertEqual(s4_lost.get('saltNotice'), dict(code='recreated', persistent=True))

        # Scenario 5: v1.3.2 salted data (saltVersion: 1) -> hash-salt deleted -> BOTH offline (0 accounts) & online emit recreated
        for mode in ('offline', 'online'):
            s5_state = self.root / f'upg-s5-{mode}'
            s5_state.mkdir(mode=0o700)
            s5_salt = s5_state / 'hash-salt'
            s5_hist = self.root / f'upg-s5-{mode}-hist' / 'quota-history.json'
            with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s5_state), \
                    patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s5_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                    patch.object(u, 'fetch_teamai_usage', return_value=make_team_payload([c_v131])), \
                    patch.object(u, 'current_claude_accounts', return_value=[]), \
                    patch.object(u, 'current_gemini_oauth', return_value=None), \
                    patch.object(u, 'current_codex', return_value=None):
                init_res = u.local(read_cli=True, history_file=s5_hist)
            self.assertNotIn('saltNotice', init_res)
            s5_salt.unlink()
            payload_after = None if mode == 'offline' else make_team_payload([c_v131])
            with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s5_state), \
                    patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s5_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                    patch.object(u, 'fetch_teamai_usage', return_value=payload_after), \
                    patch.object(u, 'current_claude_accounts', return_value=[]), \
                    patch.object(u, 'current_gemini_oauth', return_value=None), \
                    patch.object(u, 'current_codex', return_value=None):
                lost_res = u.local(read_cli=True, history_file=s5_hist)
            self.assertEqual(lost_res.get('saltNotice'), dict(code='recreated', persistent=True), f'failed for {mode}')

        # Also verify history-only saltVersion: 1 triggers recreated even when offline and display-codes.json is absent
        s5_hist_only_state = self.root / 'upg-s5-hist-only'
        s5_hist_only_state.mkdir(mode=0o700)
        s5_hist_only_salt = s5_hist_only_state / 'hash-salt'
        s5_hist_only_file = self.root / 'upg-s5-hist-only-file' / 'quota-history.json'
        u.save_quota_history(
            s5_hist_only_file,
            {'claude:' + 'f' * 64: [dict(at=now_ts - 60, s_rem=60.0)]},
            salt_version=u.SALT_VERSION,
        )
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', s5_hist_only_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(s5_hist_only_salt), 'CLAUDE_CONFIG_DIR': ''}):
            s5_hist_only_res = u.local(read_cli=False, history_file=s5_hist_only_file)
        self.assertEqual(s5_hist_only_res.get('saltNotice'), dict(code='recreated', persistent=True))

    def test_unsalted_literal_gemini_models_excluded_from_salt_tracking(self):
        now_dt = dt.datetime.now(dt.timezone.utc)
        now_ts = now_dt.timestamp()
        s_res_dt = now_dt + dt.timedelta(hours=3)
        w_res_dt = now_dt + dt.timedelta(days=4)
        s_res = s_res_dt.timestamp()
        w_res = w_res_dt.timestamp()
        now_iso = now_dt.isoformat().replace('+00:00', 'Z')
        s_res_iso = s_res_dt.isoformat().replace('+00:00', 'Z')
        w_res_iso = w_res_dt.isoformat().replace('+00:00', 'Z')

        def teamai_payload(claude_ids=(), *, include_gemini=True):
            providers = {}
            if claude_ids:
                providers['claude'] = dict(accounts=[
                    dict(
                        id=cid,
                        enabled=True,
                        measuredAt=now_iso,
                        plan='default_claude_max_5x',
                        windows={
                            '5h': dict(usage=0.25, resetsAt=s_res_iso),
                            '7d': dict(usage=0.20, resetsAt=w_res_iso),
                        },
                    )
                    for cid in claude_ids
                ])
            if include_gemini:
                providers['gemini'] = dict(
                    measuredAt=now_iso,
                    plan='AI Pro',
                    groups=[dict(
                        name='Gemini Models',
                        windows={
                            '5h': dict(usage=0.15, resetsAt=s_res_iso),
                            'weekly': dict(usage=0.30, resetsAt=w_res_iso),
                        },
                    )],
                )
            return dict(providers=providers)

        # 1a. <= v1.3.0 store with ONLY gemini:models -> upgrade emits NO saltNotice & does NOT stamp saltVersion
        gm_only_state = self.root / 'gm-only-state'
        gm_only_state.mkdir(mode=0o700)
        gm_only_salt = gm_only_state / 'hash-salt'
        gm_only_hist = self.root / 'gm-only-hist' / 'quota-history.json'
        u.atomic(gm_only_state / 'gemini-slots.json', {'models': 0})
        u.atomic(gm_only_state / 'display-codes.json', {
            'gemini:models': dict(code='G1M2N3', generation='1a' * 16),
        })
        u.save_quota_history(gm_only_hist, {
            'gemini:models': [dict(at=now_ts - 900, s_rem=92.0, s_res=s_res, w_rem=80.0, w_res=w_res)],
        })

        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', gm_only_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(gm_only_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=teamai_payload()), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            gm_only_res = u.local(read_cli=True, history_file=gm_only_hist)
        self.assertNotIn('saltNotice', gm_only_res)
        self.assertEqual(len(gm_only_res['rows']), 1)
        self.assertEqual(gm_only_res['rows'][0]['code'], 'G1M2N3')
        self.assertEqual(gm_only_res['rows'][0]['generation'], '1a' * 16)
        self.assertEqual([p['rem'] for p in gm_only_res['rows'][0]['shortHistory']], [92.0, 85.0])
        gm_only_reg = json.loads((gm_only_state / 'display-codes.json').read_text())
        self.assertEqual(gm_only_reg, {'gemini:models': dict(code='G1M2N3', generation='1a' * 16)})
        self.assertNotIn('saltVersion', json.loads(gm_only_hist.read_text()))

        # 2. Deleting hash-salt on a gemini:models-only store MUST NOT trigger false recreated notice
        gm_only_salt.unlink()
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', gm_only_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(gm_only_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=teamai_payload()), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            gm_after_unlink = u.local(read_cli=True, history_file=gm_only_hist)
        self.assertNotIn('saltNotice', gm_after_unlink)
        self.assertEqual(gm_after_unlink['rows'][0]['code'], 'G1M2N3')
        self.assertEqual(gm_after_unlink['rows'][0]['generation'], '1a' * 16)
        self.assertEqual([p['rem'] for p in gm_after_unlink['rows'][0]['shortHistory']], [92.0, 85.0])

        # 1b. <= v1.3.0 store with Claude + gemini:models -> Claude offline & only gemini:models observed on upgrade
        gm_claude_state = self.root / 'gm-claude-off-state'
        gm_claude_state.mkdir(mode=0o700)
        gm_claude_salt = gm_claude_state / 'hash-salt'
        gm_claude_hist = self.root / 'gm-claude-off-hist' / 'quota-history.json'
        c_id = 'gm-mix-c:gm-mix-o'
        leg_c = u.legacy_digest(c_id)
        u.atomic(gm_claude_state / 'claude-slots.json', {leg_c: 0})
        u.atomic(gm_claude_state / 'gemini-slots.json', {'models': 0})
        u.atomic(gm_claude_state / 'display-codes.json', {
            'claude:' + leg_c: dict(code='C4D5E6', generation='2b' * 16),
            'gemini:models': dict(code='G4H5J6', generation='3c' * 16),
        })
        u.save_quota_history(gm_claude_hist, {
            'claude:' + leg_c: [dict(at=now_ts - 1200, s_rem=88.0, s_res=s_res)],
            'gemini:models': [dict(at=now_ts - 900, s_rem=90.0, s_res=s_res)],
        })

        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', gm_claude_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(gm_claude_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=teamai_payload()), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            gm_off_res = u.local(read_cli=True, history_file=gm_claude_hist)
        self.assertNotIn('saltNotice', gm_off_res)
        self.assertEqual(gm_off_res['rows'][0]['code'], 'G4H5J6')
        self.assertEqual(gm_off_res['rows'][0]['generation'], '3c' * 16)
        # Neither gemini:models nor unmigrated <= v1.3.0 quota-history should be prematurely marked saltVersion=1
        reg_mid = json.loads((gm_claude_state / 'display-codes.json').read_text())
        self.assertNotIn('saltVersion', reg_mid['gemini:models'])
        self.assertNotIn('saltVersion', reg_mid['claude:' + leg_c])
        self.assertNotIn('saltVersion', json.loads(gm_claude_hist.read_text()))

        # 3. Next run with Claude online + gemini:models -> Claude migrates & gets saltVersion=1, gemini:models stays unmarked;
        # deleting hash-salt afterwards MUST emit recreated (even if only gemini:models is observed next)
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', gm_claude_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(gm_claude_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=teamai_payload([c_id])), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            gm_on_res = u.local(read_cli=True, history_file=gm_claude_hist)
        self.assertNotIn('saltNotice', gm_on_res)
        claude_row = next(r for r in gm_on_res['rows'] if r['service'] == 'Claude')
        self.assertEqual(claude_row['code'], 'C4D5E6')
        self.assertEqual(claude_row['generation'], '2b' * 16)
        self.assertEqual([p['rem'] for p in claude_row['shortHistory']], [88.0, 75.0])
        salt_bytes, _ = u.load_or_create_salt(salt_file=gm_claude_salt)
        reg_on = json.loads((gm_claude_state / 'display-codes.json').read_text())
        self.assertEqual(reg_on['claude:' + u.digest(c_id, salt=salt_bytes)].get('saltVersion'), 1)
        self.assertNotIn('saltVersion', reg_on['gemini:models'])
        self.assertEqual(json.loads(gm_claude_hist.read_text()).get('saltVersion'), 1)

        gm_claude_salt.unlink()
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', gm_claude_state), \
                patch.dict(os.environ, {'AIUSAGEBOARD_SALT_FILE': str(gm_claude_salt), 'CLAUDE_CONFIG_DIR': ''}), \
                patch.object(u, 'fetch_teamai_usage', return_value=teamai_payload()), \
                patch.object(u, 'current_claude_accounts', return_value=[]), \
                patch.object(u, 'current_gemini_oauth', return_value=None), \
                patch.object(u, 'current_codex', return_value=None):
            gm_lost_res = u.local(read_cli=True, history_file=gm_claude_hist)
        self.assertEqual(gm_lost_res.get('saltNotice'), dict(code='recreated', persistent=True))


if __name__ == '__main__':
    unittest.main()
