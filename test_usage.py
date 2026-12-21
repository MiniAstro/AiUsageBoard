import base64
import datetime as dt
import http.client
import json
import os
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

    def test_no_external_aggregator_dependency(self):
        forbidden = 'team' + 'ai'
        source = Path(u.__file__).read_text(encoding='utf-8').lower()
        self.assertNotIn(forbidden, source)
        for removed in ('team', 'dynamic_team', 'team_payload', 'team_rows', 'send_masks', 'masked_slots'):
            self.assertFalse(hasattr(u, removed))

    def test_prices(self):
        a = dict(input_tokens=100, output_tokens=10, cache_read_input_tokens=20,
                 cache_creation_input_tokens=9, cache_creation=dict(
                     ephemeral_1h_input_tokens=4, ephemeral_5m_input_tokens=5))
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


if __name__ == '__main__':
    unittest.main()
