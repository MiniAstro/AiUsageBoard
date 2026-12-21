import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import usage as u


class TestUsage(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.state = self.root/'mapping'
        self.accounts = [dict(id=str(i)*73, label=f'account #{i}',
                              plan='default_claude_max_'+('20x' if i == 6 else '5x'),
                              measuredAt='2026-12-20T01:02:03.444Z',
                              windows={'7d': dict(usage=i/10, resetsAt=None)})
                         for i in range(1, 7)]

    def rows(self):
        return u.team({'claude': dict(accounts=self.accounts)}, self.state)

    def test_alias(self):
        before = self.rows()
        self.assertEqual([r['claudeTier'] for r in before[:6]], ['Team']*5+['Max'])
        self.assertEqual(before[0]['week'], dict(left=90, reset=None))
        self.assertIsNone(before[0]['short'])
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.accounts.reverse()
        for i, a in enumerate(self.accounts):
            a['label'] = f'account #{i+1}'
        self.assertEqual(self.rows(), before)
        self.accounts[0]['id'] = self.accounts[1]['id']
        self.assertEqual(self.rows()[4:6], [None, None])
        self.state.write_text('{}')
        self.assertFalse(any(self.rows()))

    def test_lost_mapping_never_reenrolls(self):
        self.assertTrue(any(self.rows()))
        self.state.unlink()
        self.state.with_suffix('.check').unlink()
        self.accounts[0]['id'] = 'x'*73
        self.assertFalse(any(self.rows()))
        self.assertFalse(self.state.exists())

    def test_partial(self):
        self.accounts.pop()
        self.assertFalse(any(self.rows()))
        self.assertFalse(self.state.exists())

    def test_privacy(self):
        output = self.root/'usage.json'
        providers = dict(claude=dict(accounts=self.accounts),
                         gemini=dict(measuredAt='private', groups=[
                             dict(name='Gemini Models', windows={'weekly': dict(usage=.75, resetsAt='private')})]))
        self.accounts[0]['windows']['5h'] = dict(usage='private')
        with patch.object(u, 'STATE', self.root), patch.object(u, 'HOME', self.root), patch.object(u.subprocess, 'run') as run:
            run.return_value.stdout = json.dumps(dict(providers={'claude': providers['claude']}, gemini=providers['gemini']))
            summary = u.local()
            self.assertEqual(set(summary), {'local', 'codex', 'rows', 'sessions'})
            u.atomic(output, summary)
        self.assertNotIn('private', output.read_text())
        self.assertNotIn('1'*73, output.read_text())
        self.assertEqual(json.loads(output.read_bytes())['rows'][6]['week']['left'], 25)
        original = output.read_bytes()
        with patch.object(u.os, 'replace', side_effect=OSError), self.assertRaises(OSError):
            u.atomic(output, {})
        self.assertEqual(output.read_bytes(), original)

    def test_prices(self):
        a = dict(input_tokens=100, output_tokens=10, cache_read_input_tokens=20,
                 cache_creation_input_tokens=9, cache_creation=dict(
                     ephemeral_1h_input_tokens=4, ephemeral_5m_input_tokens=5))
        self.assertAlmostEqual(u.price('claude-opus-5-5', a), (400+200+4+32+25)/1e6)
        a.pop('cache_creation')
        self.assertIsNone(u.price('claude-opus-5-5', a))
        b = dict(input_tokens=100, output_tokens=10, cached_input_tokens=60)
        self.assertAlmostEqual(u.price('gpt-6.3-astra', b), 744/1e6)
        self.assertIsNone(u.price('unknown', b))
        b['cache_write_input_tokens'] = 5
        self.assertIsNone(u.price('gpt-6.3-astra', b))

    def test_call_scope_and_resume(self):
        now = dt.datetime.now().astimezone().replace(hour=12)
        directory = self.root/'.codex/sessions'
        directory.mkdir(parents=True)
        path = directory/'thread.jsonl'
        meta = dict(type='session_meta', payload=dict(id='session', creator_account_id='fixture-A'))
        context = dict(type='turn_context', payload=dict(model='gpt-6.3-astra'))
        def event(number, used, owner=None, source=None):
            info = dict(total_token_usage=dict(total_tokens=110*number),
                        last_token_usage=dict(total_tokens=110, input_tokens=100, output_tokens=10, cached_input_tokens=60))
            limits = dict(limit_id='codex', plan_type='pro', primary=dict(used_percent=used, window_minutes=300))
            payload = dict(type='token_count', info=info, rate_limits=limits)
            if owner is not None:
                limits['account_id'] = owner
            if source is not None:
                payload['usage_source'] = source
            return dict(type='event_msg', timestamp=(now-dt.timedelta(seconds=10-number)).isoformat(), payload=payload)
        def read(team, calls, count):
            path.write_text('\n'.join(map(json.dumps,[meta,context,*calls])))
            payload = dict(providers=dict(codex=dict(accounts=[dict(id=team,plan='pro')]))) if team else {}
            with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                    patch.object(u, 'team_payload', return_value=payload), \
                    patch.object(u.dt, 'datetime', wraps=dt.datetime) as clock:
                clock.now.return_value = now
                summary = u.local()
            cost = summary['local']
            self.assertEqual(sum(cost['daily'].values()), 110*count)
            self.assertEqual(cost['day'], .000744*count if count else None)
            self.assertEqual(cost['month'], cost['day'])
            self.assertNotIn('fixture', json.dumps(summary))
            return summary['codex']
        first = event(1,12,'fixture-A','direct')
        second = event(2,44)
        for team in ('fixture-A','fixture-B',None):
            rows = read(team,[first,second,second],2)
            self.assertEqual([r['short']['left'] for r in rows], [88,56])
            self.assertIn('generation',rows[0])
            self.assertEqual(set(rows[1]),{'accountUnverified','at','short'})
            self.assertTrue(rows[1]['accountUnverified'])
            unbound = read(team,[event(1,12),second],2)
            self.assertEqual(len(unbound),1)
            self.assertTrue(unbound[0]['accountUnverified'])
            self.assertEqual(unbound[0]['short']['left'],56)
            direct = read(team,[first,event(2,44,'fixture-B','direct')],2)
            self.assertEqual(len({r['generation'] for r in direct}),2)
            self.assertEqual(direct[0]['generation'],rows[0]['generation'])
            self.assertEqual(read(team,[first,event(2,44,'fixture-A','teamai')],1),rows[:1])
            self.assertEqual(read(team,[event(1,12,'fixture-A','teamai')],0),[])
            self.assertEqual(read(team,[event(1,12,None,'teamai'),second],1),rows[1:])
        base = (now-dt.timedelta(seconds=1)).isoformat(timespec='seconds')
        for owner in (None,'fixture-A'):
            early, late = event(1,12,owner), event(2,44,owner)
            early['timestamp'] = base[:19] + '.123111000' + base[19:]
            late['timestamp'] = base[:19] + '.123111001' + base[19:]
            for order in ([early,late],[late,early]):
                self.assertEqual(read(None,order,2)[0]['short']['left'],56)
        conflict = event(1,12,'fixture-A')
        conflict['payload']['account_id'] = 'fixture-B'
        self.assertTrue(read(None,[conflict],1)[0]['accountUnverified'])
        self.assertTrue(read(None,[event(1,12,'   ')],1)[0]['accountUnverified'])
        self.assertFalse((self.root/'linked-codex.json').exists())

    def test_relay_replica_scope(self):
        now = dt.datetime(2026,12,20,12)
        def write(name, session, source, total=110, used=44, account='A', offset=1, cached=60):
            path = self.session(name, [now-dt.timedelta(seconds=offset)])
            events = list(map(json.loads, path.read_text().splitlines()))
            events[0]['payload']['id'] = session
            p = events[-1]['payload']
            p['info']['total_token_usage']['total_tokens'] = total
            p['info']['last_token_usage']['cached_input_tokens'] = cached
            p['rate_limits'] = dict(limit_id='codex', primary=dict(window_minutes=300, used_percent=used))
            if account:
                p['rate_limits']['account_id'] = account
            if source:
                p['usage_source'] = source
            path.write_text('\n'.join(map(json.dumps,events)))
            return path
        def check(files, count, remaining, unit=.000744):
            for order in (files, list(reversed(files))):
                with patch.object(Path,'rglob',lambda path,_: order if path.name == 'sessions' else []):
                    cost, rows = u.scan(self.root, now)
                    self.assertEqual([r['short']['left'] for r in rows], remaining)
                    self.assertEqual(sum(cost['daily'].values()), 110*count)
                    self.assertAlmostEqual(cost['day'] or 0, unit*count)
                    self.assertEqual(cost['month'],cost['day'])
        prior = write('prior','prior','direct',used=12,offset=3)
        relay = write('origin','source','teamai')
        for session in ('source','copy'):
            replica = write('replica',session,None)
            check([relay,replica],0,[])
            check([prior,relay,replica],1,[88])
            growth = write('growth',session,None,total=220,used=50,offset=0)
            check([relay,replica,growth],1,[50])
            invalid = write('small',session,None,total=111,used=51,offset=0)
            check([relay,replica,invalid],0,[49])
            check([relay,write('direct',session,'direct')],1,[56])
            check([relay,write('other',session,None,account='B')],1,[56])
        marked = write('padded','source',' TeAmAi  ')
        check([marked,write('empty','elsewhere','  ')],0,[])
        check([marked,write('repeat','source',None,offset=0)],0,[])
        check([marked,write('typed','source',' DIRECT ')],1,[56])
        check([relay,write('fieldless','new',None,account=None)],1,[56])
        check([relay,write('independent','new',None,cached=50)],1,[56],.00082)
        check([write('standalone','source',None)],1,[56])

    def test_relay_rereport_at_unchanged_total(self):
        now = dt.datetime(2026,12,20,12)
        def write(name, session, offset, total, source, used, account='A'):
            path = self.session(name, [now-dt.timedelta(seconds=offset)])
            events = list(map(json.loads, path.read_text().splitlines()))
            events[0]['payload']['id'] = session
            payload = events[-1]['payload']
            payload['info']['total_token_usage']['total_tokens'] = total
            payload['rate_limits'] = dict(limit_id='codex', account_id=account,
                                          primary=dict(window_minutes=300, used_percent=used))
            if source:
                payload['usage_source'] = source
            path.write_text('\n'.join(map(json.dumps,events)))
            return path
        def check(files, count, remaining):
            for order in (files, list(reversed(files))):
                with patch.object(Path,'rglob',lambda path,_: order if path.name == 'sessions' else []):
                    cost, rows = u.scan(self.root, now)
                    self.assertEqual(sum(cost['daily'].values()), 110*count)
                    self.assertAlmostEqual(cost['day'] or 0, .000744*count)
                    self.assertEqual(cost['month'],cost['day'])
                    self.assertEqual(sorted(r['short']['left'] for r in rows), remaining)
        prior = write('prior','same',4,110,'direct',12)
        original = write('relay','same',3,220,'teamai',44)
        for source, used in [(None,45),('unsupported',44)]:
            for offset in (3,2):
                with self.subTest(source=source, offset=offset):
                    replay = write('report','same',offset,220,source,used)
                    check([prior,original,replay],1,[88])
                    check([original,replay],0,[])
                    check([prior,replay],2,[100-used])
                    check([prior,original,replay,write('growth','same',1,330,None,50)],2,[50])
            shifted = write('shifted','other',2,220,source,used)
            check([prior,original,shifted],2,[100-used])
        check([prior,original,write('direct','same',2,220,'direct',44)],1,[56])
        check([prior,original,write('other','same',2,220,None,44,'B')],1,[56,88])
        check([prior,original,write('earlier','same',3.5,220,None,43)],2,[57])

    def test_cli_single_snapshot(self):
        short = dict(windowDurationMins=300, usedPercent=12)
        week = dict(windowDurationMins=10080, usedPercent=44, resetsAt=1800000000)
        def read(a, b, key='private-A', plan='pro', limit='codex'):
            return u.cli_quota(dict(accountId=key, rateLimits=dict(
                limitId=limit, planType=plan, primary=a, secondary=b),
                rateLimitsByLimitId={'codex': dict(primary=short, secondary=week)}), 123)
        full = read(short, week)
        self.assertEqual(full, read(week, short))
        self.assertEqual(full['short'],dict(left=88,reset=None))
        self.assertEqual(full['week'],dict(left=56,reset=1800000000))
        self.assertEqual(full['codexPlan'],'Pro')
        for slot in (0,1):
            for window, name, absent in [(short,'short','week'),(week,'week','short')]:
                args = [None,None]
                args[slot] = window
                value = read(*args)
                self.assertEqual(value[name],full[name])
                self.assertNotIn(absent,value)
        self.assertIsNone(read(short,week,key=' '))
        self.assertIsNone(read(short,week,limit='other'))
        self.assertIsNone(read(short,dict(short,usedPercent=89)))
        self.assertIsNone(read(None,dict(short,usedPercent=True)))
        self.assertIsNone(read(None,dict(short,windowDurationMins=60)))
        self.assertNotIn('codexPlan',read(short,None,plan='private'))
        # Switching and failure do not carry over a previous account or fill a missing window.
        logs = [dict(_hash=full['_hash'],week=full['week']),dict(accountUnverified=True,short=full['short'])]
        single = read(short,None)
        self.assertEqual(u.with_current_quota(logs,single),[single])
        self.assertEqual(u.with_current_quota(logs,None),logs)
        with patch.object(u,'HOME',self.root), patch.object(u,'STATE',self.state), \
                patch.object(u,'team_payload',return_value={}), patch.object(u,'current_codex') as cli:
            def refresh(value):
                cli.return_value = value
                result = u.local(read_cli=True)
                self.assertNotIn('private',json.dumps(result))
                self.assertNotIn('_hash',json.dumps(result))
                return result['codex']
            first, = refresh(read(short,None))
            second, = refresh(read(None,week,key='private-B',plan=None))
            self.assertNotEqual(first['generation'],second['generation'])
            self.assertNotIn('short',second)
            self.assertNotIn('codexPlan',second)
            self.assertEqual(refresh(None),[])
            self.assertEqual(refresh(read(short,None)),[first])
            self.assertEqual(cli.call_count,4)

    def test_cli_read_only_stdio(self):
        import sys
        binary = self.root/'codex'
        binary.write_text('#!'+sys.executable+' -I\n'+r'''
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
        def query(mode,timeout=3):
            return u.cli_read(dict(PATH=str(self.root),MODE=mode),timeout=timeout)
        self.assertEqual(query('ok')['short'],dict(left=88,reset=None))
        for mode in ('error','switch'):
            with self.assertRaises(ValueError):
                query(mode)
        with self.assertRaises(TimeoutError):
            query('hang',timeout=.2)

    def test_duplicate(self):
        now = dt.datetime.now()
        self.assertIsNone(u.scan(self.root, now)[0]['month'])
        path = self.root/'.codex/sessions'
        path.mkdir(parents=True)
        info = dict(total_token_usage=dict(total_tokens=110),
                    last_token_usage=dict(total_tokens=110, input_tokens=100, cached_input_tokens=60, output_tokens=10))
        events = [dict(type='session_meta', payload=dict(id='session')),
                  dict(type='turn_context', payload=dict(model='gpt-6.3-astra')),
                  dict(type='event_msg', timestamp=now.astimezone().isoformat(),
                       payload=dict(type='token_count', info=info))]
        for name in ('a', 'b'):
            (path/(name+'.jsonl')).write_text('\n'.join(map(json.dumps, events + events[-1:])))
        self.assertAlmostEqual(u.scan(self.root, now)[0]['day'], 744/1e6)
        q = u.quota(dict(primary=dict(used_percent=80, window_minutes=10080)), 1)
        self.assertEqual(q['week']['left'], 20)
        self.assertNotIn('short', q)
        audit = u.Counter()
        result = u.scan(self.root, now, audit)
        self.assertEqual(audit['codex_before_events'], 4)
        self.assertEqual(audit['codex_events'], 1)
        self.assertAlmostEqual(audit['codex_before_usd'], 4*audit['codex_usd'])
        self.assertEqual(result, u.scan(self.root, now))

    def test_claude_repeat(self):
        now = dt.datetime.now()
        path = self.root/'.claude/projects'
        path.mkdir(parents=True)
        data = dict(type='assistant', timestamp=now.astimezone().isoformat(),
                    message=dict(model='claude-opus-5-5', id='x', usage=dict(
                        input_tokens=100, output_tokens=10, cache_read_input_tokens=20,
                        cache_creation_input_tokens=0)))
        file = path/'sample.jsonl'
        file.write_text(json.dumps(data))
        baseline = u.scan(self.root, now)
        file.write_text((json.dumps(data)+'\n')*3)
        audit = u.Counter()
        self.assertEqual(baseline, u.scan(self.root, now, audit))
        self.assertEqual(audit['claude_before_events'], 3)
        self.assertEqual(audit['claude_events'], 1)
        self.assertAlmostEqual(audit['claude_before_usd'], 3*audit['claude_usd'])

    def test_offline(self):
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                patch.object(u.subprocess, 'run', side_effect=OSError):
            result = u.local()
            self.assertEqual(result['rows'], [])
            self.assertEqual(result['sessions'], [])
            self.assertIsNone(result['local']['day'])
        # Enrolled legacy 6-slot state preserves fixed 7-slot shape when offline
        u.team({'claude': dict(accounts=self.accounts)}, self.root/'aliases.json')
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                patch.object(u.subprocess, 'run', side_effect=OSError):
            legacy_offline = u.local()
            self.assertEqual(legacy_offline['rows'], [None]*7)

    def session(self, name, timestamps):
        folder = self.root/'.codex/sessions'
        folder.mkdir(parents=True, exist_ok=True)
        info = dict(total_token_usage=dict(total_tokens=110), last_token_usage=dict(
            total_tokens=110, input_tokens=100, cached_input_tokens=60, output_tokens=10))
        events = [dict(type='session_meta', payload=dict(id=name)),
                  dict(type='turn_context', payload=dict(model='gpt-6.3-astra'))]
        events += [dict(type='event_msg', timestamp=t.astimezone().isoformat(),
                        payload=dict(type='token_count', info=info)) for t in timestamps]
        file = folder/(name+'.jsonl')
        file.write_text('\n'.join(map(json.dumps, events)))
        return file

    def test_linked_baseline_across_graph_boundary(self):
        now = dt.datetime(2026, 12, 20, 12)
        def write(name, session, creator, when, total):
            path = self.session(name, [when])
            events = list(map(json.loads, path.read_text().splitlines()))
            events[0]['payload'] = dict(id=session, creator_account_id=creator)
            payload = events[-1]['payload']
            payload['info']['total_token_usage']['total_tokens'] = total
            if creator == 'linked':
                payload['usage_source'] = 'teamai'
            if creator is not None:
                payload['rate_limits'] = dict(limit_id='codex', account_id=creator,
                                              primary=dict(window_minutes=300, used_percent=12))
            path.write_text('\n'.join(map(json.dumps, events)))
            return path
        direct = write('direct', 'independent', 'local', now-dt.timedelta(seconds=1), 110)
        for days in (0, 83, 84, 85):
            prior = write('prior', 'shared', 'linked', now-dt.timedelta(days=days), 110)
            for total in (110, 111, 220):
                current = write('new', 'shared', None, now, total)
                for order in ([prior, current], [current, prior]):
                    for include_direct in (False, True):
                        files = order + ([direct] if include_direct else [])
                        with self.subTest(days=days, total=total, first=order[0].name, direct=include_direct), patch.object(
                                Path, 'rglob', lambda p, _: files if p.name == 'sessions' else []):
                            cost, rows = u.scan(self.root, now)
                            count = int(total == 220) + int(include_direct)
                            self.assertEqual(cost['daily'], {now.date().isoformat(): 110*count} if count else {})
                            self.assertEqual(cost['day'], .000744*count if count else None)
                            self.assertEqual(cost['month'], cost['day'])
                            self.assertEqual([r['_hash'] for r in rows], [u.digest('local')] if include_direct else [])

    def test_month_repeat(self):
        now = dt.datetime(2026, 12, 20, 12)
        self.session('a', [dt.datetime(2026, 11, 30, 23), now])
        cost = u.scan(self.root, now)[0]
        self.assertIsNone(cost['month'])
        self.assertIsNone(cost['day'])

    def test_bridge(self):
        now = dt.datetime(2026, 12, 20, 12)
        a = self.session('a', [now-dt.timedelta(seconds=5), now])
        b = self.session('b', [now])
        for order in ([a,b], [b,a]):
            with patch.object(Path, 'rglob', lambda p, _: order if p.name == 'sessions' else []):
                self.assertAlmostEqual(u.scan(self.root, now)[0]['day'], .000744)

    def both_orders(self, now, a, b, expected):
        for order in ([a, b], [b, a]):
            with self.subTest(first=order[0].name), patch.object(
                    Path, 'rglob', lambda p, _: order if p.name == 'sessions' else []):
                cost = u.scan(self.root, now)[0]
                self.assertEqual(cost['month'], expected)
                self.assertEqual(cost['day'], expected)

    def test_separate_month_files(self):
        import os
        now = dt.datetime(2026, 12, 20, 12)
        last = dt.datetime(2026, 11, 30, 23)
        old = self.session('a', [last]).rename(self.root/'old.jsonl')
        os.utime(old, (last.timestamp(), last.timestamp()))
        new = self.session('a', [now])
        self.both_orders(now, old, new, None)
        # Only the extra 110 tokens can be priced, even without a replay.
        lines = new.read_text().splitlines()
        event = json.loads(lines[-1])
        event['payload']['info']['total_token_usage']['total_tokens'] = 220
        new.write_text('\n'.join(lines[:-1]+[json.dumps(event)]))
        self.both_orders(now, old, new, .000744)
        event['payload']['info']['total_token_usage']['total_tokens'] = 111
        new.write_text('\n'.join(lines[:-1]+[json.dumps(event)]))
        self.both_orders(now, old, new, None)

    def test_priced_replica(self):
        now = dt.datetime(2026, 12, 20, 12)
        a, b = self.session('a', [now]), self.session('b', [now])
        b.write_text('\n'.join(line for line in b.read_text().splitlines() if 'turn_context' not in line))
        self.both_orders(now, a, b, .000744)

    def test_replica_boundaries(self):
        from itertools import permutations, product
        now = dt.datetime(2026, 12, 20, 12)
        path = self.root/'.codex/sessions'
        path.mkdir(parents=True)
        def write(name, session, time, total, missing):
            info = dict(total_token_usage=dict(total_tokens=total))
            if missing != 'absent':
                info['last_token_usage'] = None if missing == 'null' else dict(
                    total_tokens=110, input_tokens=100, cached_input_tokens=60, output_tokens=10)
            rows = [dict(type='session_meta', payload=dict(id=session))]
            if missing != 'model':
                rows.append(dict(type='turn_context', payload=dict(model='gpt-6.3-astra')))
            rows.append(dict(type='event_msg', timestamp=time.astimezone().isoformat(),
                             payload=dict(type='token_count', info=info)))
            file = path/name
            file.write_text('\n'.join(map(json.dumps, rows)))
            return file
        for date, total, prior, missing, copies in product(
                [dt.datetime(2026,11,30,23), now-dt.timedelta(days=1)],
                [110,111,220], ['null','absent','model','full'], ['full','null','absent','model'], range(3)):
            files = [write('prior', 'a', date, 110, prior), write('new', 'a', now, total, missing)]
            files.extend(write('copy'+str(i), str(i), now, total, 'full') for i in range(copies))
            actual = total == 220 and (copies or missing == 'full')
            expected_day = .000744 if actual else None
            expected_month = (int(bool(actual)) + int(date.month == now.month and prior == 'full')) * .000744
            for order in permutations(files):
                with self.subTest(date=date, total=total, prior=prior, missing=missing, copies=copies,
                                  order=[p.name for p in order]), patch.object(
                        Path, 'rglob', lambda p, _: order if p.name == 'sessions' else []):
                    cost = u.scan(self.root, now)[0]
                    self.assertEqual((cost['day'], cost['month']), (expected_day, expected_month or None))

    def test_codex_slot_stability(self):
        path = self.root/'slots'
        def slots(keys):
            rows = u.codex_slots([dict(_hash=u.digest(k)) for k in keys], path)
            self.assertNotIn('_hash', json.dumps(rows))
            return [row['slot'] for row in rows]
        self.assertEqual(slots(['b']), [0])
        self.assertEqual(slots(['a', 'b']), [0, 1])
        self.assertEqual(slots(['a']), [1])
        self.assertEqual(slots(['b']), [0])

    def test_mask_lookup(self):
        aliases = self.root/'aliases.json'
        for i, a in enumerate(self.accounts):
            a['id'] = str(i+1)*73
        providers = {'claude': dict(accounts=self.accounts)}
        bindings = {}
        rows = u.team(providers, aliases, bindings)
        for i, a in enumerate(self.accounts):
            a['label'] = f'xx••••{i}@xx••••.xx' + (' (Team)' if i != 5 else '')
        self.accounts.reverse()
        # Same identifier in two providers must not confer a Codex slot.
        codex = dict(id=self.accounts[0]['id'], label='zz•z@xy•••.xxx')
        providers.update(codex=dict(accounts=[codex]), gemini=dict(accounts=[codex]))
        local = u.codex_slots([dict(_hash=u.digest('unrelated'))], self.root/'codex-slots.json', bindings)
        u.bind_rows(rows, local, bindings, self.root/'display-codes.json')
        key = '7:' + local[0]['generation']
        original = {p: p.read_bytes() for p in self.root.iterdir()}
        masks = u.masked_slots(providers, self.root)
        self.assertEqual(masks, {str(i)+':'+rows[i]['generation']: f'xx••••{i}@xx••••.xx' for i in range(6)})
        self.assertEqual(original, {p: p.read_bytes() for p in self.root.iterdir()})
        codex['id'] = 'unrelated'
        self.assertNotIn(key, u.masked_slots(providers, self.root))
        self.assertNotIn('6', u.masked_slots(providers, self.root))
        self.accounts[0]['id'] = self.accounts[1]['id']
        self.accounts[2]['label'] = self.accounts[3]['label']
        self.accounts[4]['plan'] = 'unexpected'
        self.accounts[5]['id'] = 'z'*73
        self.assertEqual(u.masked_slots(providers, self.root), {})
        providers['codex']['accounts'].append(codex)
        self.assertEqual(u.masked_slots(providers, self.root), {})

    def test_invalid_masks(self):
        providers = {'claude': dict(accounts=self.accounts)}
        bindings = {}
        rows = u.team(providers, self.root/'aliases.json', bindings)
        u.bind_rows(rows, [], bindings, self.root/'display-codes.json')
        for label in ('demo@example.invalid', 'xx•x@example.invalid', 'raw@xx•••.xx',
                      'xx•x@xx•••.xx\n', 'xx•x@xx•••.xx (extra)', 'xx•x@xx•••.xx raw',
                      'xx•x@xx•••.xx\u202e', None, 4):
            self.accounts[0]['label'] = label
            self.assertFalse(u.masked_slots(providers, self.root))
        self.accounts[0]['label'] = 'xx•x@xx•••.xx (Team)'
        (self.root/'aliases.check').write_text('broken')
        self.assertFalse(u.masked_slots(providers, self.root))

    def test_partial_requires_explicit_pipe(self):
        from io import BytesIO
        from types import SimpleNamespace
        import stat
        with patch.object(u, 'STATE', self.root), patch.object(u, 'HOME', self.root), \
                patch.object(u.subprocess, 'run') as run:
            run.return_value.stdout = b'{}'
            result = u.local()
            self.assertEqual(run.call_args.args[0][-2:], ['--redact', 'full'])
            self.assertEqual(set(result), {'rows', 'local', 'codex', 'sessions'})
            with patch.object(u.os, 'fstat', return_value=SimpleNamespace(st_mode=stat.S_IFREG)):
                u.send_masks()
                self.assertEqual(run.call_count, 1)
            with patch.object(u.os, 'fstat', return_value=SimpleNamespace(st_mode=stat.S_IFIFO)), \
                    patch.object(u.sys, 'stdin', SimpleNamespace(buffer=BytesIO(b'display\n'))), \
                    patch.object(u.sys, 'stdout', SimpleNamespace(buffer=BytesIO())) as out:
                u.send_masks()
                self.assertEqual(run.call_args.args[0], ['teamai','usage','--json','--redact','partial'])
                self.assertEqual(out.buffer.getvalue(), b'{}')

    def test_display_subprocess(self):
        import os
        import subprocess
        import sys
        binary = self.root/'.local/share/mise/installs/node/test/bin/teamai'
        binary.parent.mkdir(parents=True)
        state = self.root/'Library/Application Support/UsageBoard'
        payload = {'claude': dict(accounts=self.accounts)}
        bindings = {}
        rows = u.team(payload, state/'aliases.json', bindings)
        u.bind_rows(rows, [], bindings, state/'display-codes.json')
        self.accounts[2]['label'] = 'xy•••y@xy•••.xyz (Team)'
        binary.write_text('#!/bin/sh\n[ "$*" = "usage --json --redact partial" ] || exit 1\n'
                          + "echo '" + json.dumps(dict(providers=payload), ensure_ascii=False) + "'\n")
        binary.chmod(0o700)
        original = {p: p.read_bytes() for p in state.iterdir()}
        result = subprocess.run([sys.executable, '-I', u.__file__, 'display'], input=b'display\n',
                                capture_output=True, env=dict(HOME=str(self.root), PATH='/usr/bin:/bin'),
                                timeout=10, check=True)
        self.assertEqual(result.stderr, b'')
        self.assertEqual(json.loads(result.stdout), {'2:'+rows[2]['generation']: 'xy•••y@xy•••.xyz'})
        self.assertEqual(original, {p: p.read_bytes() for p in state.iterdir()})

    def test_generation_change(self):
        import re
        path = self.root/'codex-slots.json'
        registry = self.root/'display-codes.json'
        def read(keys):
            bindings = {6: 'gemini:models'}
            rows = u.team({'claude': dict(accounts=self.accounts)}, self.root/'aliases.json', bindings)
            rows[6] = {}
            codex = u.codex_slots([dict(_hash=u.digest(k)) for k in keys], path, bindings)
            u.bind_rows(rows, codex, bindings, registry)
            result = rows+codex
            self.assertEqual(len(set(r['code'] for r in result)), len(result))
            for r in result:
                self.assertRegex(r['code'], r'^(?=.*[A-Z])(?=.*[0-9])[A-Z0-9]{6}$')
            return result
        original = read(['a'])
        self.accounts.reverse()
        self.assertEqual(original, read(['a']))
        path.unlink()
        current = read(['b'])
        self.assertEqual(original[7]['slot'], current[7]['slot'])
        self.assertNotEqual(original[7]['code'], current[7]['code'])
        partial = dict(codex=dict(accounts=[dict(id='b', label='xy••x@xy••.xx')]))
        masks = u.masked_slots(partial, self.root)
        self.assertNotIn('7:'+original[7]['generation'], masks)
        self.assertNotIn('7:'+current[7]['generation'], masks)
        self.assertEqual(read(['a','b'])[8]['code'], original[7]['code'])

    def test_daily_counts(self):
        import os
        zone = dt.timezone(dt.timedelta(hours=9))
        now = dt.datetime(2026, 12, 20, 0, 10, tzinfo=zone)
        path = self.root/'.claude/projects'
        path.mkdir(parents=True)
        def event(key, when, n):
            return json.dumps(dict(type='assistant', timestamp=when.astimezone(dt.timezone.utc).isoformat(),
                message=dict(id=key, model='unknown', usage=dict(input_tokens=n, output_tokens=n,
                    cache_creation_input_tokens=n, cache_read_input_tokens=n))))
        data = [event('x', now, 3), event('x', now, 3), event('zero', now-dt.timedelta(minutes=11), 0),
                event('first',now-dt.timedelta(days=83),1), event('past',now-dt.timedelta(days=84),2)]
        (path/'test.jsonl').write_text('\n'.join(data))
        self.session('a',[now,now])
        self.session('b',[now])
        costs = u.scan(self.root,now)[0]
        self.assertEqual(costs['daily'], {'2026-12-20':122,'2026-12-19':0,'2026-09-28':4})
        self.assertEqual(costs['day'], .000744)
        self.assertEqual(costs['month'], .000744)

    def test_conflicting_cache(self):
        now = dt.datetime.now()
        a = self.session('a', [now])
        b = self.session('b', [now])
        b.write_text(b.read_text().replace('"cached_input_tokens": 60','"cached_input_tokens": 50'))
        for files in ([a,b],[b,a]):
            with patch.object(Path, 'rglob', lambda p, _: files if p.name == 'sessions' else []):
                cost = u.scan(self.root, now)[0]
                self.assertIsNone(cost['day'])
                self.assertEqual(cost['daily'], {now.date().isoformat(): 110})

    def test_registry_allowlist(self):
        path = self.root/'registry'
        u.atomic(path, dict(x=dict(code='ABC123', generation='a'*32, private='hidden', week=9)))
        rows = [{}]
        u.bind_rows(rows, [], {0:'x'}, path)
        self.assertEqual(set(rows[0]), {'code', 'generation'})

    def test_returning_alias_collision(self):
        registry = self.root/'display-codes.json'
        rows = [{},{}]
        u.bind_rows(rows, [], {0:'a',1:'b'}, registry)
        original = dict(rows[1])
        u.atomic(self.root/'Menu/names.json', dict(labels=[original['code']]))
        u.bind_rows(rows, [], {0:'a'}, registry)
        u.bind_rows(rows, [], {0:'a',1:'b'}, registry)
        self.assertNotEqual(rows[1]['code'], original['code'])
        self.assertEqual(rows[1]['generation'], original['generation'])
        self.assertNotEqual(rows[1]['code'], rows[0]['code'])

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

    def test_standalone_claude_oauth_and_fallbacks(self):
        # 1. File-based credentials + mocked API response (no TeamAI, zero empty 6-slot rows)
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
                patch.object(u, 'team_payload', return_value={}), \
                patch.object(u, 'current_codex', return_value=None), \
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

        # 2. Expired token must be skipped without calling API
        cred_payload['claudeAiOauth']['expiresAt'] = int((dt.datetime.now().timestamp() - 60) * 1000)
        (claude_dir / '.credentials.json').write_text(json.dumps(cred_payload))
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                patch.object(u, 'team_payload', return_value={}), \
                patch.object(u, 'current_codex', return_value=None), \
                patch.object(u, 'fetch_claude_oauth_usage') as fetch, \
                patch.object(u.subprocess, 'run', side_effect=OSError):
            expired_summary = u.local(read_cli=True)
            fetch.assert_not_called()
        self.assertEqual(expired_summary['rows'], [])

        # 3. Keychain timeout records backoff and falls back safely without raising
        (claude_dir / '.credentials.json').unlink()
        state_kc = self.root / 'kc-state'
        with patch.object(u.sys, 'platform', 'darwin'), \
                patch.object(u.subprocess, 'run', side_effect=u.subprocess.TimeoutExpired(['security'], 2)) as run:
            self.assertIsNone(u.read_claude_oauth_credentials(home=self.root, state_dir=state_kc, now=1000.0))
            self.assertEqual(run.call_count, 1)
            self.assertTrue((state_kc / '.claude-keychain-backoff').exists())
            # Subsequent call during backoff must skip subprocess entirely
            self.assertIsNone(u.read_claude_oauth_credentials(home=self.root, state_dir=state_kc, now=1500.0))
            self.assertEqual(run.call_count, 1)

        # 4. Offline / API failure returns empty rows safely
        cred_payload['claudeAiOauth']['expiresAt'] = future_ms
        (claude_dir / '.credentials.json').write_text(json.dumps(cred_payload))
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', self.root), \
                patch.object(u, 'team_payload', return_value={}), \
                patch.object(u, 'current_codex', return_value=None), \
                patch.object(u, 'fetch_claude_oauth_usage', return_value=None):
            offline_oauth = u.local(read_cli=True)
        self.assertEqual(offline_oauth['rows'], [])

    def test_dynamic_teamai_multi_account_and_no_oauth_duplicate(self):
        def make_accounts(n):
            return [
                dict(id=f'acct-{i:02d}-' + ('x' * 65), label=f'account #{i}',
                     plan='default_claude_max_20x' if i == n else 'default_claude_pro',
                     measuredAt='2026-12-21T01:00:00Z',
                     windows={'5h': dict(usage=i / 20.0, resetsAt='2026-12-21T06:00:00Z'),
                              '7d': dict(usage=i / 10.0, resetsAt='2026-12-27T00:00:00Z')})
                for i in range(1, n + 1)
            ]
        # Test 2, 6 (non-legacy), and 8 TeamAI Claude accounts + Gemini + Codex CLI
        for count in (2, 6, 8):
            sub_state = self.root / f'dyn-state-{count}'
            payload = dict(
                providers=dict(claude=dict(accounts=make_accounts(count))),
                gemini=dict(measuredAt='2026-12-21T01:00:00Z', groups=[
                    dict(name='Gemini Models', windows={'5h': dict(usage=0.2, resetsAt=None), 'weekly': dict(usage=0.5, resetsAt=None)})
                ]),
            )
            codex_cli = dict(at=1797800000.0, _hash=u.digest('codex-owner'), cliSnapshot=True,
                             codexPlan='Pro', week=dict(left=0.0, reset=1798332363))
            with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', sub_state), \
                    patch.object(u, 'team_payload', return_value=payload), \
                    patch.object(u, 'current_codex', return_value=dict(codex_cli)), \
                    patch.object(u, 'current_claude_oauth') as oauth:
                summary = u.local(read_cli=True)
                # TeamAI already returned Claude accounts -> OAuth must NOT create a duplicate!
                oauth.assert_not_called()
            self.assertEqual(len(summary['rows']), count + 1)
            claude_rows = [r for r in summary['rows'] if r['service'] == 'Claude']
            gemini_rows = [r for r in summary['rows'] if r['service'] == 'Gemini']
            self.assertEqual(len(claude_rows), count)
            self.assertEqual(len(gemini_rows), 1)
            self.assertEqual(len(summary['codex']), 1)
            all_rows = summary['rows'] + summary['codex']
            self.assertEqual(len({r['code'] for r in all_rows}), len(all_rows))
            self.assertEqual(len({r['generation'] for r in all_rows}), len(all_rows))
            self.assertNotIn('_hash', json.dumps(summary))

        # Legacy 6-slot mapping compatibility preserved when aliases.json exists
        legacy_state = self.root / 'legacy-state'
        legacy_payload = dict(providers=dict(claude=dict(accounts=self.accounts)))
        with patch.object(u, 'HOME', self.root), patch.object(u, 'STATE', legacy_state), \
                patch.object(u, 'team_payload', return_value=legacy_payload):
            legacy = u.local()
        self.assertEqual(len(legacy['rows']), 7)
        self.assertEqual([r['fixedSlot'] for r in legacy['rows'][:6]], [0, 1, 2, 3, 4, 5])
        self.assertEqual([r['claudeTier'] for r in legacy['rows'][:6]], ['Team'] * 5 + ['Max'])

    def test_sessions_privacy_dedup_and_determinism(self):
        # 1. Privacy boundary sanitizer tests (parity with Beta/Collector.swift SessionSanitizer)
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

        # 2. Full scan: Claude + Codex dedup across sessions & archived_sessions + 30d window + deterministic model tie-break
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
        # Duplicate Codex session in BOTH sessions and archived_sessions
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
        # Codex deduped once across sessions + archived_sessions
        self.assertEqual(codex_s['projectName'], 'backend-api')
        self.assertEqual(codex_s['tokens'], 1100)
        self.assertEqual(codex_s['calls'], 1)
        self.assertEqual(codex_s['model'], 'Astra 6.3')
        # Claude deterministic tie-break on identical timestamp picks "Opus 5.5" < "Sonnet 5.5"
        self.assertEqual(claude_s['projectName'], 'web-portal')
        self.assertEqual(claude_s['tokens'], 2000)
        self.assertEqual(claude_s['calls'], 2)
        self.assertEqual(claude_s['model'], 'Opus 5.5')

    def test_keychain_deny_backoff_and_oauth_edge_cases(self):
        import http.client
        from types import SimpleNamespace

        # 1. Keychain Deny (probe=0, secret=128) writes 0o600 backoff and skips retries during cooldown
        state_deny = self.root / 'deny-state'
        responses = [SimpleNamespace(returncode=0, stdout=b''), SimpleNamespace(returncode=128, stdout=b'')]
        with patch.object(u.sys, 'platform', 'darwin'), \
                patch.object(u.subprocess, 'run', side_effect=responses) as run:
            self.assertIsNone(u.read_claude_oauth_credentials(home=self.root, state_dir=state_deny, now=2000.0))
            self.assertEqual(run.call_count, 2)
            backoff = state_deny / '.claude-keychain-backoff'
            self.assertTrue(backoff.exists())
            self.assertEqual(backoff.stat().st_mode & 0o777, 0o600)
            # During backoff window, subprocess.run must not be called at all
            self.assertIsNone(u.read_claude_oauth_credentials(home=self.root, state_dir=state_deny, now=2500.0))
            self.assertEqual(run.call_count, 2)

        # 2. epoch() parses 1-, 2-, 5-, and 9-digit fractional ISO 8601 timestamps on Python 3.9
        base_epoch = u.epoch('2026-12-21T12:00:00+00:00')
        self.assertIsNotNone(base_epoch)
        self.assertAlmostEqual(u.epoch('2026-12-21T12:00:00.5Z'), base_epoch + 0.5, places=6)
        self.assertAlmostEqual(u.epoch('2026-12-21T12:00:00.12+00:00'), base_epoch + 0.12, places=6)
        self.assertAlmostEqual(u.epoch('2026-12-21T12:00:00.12345+00:00'), base_epoch + 0.12345, places=6)
        self.assertAlmostEqual(u.epoch('2026-12-21T12:00:00.123456789+00:00'), base_epoch + 0.123456, places=6)
        self.assertIsNone(u.epoch('2026-12-21T12:00:00.1234567890+00:00'))
        parsed = u.parse_claude_oauth_usage(
            dict(five_hour=dict(utilization=10.0, resets_at='2026-12-21T12:00:00.12345+00:00')),
            at=1000.0, account_hash='h' * 64)
        self.assertAlmostEqual(parsed['short']['reset'], base_epoch + 0.12345, places=6)

        # 3. _extract_claude_oauth rejects NaN / inf / -inf expiresAt
        for bad_exp in (float('nan'), float('inf'), float('-inf')):
            raw = dict(claudeAiOauth=dict(accessToken='tok-valid', expiresAt=bad_exp))
            self.assertIsNone(u._extract_claude_oauth(raw, now=1000.0))

        # 4. fetch_claude_oauth_usage safely catches http.client.HTTPException
        for exc in (http.client.RemoteDisconnected('closed'), http.client.IncompleteRead(b'partial')):
            with patch.object(u.urllib.request, 'urlopen', side_effect=exc):
                self.assertIsNone(u.fetch_claude_oauth_usage('tok-valid'))
