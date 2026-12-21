"""Local-only counters. Never serialize source records or exception details."""
from collections import Counter
import datetime as dt
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import select
import time
import string
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

HOME = Path.home()
STATE = HOME / 'Library/Application Support/UsageBoard'


def atomic(path, value):
    data = json.dumps(value, allow_nan=False).encode()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def epoch(s):
    if isinstance(s, str):
        norm = s.replace('Z', '+00:00')
        match = re.fullmatch(r'(.+T\d\d:\d\d:\d\d)\.(\d+)([+-]\d\d:\d\d)', norm)
        if match:
            base, digits, zone = match.groups()
            if len(digits) > 9:
                return None
            norm = base + '.' + digits.ljust(6, '0')[:6] + zone
        try:
            t = dt.datetime.fromisoformat(norm)
            if t.tzinfo:
                return t.timestamp()
        except (ValueError, OverflowError):
            pass


def number(x, limit):
    return type(x) in (int, float) and 0 <= x <= limit


def window(used, reset):
    if number(used, 100):
        return dict(left=round(100-used, 9), reset=reset if number(reset, 4102444800) else None)


def team_window(windows, key):
    w = windows.get(key)
    if isinstance(w, dict) and number(w.get('usage'), 1):
        return window(100*w['usage'], epoch(w.get('resetsAt')))


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def aliases(ids, path):
    # A separate marker prevents automatic enrollment after mapping loss.
    marker = path.with_suffix('.check')
    enrolled = path.with_suffix('.enrolled')
    if not path.exists() and not marker.exists():
        if enrolled.exists():
            return {}
        if sorted(ids.values()) != list(range(1, 7)):
            return {}
        marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with marker.open('x') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(digest(json.dumps(ids, sort_keys=True)))
        atomic(path, ids)
    mapping = json.loads(path.read_bytes())
    if digest(json.dumps(mapping, sort_keys=True)) == marker.read_text():
        if not enrolled.exists():
            atomic(enrolled, True)
        return mapping
    return {}


def team(providers, path, bindings=None):
    rows = [None]*7
    try:
        accounts = providers['claude']['accounts']
        pairs = [(digest(a['id']), a) for a in accounts
                 if isinstance(a.get('id'), str) and len(a['id']) == 73]
        labels = {'account #'+str(i): i for i in range(1, 7)}
        plans = {i: 'default_claude_max_'+('20x' if i == 6 else '5x') for i in range(1, 7)}
        initial = {k: labels[a['label']] for k, a in pairs if a.get('label') in labels
                   and a.get('plan') == plans[labels[a['label']]]}
        mapping = aliases(initial if len(accounts) == 6 else {}, path)
        for k, a in pairs:
            i = mapping.get(k)
            if (not i or sum(h == k for h, _ in pairs) != 1 or a.get('plan') != plans[i]
                    or a.get('measureError') or a.get('error') or a.get('enabled') is False):
                continue
            w = a.get('windows') or {}
            if isinstance(w, dict):
                if bindings is not None:
                    bindings[i-1] = 'claude:' + k
                # Only this owner's enrolled Claude mapping has a confirmed tier.
                rows[i-1] = dict(at=epoch(a.get('measuredAt')), claudeTier=(
                                     'Max' if a['plan'] == 'default_claude_max_20x' else 'Team'),
                                 short=team_window(w, '5h'),
                                 week=team_window(w, '7d'))
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        pass
    try:
        g = providers['gemini']
        w, = [a['windows'] for a in g['groups'] if a.get('name') == 'Gemini Models']
        if not g.get('measureError'):
            rows[6] = dict(at=epoch(g.get('measuredAt')), short=team_window(w, '5h'),
                           week=team_window(w, 'weekly'))
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return rows


def claude_plan_fields(plan=None, sub=None):
    """Allowlisted Claude plan/tier metadata only. Never expose raw strings."""
    fields = {}
    sub_norm = sub.strip().lower() if isinstance(sub, str) else ''
    plan_norm = plan.strip().lower() if isinstance(plan, str) else ''
    plan_map = {'free': 'Free', 'pro': 'Pro', 'max': 'Max', 'team': 'Team', 'enterprise': 'Enterprise'}
    if plan_norm == 'default_claude_max_20x':
        fields['claudeTier'] = 'Max'
    elif plan_norm == 'default_claude_max_5x':
        fields['claudeTier'] = 'Team' if sub_norm == 'team' else 'Max5x'
    if sub_norm in plan_map:
        fields['claudePlan'] = plan_map[sub_norm]
    elif plan_norm in plan_map:
        fields['claudePlan'] = plan_map[plan_norm]
    elif plan_norm.startswith('default_claude_'):
        suffix = plan_norm[len('default_claude_'):].split('_', 1)[0]
        if suffix in plan_map:
            fields['claudePlan'] = plan_map[suffix]
    return fields


def claude_slots(rows, path):
    if not rows:
        return []
    slots = json.loads(path.read_bytes()) if path.exists() else {}
    if (not isinstance(slots, dict) or any(type(i) is not int for i in slots.values())
            or sorted(slots.values()) != list(range(len(slots)))):
        raise ValueError()
    initial = len(slots)
    for row in rows:
        key = row['_hash']
        row['_slot'] = slots.setdefault(key, len(slots))
    if initial != len(slots):
        atomic(path, slots)
    ordered = sorted(rows, key=lambda row: row['_slot'])
    for row in ordered:
        row.pop('_slot', None)
    return ordered


def _legacy_initial_match(accounts):
    if not isinstance(accounts, list) or len(accounts) != 6:
        return False
    labels = {'account #' + str(i): i for i in range(1, 7)}
    plans = {i: 'default_claude_max_' + ('20x' if i == 6 else '5x') for i in range(1, 7)}
    seen = set()
    for a in accounts:
        if not isinstance(a, dict):
            return False
        aid = a.get('id')
        label = a.get('label')
        if not isinstance(aid, str) or len(aid) != 73 or label not in labels:
            return False
        slot = labels[label]
        if a.get('plan') != plans[slot] or slot in seen:
            return False
        seen.add(slot)
    return len(seen) == 6


def dynamic_team(providers, state_dir, bindings):
    """Support both legacy 6-slot enrollment and dynamic N-account TeamAI."""
    aliases_path = state_dir / 'aliases.json'
    marker_path = aliases_path.with_suffix('.check')
    enrolled_path = aliases_path.with_suffix('.enrolled')
    legacy_present = aliases_path.exists() or marker_path.exists() or enrolled_path.exists()
    accounts = (providers.get('claude') or {}).get('accounts')
    if not isinstance(accounts, list):
        accounts = []
    use_legacy = legacy_present or _legacy_initial_match(accounts)
    seen_hashes = set()
    legacy_mapping = {}

    if use_legacy:
        rows = team(providers, aliases_path, bindings)
        if aliases_path.exists() and marker_path.exists():
            try:
                loaded = json.loads(aliases_path.read_bytes())
                if digest(json.dumps(loaded, sort_keys=True)) == marker_path.read_text():
                    legacy_mapping = loaded
            except (OSError, ValueError, TypeError):
                legacy_mapping = {}
        for i in range(6):
            if rows[i] is not None:
                rows[i]['service'] = 'Claude'
                rows[i]['fixedSlot'] = i
                if i in bindings and bindings[i].startswith('claude:'):
                    seen_hashes.add(bindings[i].split(':', 1)[1])
        if rows[6] is not None:
            rows[6]['service'] = 'Gemini'
            bindings[6] = 'gemini:models'
        if legacy_mapping:
            id_counts = Counter(a.get('id') for a in accounts if isinstance(a.get('id'), str))
            extras = []
            for a in accounts:
                aid = a.get('id')
                if (not isinstance(aid, str) or not aid.strip() or aid != aid.strip()
                        or id_counts[aid] != 1 or a.get('enabled') is False
                        or a.get('error') or a.get('measureError')):
                    continue
                k = digest(aid)
                if k in legacy_mapping or k in seen_hashes:
                    continue
                w = a.get('windows') or {}
                if not isinstance(w, dict):
                    continue
                row = dict(at=epoch(a.get('measuredAt')), service='Claude', _hash=k,
                           short=team_window(w, '5h'), week=team_window(w, '7d'))
                row.update(claude_plan_fields(a.get('plan')))
                extras.append(row)
            if extras:
                try:
                    ordered = claude_slots(extras, state_dir / 'claude-slots.json')
                except (OSError, ValueError, TypeError):
                    ordered = extras
                for row in ordered:
                    k = row.pop('_hash')
                    idx = len(rows)
                    rows.append(row)
                    bindings[idx] = 'claude:' + k
                    seen_hashes.add(k)
        return rows, seen_hashes, legacy_mapping

    # General dynamic mode (0, 1, 2, 6, 8, ... TeamAI accounts, no empty padding).
    claude_rows = []
    id_counts = Counter(a.get('id') for a in accounts if isinstance(a.get('id'), str))
    for a in accounts:
        if not isinstance(a, dict):
            continue
        aid = a.get('id')
        if (not isinstance(aid, str) or not aid.strip() or aid != aid.strip()
                or id_counts[aid] != 1 or a.get('enabled') is False
                or a.get('error') or a.get('measureError')):
            continue
        w = a.get('windows') or {}
        if not isinstance(w, dict):
            continue
        k = digest(aid)
        row = dict(at=epoch(a.get('measuredAt')), service='Claude', _hash=k,
                   short=team_window(w, '5h'), week=team_window(w, '7d'))
        row.update(claude_plan_fields(a.get('plan')))
        claude_rows.append(row)
    if claude_rows:
        try:
            claude_rows = claude_slots(claude_rows, state_dir / 'claude-slots.json')
        except (OSError, ValueError, TypeError):
            pass
    rows = []
    for row in claude_rows:
        k = row.pop('_hash')
        idx = len(rows)
        rows.append(row)
        bindings[idx] = 'claude:' + k
        seen_hashes.add(k)
    try:
        g = providers.get('gemini')
        if isinstance(g, dict) and not g.get('measureError'):
            w, = [a['windows'] for a in g['groups'] if a.get('name') == 'Gemini Models']
            idx = len(rows)
            rows.append(dict(at=epoch(g.get('measuredAt')), service='Gemini',
                             short=team_window(w, '5h'), week=team_window(w, 'weekly')))
            bindings[idx] = 'gemini:models'
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return rows, seen_hashes, legacy_mapping


def _extract_claude_oauth(raw, now=None):
    """Parse local Claude Code OAuth credentials in memory. Never persist tokens."""
    if not isinstance(raw, dict):
        return None
    oauth = raw.get('claudeAiOauth')
    if not isinstance(oauth, dict):
        return None
    token = oauth.get('accessToken')
    if (not isinstance(token, str) or not token.strip() or token != token.strip()
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in token)):
        return None
    expires = oauth.get('expiresAt')
    if type(expires) in (int, float):
        if not math.isfinite(expires):
            return None
        exp_sec = expires / 1000.0 if expires > 1e12 else float(expires)
        current = time.time() if now is None else now
        if not math.isfinite(exp_sec) or exp_sec <= current:
            return None
    au = oauth.get('accountUuid')
    ou = oauth.get('organizationUuid')
    au_ok = isinstance(au, str) and bool(au.strip()) and au == au.strip()
    ou_ok = isinstance(ou, str) and bool(ou.strip()) and ou == ou.strip()
    if au_ok and ou_ok:
        account_hash = digest(au + ':' + ou)
    elif au_ok:
        account_hash = digest('claude-oauth:' + au)
    elif ou_ok:
        account_hash = digest('claude-oauth-org:' + ou)
    else:
        account_hash = digest('claude-oauth:local')
    plan_fields = claude_plan_fields(oauth.get('rateLimitTier'), oauth.get('subscriptionType'))
    return dict(token=token, hash=account_hash, plan_fields=plan_fields)


def _record_keychain_backoff(backoff_file, until):
    if backoff_file is None:
        return
    try:
        backoff_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(dir=backoff_file.parent, delete=False) as f:
            try:
                os.fchmod(f.fileno(), 0o600)
                f.write(str(until).encode())
                f.flush()
                os.fsync(f.fileno())
                os.replace(f.name, backoff_file)
            finally:
                Path(f.name).unlink(missing_ok=True)
    except OSError:
        pass


def read_claude_oauth_credentials(home=None, state_dir=None, now=None):
    """Read local Claude Code OAuth token safely without blocking or leaking secrets."""
    root = HOME if home is None else home
    cred_file = root / '.claude/.credentials.json'
    try:
        if cred_file.is_file() and not cred_file.is_symlink() and cred_file.stat().st_size <= 1048576:
            creds = _extract_claude_oauth(json.loads(cred_file.read_bytes()), now=now)
            if creds is not None:
                return creds
    except (OSError, ValueError, TypeError):
        pass
    if sys.platform != 'darwin':
        return None
    backoff_file = (state_dir / '.claude-keychain-backoff') if state_dir is not None else None
    current = time.time() if now is None else now
    if backoff_file is not None:
        try:
            if backoff_file.exists():
                until = float(backoff_file.read_text().strip())
                if math.isfinite(until) and current < until:
                    return None
        except (OSError, ValueError):
            pass
    try:
        probe = subprocess.run(
            ['/usr/bin/security', 'find-generic-password', '-s', 'Claude Code-credentials'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, timeout=2)
        if probe.returncode != 0:
            return None
        secret = subprocess.run(
            ['/usr/bin/security', 'find-generic-password', '-s', 'Claude Code-credentials', '-w'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, timeout=3)
        if secret.returncode != 0:
            # Deny / locked keychain failure: back off to prevent repeated Keychain prompts.
            _record_keychain_backoff(backoff_file, current + 1800)
            return None
        if not secret.stdout or len(secret.stdout) > 1048576:
            return None
        return _extract_claude_oauth(json.loads(secret.stdout.decode('utf-8')), now=now)
    except subprocess.TimeoutExpired:
        _record_keychain_backoff(backoff_file, current + 1800)
        return None
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, UnicodeDecodeError):
        return None


def fetch_claude_oauth_usage(token, timeout=8):
    """Read-only GET to Anthropic OAuth usage endpoint. Never logs or stores token."""
    req = urllib.request.Request(
        'https://api.anthropic.com/api/oauth/usage',
        headers={
            'Authorization': 'Bearer ' + token,
            'anthropic-beta': 'oauth-2025-04-20',
            'User-Agent': 'claude-code/2.0.0',
            'Accept': 'application/json',
        },
        method='GET',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, 'status', 200) != 200:
                return None
            raw = resp.read(262144)
        payload = json.loads(raw.decode('utf-8'))
        return payload if isinstance(payload, dict) else None
    except (urllib.error.URLError, urllib.error.HTTPError, http.client.HTTPException,
            OSError, ValueError, TypeError, TimeoutError):
        return None


def parse_claude_oauth_usage(payload, at, account_hash, plan_fields=None):
    """Keep only allowlisted quota windows and plan metadata from OAuth usage response."""
    if not isinstance(payload, dict):
        return None
    def oauth_window(key):
        item = payload.get(key)
        if isinstance(item, dict):
            return window(item.get('utilization'), epoch(item.get('resets_at')))
        return None
    short = oauth_window('five_hour')
    week = oauth_window('seven_day')
    if short is None and week is None:
        return None
    row = dict(at=at, service='Claude', sourceLabel='Claude Code',
               _hash=account_hash, short=short, week=week)
    if isinstance(plan_fields, dict):
        for key in ('claudeTier', 'claudePlan'):
            if key in plan_fields:
                row[key] = plan_fields[key]
    return row


def current_claude_oauth(home=None, state_dir=None, skip_hashes=None):
    """Fetch local Claude Code account quota unless already covered by TeamAI."""
    creds = read_claude_oauth_credentials(home=home, state_dir=state_dir)
    if creds is None:
        return None
    if skip_hashes and creds['hash'] in skip_hashes:
        return None
    payload = fetch_claude_oauth_usage(creds['token'])
    if payload is None:
        return None
    return parse_claude_oauth_usage(payload, time.time(), creds['hash'], creds.get('plan_fields'))


LEADING_CONTAINERS = frozenset({
    'workspaces', 'workspace', 'projects', 'project', 'repos', 'repo',
    'src', 'dev', 'code', 'work', 'desktop', 'documents', 'downloads',
    'orca', 'bots', 'github', 'gitlab', 'git', 'home', 'users', 'private', 'var', 'tmp',
})


def model_label(model, claude):
    if not isinstance(model, str):
        return None
    raw = model.strip().lower()
    if not claude:
        if raw == 'gpt-6.3-astra':
            return 'Astra 6.3'
        if raw.startswith('gpt-5'):
            return 'GPT-5'
        if raw.startswith('gpt-'):
            return 'GPT'
        if raw.startswith(('o3', 'o4')):
            return raw[:2].upper()
        return None
    known = {
        'claude-opus-5-5': 'Opus 5.5',
        'claude-sonnet-5-5': 'Sonnet 5.5',
        'claude-haiku-5-5': 'Haiku 5.5',
        'claude-opus-5': 'Opus 5',
        'claude-opus-4-8': 'Opus 4.8',
        'claude-sonnet-4-6': 'Sonnet 4.6',
        'claude-opus-4-5': 'Opus 4.5',
        'claude-sonnet-4-5': 'Sonnet 4.5',
        'claude-haiku-4-5': 'Haiku 4.5',
        'claude-opus-4-1': 'Opus 4.1',
        'claude-sonnet-4': 'Sonnet 4',
        'claude-opus-4': 'Opus 4',
    }
    if raw in known:
        return known[raw]
    if 'opus' in raw:
        return 'Opus'
    if 'sonnet' in raw:
        return 'Sonnet'
    if 'haiku' in raw:
        return 'Haiku'
    return None


def _norm_tokens(text):
    return [t for t in re.split(r'[-_.\s]+', text.lower()) if t]


def _contains_token_seq(haystack, needle):
    if not needle or len(needle) > len(haystack):
        return False
    n = len(needle)
    for i in range(len(haystack) - n + 1):
        if haystack[i:i + n] == needle:
            return True
    return False


def sanitize_candidate(raw, blocked_users):
    if not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    if (not trimmed or trimmed in ('/', '.', '..') or trimmed.startswith(('.', '-'))
            or '/' in trimmed or '\\' in trimmed or '@' in trimmed):
        return None
    lower = trimmed.lower()
    cand_tokens = _norm_tokens(lower)
    if not cand_tokens or lower in ('users', 'home'):
        return None
    for user in blocked_users:
        u_lower = user.lower()
        if not u_lower:
            continue
        if lower == u_lower:
            return None
        if _contains_token_seq(cand_tokens, _norm_tokens(u_lower)):
            return None
    return trimmed[:40]


def project_from_cwd(cwd, current_user=None):
    if not isinstance(cwd, str):
        return None
    raw = cwd.strip()
    if not raw.startswith('/'):
        return None
    norm = os.path.normpath(raw)
    comps = [c for c in norm.split('/') if c]
    if not comps:
        return None
    blocked = {current_user.lower()} if isinstance(current_user, str) and current_user else set()
    for idx, seg in enumerate(comps):
        if seg.lower() in ('users', 'home'):
            if idx + 1 < len(comps):
                blocked.add(comps[idx + 1].lower())
            if len(comps) <= idx + 2:
                return None
    return sanitize_candidate(comps[-1], blocked)


def project_from_claude_dir(dir_name, current_user=None):
    if not isinstance(dir_name, str):
        return None
    raw = dir_name.strip()
    if not raw:
        return None
    user_lower = current_user.lower() if isinstance(current_user, str) else ''
    norm_user = user_lower.replace('.', '-')
    blocked = {u for u in (user_lower, norm_user) if u}
    lower_raw = raw.lower()
    u_idx = lower_raw.rfind('-users-')
    h_idx = lower_raw.rfind('-home-')
    marker_end = None
    if u_idx >= 0 and (h_idx < 0 or u_idx > h_idx):
        marker_end = u_idx + len('-users-')
    elif h_idx >= 0:
        marker_end = h_idx + len('-home-')
    if marker_end is not None:
        after = raw[marker_end:]
        if not after:
            return None
        after_lower = after.lower()
        if norm_user and after_lower == norm_user:
            return None
        if norm_user and after_lower.startswith(norm_user + '-'):
            rest = after[len(norm_user) + 1:]
        else:
            dash = after.find('-')
            if dash < 0:
                return None
            extracted = after[:dash].lower()
            if extracted:
                blocked.add(extracted)
            rest = after[dash + 1:]
        if not rest:
            return None
        if rest.startswith('-'):
            stripped = rest.lstrip('-')
            tokens = [t for t in stripped.split('-') if t]
            if len(tokens) <= 1 or tokens[0].lower() not in LEADING_CONTAINERS:
                return None
            while len(tokens) > 1 and tokens[0].lower() in LEADING_CONTAINERS:
                tokens.pop(0)
            return sanitize_candidate('-'.join(tokens), blocked)
        tokens = [t for t in rest.split('-') if t]
        while len(tokens) > 1 and tokens[0].lower() in LEADING_CONTAINERS:
            tokens.pop(0)
        return sanitize_candidate('-'.join(tokens), blocked)
    if raw.startswith('-'):
        return None
    return sanitize_candidate(raw, blocked)


def safe_project_name(cwd, dir_name, session_hash, current_user=None):
    user = HOME.name if current_user is None else current_user
    name = project_from_cwd(cwd, current_user=user)
    if name:
        return name
    name = project_from_claude_dir(dir_name, current_user=user)
    if name:
        return name
    return '세션 ' + session_hash[:8]


def price(model, u):
    def count(data, key):
        n = data[key]
        if type(n) != int or not 0 <= n <= 10**10:
            raise ValueError()
        return n
    try:
        i, o = count(u, 'input_tokens'), count(u, 'output_tokens')
        if model == 'gpt-6.3-astra':
            c = count(u, 'cached_input_tokens')
            if c > i or u.get('cache_write_input_tokens', 0) != 0:
                return
            a, b, r = (8, 40, .4) if i <= 272000 else (16, 60, .8)
            return ((i-c)*a + o*b + c*r)/1e6
        c = count(u, 'cache_read_input_tokens')
        w = count(u, 'cache_creation_input_tokens')
        haiku = (.1, .5, .01) if i+c+w <= 100000 else (.5, 2.5, .05)
        a, b, r = {'claude-haiku-5-5': haiku, 'claude-opus-5-5': (4, 20, .2), 'claude-sonnet-5-5': (2, 10, .1),
                   'claude-opus-5': (5, 25, .5), 'claude-opus-4-8': (5, 25, .5),
                   'claude-sonnet-4-6': (3, 15, .3)}[model]
        hour = count(u['cache_creation'], 'ephemeral_1h_input_tokens') if w else 0
        if w and hour+count(u['cache_creation'], 'ephemeral_5m_input_tokens') != w:
            return
        return (a*(i+1.25*(w-hour)+2*hour) + b*o + c*r)/1e6
    except (KeyError, ValueError, TypeError):
        return


def quota(limits, t):
    row = dict(at=t)
    # A session can outlive a subscription or login. Never infer a plan here.
    for key in ('primary', 'secondary'):
        w = limits.get(key)
        if isinstance(w, dict) and w.get('window_minutes') in (300, 10080):
            row['short' if w['window_minutes'] == 300 else 'week'] = window(
                w.get('used_percent'), w.get('resets_at'))
    return row


def audit_counts(stats, provider, u, amount):
    # No identifiers, timestamps, model strings, paths or other source fields.
    stats[provider+'_events'] += 1
    if amount is None:
        stats[provider+'_excluded'] += 1
        return
    stats[provider+'_usd'] += amount
    stats[provider+'_output'] += u['output_tokens']
    if provider == 'codex':
        stats['codex_uncached'] += u['input_tokens']-u['cached_input_tokens']
        stats['codex_read'] += u['cached_input_tokens']
    else:
        stats['claude_uncached'] += u['input_tokens']
        stats['claude_read'] += u['cache_read_input_tokens']
        w = u['cache_creation_input_tokens']
        h = u['cache_creation']['ephemeral_1h_input_tokens'] if w else 0
        stats['claude_write_5m'] += w-h
        stats['claude_write_1h'] += h


def token_count(claude, counts):
    # Codex input already contains cache hits. Claude's cache fields are disjoint.
    keys = ['input_tokens', 'output_tokens']
    if claude:
        keys.extend(['cache_creation_input_tokens', 'cache_read_input_tokens'])
    if any(type(counts.get(k)) is not int or not 0 <= counts[k] <= 10**10 for k in keys):
        return None
    return sum(counts[k] for k in keys)


def codex_instant(stamp):
    # macOS Python 3.9 accepts only 3 or 6 fractional digits. Preserve the
    # nanosecond remainder separately for ordering and duplicate detection.
    if not isinstance(stamp, str):
        return None, 0
    match = re.fullmatch(r'(.+T\d\d:\d\d:\d\d)\.(\d+)(Z|[+-]\d\d:\d\d)', stamp)
    if not match:
        return epoch(stamp), 0
    base, digits, zone = match.groups()
    if len(digits) > 9:
        return None, 0
    fraction = digits.ljust(9, '0')
    return epoch(base + '.' + fraction[:6] + zone), int(fraction[6:])


def quota_account(payload, limits):
    # Optional per-observation evidence only. A creator can differ after resume.
    value = limits.get('account_id')
    if (isinstance(value, str) and value.strip() and value == value.strip()
            and payload.get('account_id', value) == value):
        return digest(value)
    return None


def relay_key(instant, payload, source):
    """In-memory equality for token-count copies missing only the route marker."""
    if source not in ('', 'teamai'):
        return None
    info, limits = payload.get('info'), payload.get('rate_limits')
    last = info.get('last_token_usage') if isinstance(info, dict) else None
    # A timestamp and cumulative count alone cannot prove common provenance.
    if not ((isinstance(last, dict) and 'input_tokens' in last and 'output_tokens' in last)
            or (isinstance(limits, dict) and any(isinstance(limits.get(k), dict)
                                                for k in ('primary', 'secondary')))):
        return None
    body = {k: v for k, v in payload.items() if k != 'usage_source'}
    return instant, hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).digest()


def scan(home, now, audit=None, sessions_out=None):
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    period = now.date()-dt.timedelta(days=83)
    cutoff = dt.datetime.combine(period, dt.time.min, tzinfo=now.tzinfo).timestamp()
    thirty_days_ago = now.timestamp() - 30 * 86400
    current_user = home.name
    records, quotas, quota_times = {}, {}, {}
    claude_session_names, codex_session_names = {}, {}
    relays, readings, replay_times = set(), [], {}
    quota_start = min(start, now.timestamp() - 7 * 86400)
    # A repeated session total may also be the only event copied to another
    # session. Resolve all links before pricing, independently of file order.
    parent, copies, candidates = {}, {}, []
    def root_of(key):
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key
    def link(key, fingerprint):
        other = copies.setdefault(fingerprint, key)
        parent[root_of(key)] = root_of(other)
    baseline = {}
    def before(provider, when, name, counts):
        if audit is not None and when >= today:
            value = price(name, counts)
            audit[provider+'_before_events'] += 1
            if value is not None:
                audit[provider+'_before_usd'] += value
    def record(key, when, name, counts, sess=None):
        amount = price(name, counts)
        if audit is not None and when >= today:
            if key in records and records[key][2] is not None:
                audit.subtract(records[key][2])
            stats = Counter()
            audit_counts(stats, 'claude' if key[0] == 'a' else 'codex', counts, amount)
            audit.update(stats)
        else:
            stats = None
        is_claude = key[0] == 'a'
        records[key] = when, amount, stats, token_count(is_claude, counts), sess, model_label(name, is_claude)
    for root in ('.claude/projects', '.codex/sessions', '.codex/archived_sessions'):
        claude = root.startswith('.claude')
        root_path = home/root
        for file in root_path.rglob('*.jsonl'):
            model = session = None
            project_dir = None
            if claude:
                try:
                    rel_parts = file.relative_to(root_path).parts
                    if len(rel_parts) > 1:
                        project_dir = rel_parts[0]
                except ValueError:
                    project_dir = None
            file_stem = file.stem
            try:
                if claude and file.stat().st_mtime < cutoff:
                    continue
                with file.open('rb') as stream:
                    for line in stream:
                        if claude:
                            if b'"usage"' not in line or b'"assistant"' not in line:
                                continue
                        elif not any(x in line[:300] for x in (b'session_meta', b'turn_context', b'token_count')):
                            continue
                        try:
                            event = json.loads(line)
                            p = event.get('payload')
                            if not claude and event['type'] == 'session_meta':
                                session = model = None
                                if isinstance(p, dict) and isinstance(p.get('id'), str) and p['id'].strip():
                                    session = p['id']
                                    cname = project_from_cwd(p.get('cwd'), current_user=current_user)
                                    if cname:
                                        codex_session_names[digest(session)] = cname
                            if not claude and event['type'] == 'turn_context':
                                model = p.get('model')
                            stamp = event.get('timestamp')
                            t, remainder = (epoch(stamp), 0) if claude else codex_instant(stamp)
                            if not t or (claude and t < cutoff) or t > now.timestamp():
                                continue
                            if claude and event['type'] == 'assistant':
                                m = event['message']
                                if m.get('id') and m.get('usage'):
                                    key = ('a', m['id'])
                                    raw_sid = event.get('sessionId')
                                    if isinstance(raw_sid, str) and raw_sid.strip():
                                        s_hash = digest(raw_sid.strip())
                                    elif file_stem:
                                        s_hash = digest('file:' + file_stem)
                                    elif project_dir:
                                        s_hash = digest('dir:' + project_dir)
                                    else:
                                        s_hash = digest('claude-default')
                                    cname = project_from_cwd(event.get('cwd'), current_user=current_user)
                                    if cname:
                                        claude_session_names[s_hash] = cname
                                    elif s_hash not in claude_session_names:
                                        dname = project_from_claude_dir(project_dir, current_user=current_user)
                                        if dname:
                                            claude_session_names[s_hash] = dname
                                    before('claude', t, m.get('model'), m['usage'])
                                    if key in records and audit is not None and t >= today:
                                        audit['claude_duplicates'] += 1
                                    if key not in records or records[key][0] <= t:
                                        record(key, t, m.get('model'), m['usage'], sess=s_hash)
                            elif not claude and p['type'] == 'token_count':
                                instant = (t, remainder)
                                source = p.get('usage_source')
                                source = source.strip().lower() if isinstance(source, str) else ''
                                relay = source == 'teamai'
                                exact = relay_key(instant, p, source) if t >= cutoff else None
                                if relay and exact is not None:
                                    relays.add(exact)
                                limits = p.get('rate_limits')
                                account = quota_account(p, limits) if isinstance(limits, dict) else None
                                direct = source == 'direct' or account is not None
                                info = p.get('info')
                                totals = info.get('total_token_usage') if isinstance(info, dict) else None
                                total = totals.get('total_tokens') if isinstance(totals, dict) else None
                                key = ('o', session, total) if session and type(total) is int and total > 0 else None
                                proof = None if source == 'direct' else (exact, key, account, instant)
                                if (not relay and session and t >= quota_start and isinstance(limits, dict)
                                        and limits.get('limit_id') == 'codex'):
                                    readings.append((instant, account, quota(limits, t), proof))
                                if key is None:
                                    continue
                                if relay:
                                    times = replay_times.setdefault(key, {})
                                    times[account] = min(instant, times.get(account, instant))
                                # Even excluded usage constrains later increases in this
                                # session. Never price a relay observation itself.
                                if t < cutoff:
                                    baseline[session] = max(baseline.get(session, 0), total)
                                    continue
                                if relay:
                                    candidates.append((instant, key, None, None, True, proof, False))
                                    continue
                                last = info.get('last_token_usage')
                                counts = None
                                if isinstance(last, dict):
                                    fields = ('input_tokens', 'output_tokens', 'total_tokens')
                                    if (info.get('last_usage_includes_reasoning') is not False
                                            and all(type(last.get(k)) is int and 0 <= last[k] <= 10**10 for k in fields)
                                            and 0 < last['total_tokens'] == last['input_tokens'] + last['output_tokens']):
                                        counts = {k: last.get(k) for k in (*fields, 'cached_input_tokens')}
                                        counts['cache_write_input_tokens'] = last.get('cache_write_input_tokens', 0)
                                candidates.append((instant, key, model, counts, False, proof, direct))
                        except (ValueError, TypeError, AttributeError, KeyError):
                            continue
            except OSError:
                continue
    # Resolve routes only after reading all files, before selecting newest quotas
    # or linking ordinary copies. A filtered newer quota must not erase a valid one.
    def copied(proof):
        if proof is None:
            return False
        exact, key, account, instant = proof
        if exact in relays:
            return True
        # A session total identifies a call even if a later report changes
        # ancillary fields. Require an actual relay at or before this report.
        return any(first <= instant and (not owner or not account or owner == account)
                   for owner, first in replay_times.get(key, {}).items())
    for instant, account, row, proof in readings:
        if copied(proof):
            continue
        if account not in quota_times or instant > quota_times[account]:
            quotas[account], quota_times[account] = row, instant
        elif instant == quota_times[account]:
            previous = quotas[account]
            for name in ('short', 'week'):
                if previous.get(name) != row.get(name):
                    previous.pop(name, None)

    high, increases, groups = baseline.copy(), {}, {}
    def order(candidate):
        instant, key, _, _, relay, proof, direct = candidate
        # Retain an independent identified call at a tied cumulative count.
        priority = 1 if relay or copied(proof) else (0 if direct else 2)
        return instant, key[2], priority
    accepted = []
    for instant, key, model, counts, relay, proof, _ in sorted(candidates, key=order):
        _, session, total = key
        if relay or copied(proof):
            high[session] = max(total, high.get(session, 0))
            continue
        link(key, (instant, total))
        if counts is not None:
            before('codex', instant[0], model, counts)
        if key not in increases:
            increases[key] = total - high.get(session, 0)
            high[session] = max(total, high.get(session, 0))
        accepted.append((instant, key, model, counts))
    for observation in accepted:
        groups.setdefault(root_of(observation[1]), []).append(observation)

    for representative, events in groups.items():
        earliest = events[0][0]
        t = earliest[0]
        if audit is not None:
            audit['codex_duplicates'] += sum(e[0][0] >= today for e in events[1:])
        if any(key[2] <= baseline.get(key[1], 0) for _, key, _, _ in events):
            if audit is not None and t >= today:
                audit['codex_duplicates'] += 1
            continue
        # Each member constrains the whole connected group. An unanchored
        # copy cannot overrule a smaller observed increment in another file.
        bound = min(increases[key] for _, key, _, _ in events)
        shapes = {(c['input_tokens'], c['output_tokens']) for _, _, _, c in events if c}
        eligible = []
        if len(shapes) == 1 and sum(next(iter(shapes))) <= bound:
            for when, key, model, counts in events:
                if when == earliest and counts is not None:
                    eligible.append((price(model, counts), model, counts, bound != counts['total_tokens']))
        priced = [e for e in eligible if e[0] is not None]
        if not eligible:
            if audit is not None and t >= today:
                audit['codex_unverified'] += 1
            continue
        _, model, counts, mismatch = min(priced or eligible, key=lambda e: (e[3], str(e[1]), str(e[2])))
        if mismatch and audit is not None and t >= today:
            audit['codex_delta_mismatch'] += 1
        # Price conflicts do not invalidate a verified token count.
        if len({price(m, c) for _, _, m, c in events if c and price(m, c) is not None}) > 1:
            model = None
        record(representative, t, model, counts, sess=digest(events[0][1][1]))

    def cost(since):
        amounts = [v for t, v, _, _, _, _ in records.values() if t >= since and v is not None]
        return math.fsum(amounts) if amounts else None
    daily = {}
    for t, _, _, count, _, _ in records.values():
        if count is not None:
            day = dt.datetime.fromtimestamp(t, now.tzinfo).date().isoformat()
            daily[day] = daily.get(day, 0) + count
    if sessions_out is not None:
        acc_map = {}
        for key, (t, amount, _, count, sess, m_label) in records.items():
            if count is None or sess is None or t < thirty_days_ago or t > now.timestamp():
                continue
            provider = 'claude' if key[0] == 'a' else 'codex'
            skey = (provider, sess)
            acc = acc_map.get(skey)
            if acc is None:
                acc = dict(tokens=0, cost=None, calls=0, last=t, models=Counter(), latest_at=-1.0, latest_model=None)
                acc_map[skey] = acc
            acc['tokens'] += count
            acc['calls'] += 1
            if amount is not None:
                acc['cost'] = (acc['cost'] or 0.0) + amount
            if t > acc['last']:
                acc['last'] = t
            if m_label is not None:
                acc['models'][m_label] += 1
                if t > acc['latest_at'] or (t == acc['latest_at'] and (acc['latest_model'] is None or m_label < acc['latest_model'])):
                    acc['latest_at'] = t
                    acc['latest_model'] = m_label
        result_sessions = []
        for (provider, sess), acc in acc_map.items():
            if acc['models']:
                best_model = min(
                    acc['models'].items(),
                    key=lambda item: (-item[1], 0 if item[0] == acc['latest_model'] else 1, item[0])
                )[0]
            else:
                best_model = acc['latest_model']
            names_dict = claude_session_names if provider == 'claude' else codex_session_names
            proj = names_dict.get(sess) or ('세션 ' + sess[:8])
            result_sessions.append(dict(
                id=provider + ':' + sess,
                provider=provider,
                projectName=proj,
                model=best_model,
                tokens=acc['tokens'],
                cost=acc['cost'],
                calls=acc['calls'],
                lastActiveAt=acc['last'],
            ))
        result_sessions.sort(key=lambda s: (-s['lastActiveAt'], -s['tokens'], s['id']))
        sessions_out.extend(result_sessions)
    return dict(at=now.timestamp(), day=cost(today), month=cost(start), daily=daily), [
        dict(quotas[k], _hash=k) if k else dict(quotas[k], accountUnverified=True)
        for k in sorted(quotas, key=lambda key: (key is None, key))]


def cli_environment(binary):
    # Finder launches with a minimal PATH. Prefer the existing local mise install.
    node = HOME/'.local/share/mise/installs/node'
    bins = sorted(node.glob('*/bin'), key=lambda p: p.stat().st_mtime, reverse=True) if node.is_dir() else []
    paths = [str(p) for p in bins if (p/binary).is_file()]
    env = os.environ.copy()
    env['PATH'] = os.pathsep.join(paths + [str(HOME/'.local/bin'), '/opt/homebrew/bin', '/usr/local/bin',
                                          '/usr/bin', '/bin'] + [p for p in env.get('PATH', '').split(os.pathsep)
                                                               if os.path.isabs(p)])
    if binary == 'codex':
        env['PATH'] += os.pathsep + '/Applications/Codex.app/Contents/Resources'
    return env


def cli_quota(result, at):
    """Keep only one response's allowlisted fields. Never fill holes from logs."""
    if not isinstance(result, dict):
        return None
    account = result.get('accountId')
    limits = result.get('rateLimits')
    if (not isinstance(account, str) or not account.strip() or account != account.strip()
            or not isinstance(limits, dict) or limits.get('limitId') != 'codex'):
        return None
    row = dict(at=at, _hash=digest(account), cliSnapshot=True)
    plans = {'free':'Free', 'go':'Go', 'plus':'Plus', 'pro':'Pro', 'team':'Team',
             'business':'Business', 'enterprise':'Enterprise', 'edu':'Edu'}
    plan = limits.get('planType')
    if isinstance(plan, str) and plan in plans:
        row['codexPlan'] = plans[plan]
    for field in ('primary', 'secondary'):
        item = limits.get(field)
        if not isinstance(item, dict):
            continue
        duration = item.get('windowDurationMins')
        if type(duration) is not int or duration not in (300, 10080):
            continue
        name = 'short' if duration == 300 else 'week'
        value = window(item.get('usedPercent'), item.get('resetsAt'))
        if value is None:
            continue
        if name in row and row[name] != value:
            return None
        row[name] = value
    return row if 'short' in row or 'week' in row else None


def cli_read(env, timeout=12):
    # One private stdio connection. Never request login, auth state, or tokens.
    deadline = time.monotonic() + timeout
    with subprocess.Popen(['codex', 'app-server', '--stdio'], cwd='/', env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0) as proc:
        try:
            pending = bytearray()
            def send(message):
                proc.stdin.write(json.dumps(message).encode()+b'\n')
            def receive(request):
                while True:
                    while 10 not in pending:
                        left = deadline-time.monotonic()
                        if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                            raise TimeoutError()
                        chunk = os.read(proc.stdout.fileno(), 65536)
                        if not chunk or len(pending)+len(chunk) > 1048576:
                            raise ValueError()
                        pending.extend(chunk)
                    line, _, pending_tail = pending.partition(b'\n')
                    pending[:] = pending_tail
                    reply = json.loads(line)
                    if not isinstance(reply, dict) or time.monotonic() > deadline:
                        raise ValueError()
                    if request == 2 and reply.get('method') == 'account/updated':
                        raise ValueError()
                    if type(reply.get('id')) is int and reply['id'] == request and 'method' not in reply:
                        if 'error' in reply or not isinstance(reply.get('result'), dict):
                            raise ValueError()
                        return reply['result']
            send(dict(id=1, method='initialize', params=dict(
                clientInfo=dict(name='usageboard', title='UsageBoard', version='1.0'), capabilities=None)))
            receive(1)
            send(dict(method='initialized', params={}))
            send(dict(id=2, method='account/rateLimits/read', params=dict(excludeResetCreditDetails=True)))
            return cli_quota(receive(2), time.time())
        finally:
            proc.stdin.close()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()


def current_codex():
    try:
        env = cli_environment('codex')
        env['RUST_LOG'] = 'off'
        return cli_read(env)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, RecursionError):
        return None


def with_current_quota(rows, current):
    if current is None:
        return rows
    # Replace the entire matching row. No attribution of anonymous observations
    # to this account, including during switches or when one window is absent.
    return [r for r in rows if '_hash' in r and r['_hash'] != current['_hash']] + [current]


def team_payload(*, partial=False):
    try:
        env = cli_environment('teamai')
        mode = 'partial' if partial else 'full'
        raw = subprocess.run(['teamai', 'usage', '--json', '--redact', mode],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=45,
                             check=True, env=env).stdout
        payload = json.loads(raw)
        return payload if isinstance(payload, dict) else {}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return {}


def team_rows(bindings, payload=None):
    if payload is None:
        payload = team_payload()
    providers = {'claude': payload.get('providers', {}).get('claude'),
                 'gemini': payload.get('gemini')}
    return team(providers, STATE/'aliases.json', bindings)


# Only already-masked labels from TeamAI. Never construct a mask from raw text.
MASK = re.compile(r'([A-Za-z0-9_+-]{2}•{1,60}[A-Za-z0-9]@[A-Za-z0-9-]{2}•{1,60}\.[A-Za-z]{2,12})(?: \(Team\))?')


def masked_slots(providers, directory):
    try:
        registry = load_registry(directory/'display-codes.json')
    except (OSError, KeyError, ValueError, AttributeError, TypeError):
        return {}
    try:
        path = directory/'aliases.json'
        slots = json.loads(path.read_bytes())
        if (not isinstance(slots, dict) or not slots
                or any(not re.fullmatch('[0-9a-f]{64}', k) or type(v) is not int for k, v in slots.items())
                or sorted(slots.values()) != list(range(1, 7))):
            return {}
        if digest(json.dumps(slots, sort_keys=True)) != path.with_suffix('.check').read_text():
            return {}
        accounts = providers['claude']['accounts']
        if not isinstance(accounts, list):
            return {}
        ids = Counter(a['id'] for a in accounts if isinstance(a.get('id'), str))
        candidates = []
        for account in accounts:
            identity = account.get('id')
            label = account.get('label')
            match = MASK.fullmatch(label) if isinstance(label, str) else None
            if not match or not isinstance(identity, str) or not identity:
                continue
            candidates.append((identity, match[1], account))
        labels = Counter(label.casefold() for _, label, _ in candidates)
        verified = {}
        for identity, label, account in candidates:
            slot = slots.get(digest(identity))
            if (slot is None or ids[identity] != 1 or labels[label.casefold()] != 1
                    or account.get('enabled') is False or account.get('error') or account.get('measureError')):
                continue
            plan = 'default_claude_max_' + ('20x' if slot == 6 else '5x')
            if len(identity) != 73 or account.get('plan') != plan:
                continue
            index = str(slot-1)
            entry = registry.get('claude:' + digest(identity))
            if entry:
                verified[index + ':' + entry['generation']] = label
        return verified
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def send_masks():
    # Only a private subprocess pipe. Never write labels to a terminal or file.
    if not all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in (0, 1)):
        return
    if sys.stdin.buffer.read(8) != b'display\n':
        return
    providers = team_payload(partial=True).get('providers', {})
    sys.stdout.buffer.write(json.dumps(masked_slots(providers, STATE)).encode())


def codex_slots(rows, path, bindings=None, base=7):
    if not rows:
        return []
    slots = json.loads(path.read_bytes()) if path.exists() else {}
    if (not isinstance(slots, dict) or any(type(i) is not int for i in slots.values())
            or sorted(slots.values()) != list(range(len(slots)))):
        raise ValueError()
    initial = len(slots)
    for row in rows:
        key = row.pop('_hash')
        row['slot'] = slots.setdefault(key, len(slots))
        if bindings is not None:
            bindings[base + row['slot']] = 'codex:' + key
    if initial != len(slots):
        atomic(path, slots)
    return sorted(rows, key=lambda row: row['slot'])


def load_registry(path):
    entries = json.loads(path.read_bytes()) if path.exists() else {}
    codes, generations = set(), set()
    for entry in entries.values():
        code, generation = entry['code'], entry['generation']
        if (not re.fullmatch('[A-Z0-9]{6}', code) or code.isalpha() or code.isdigit()
                or not re.fullmatch('[a-f0-9]{32}', generation)
                or code in codes or generation in generations):
            raise ValueError()
        codes.add(code)
        generations.add(generation)
    return entries


def bind_rows(rows, codex, bindings, path, codex_base=None):
    entries = load_registry(path)
    used = {entry['code'] for entry in entries.values()}
    names = path.parent/'Menu/names.json'
    manual = set()
    if names.exists():
        try:
            saved_names = json.loads(names.read_bytes())
            manual = set(saved_names.get('labels', []))
            custom = saved_names.get('custom')
            if isinstance(custom, dict):
                manual.update(v for v in custom.values() if isinstance(v, str))
            used.update(manual)
        except (OSError, TypeError, ValueError, AttributeError):
            pass
    changed = False
    for key in bindings.values():
        if key in entries and entries[key]['code'] not in manual:
            continue
        while True:
            code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
            if code not in used and not code.isdigit() and not code.isalpha():
                break
        used.add(code)
        generation = entries[key]['generation'] if key in entries else secrets.token_hex(16)
        entries[key] = dict(code=code, generation=generation)
        changed = True
    if changed:
        atomic(path, entries)
    offset = max(7, len(rows)) if codex_base is None else codex_base
    for i, row in list(enumerate(rows)) + [(offset+r['slot'], r) for r in codex]:
        if row is not None and i in bindings:
            entry = entries[bindings[i]]
            row.update(code=entry['code'], generation=entry['generation'])


def local(*, read_cli=False):
    bindings = {}
    payload = {}
    seen_hashes = set()
    legacy_mapping = {}
    try:
        payload = team_payload()
        providers = {'claude': payload.get('providers', {}).get('claude'),
                     'gemini': payload.get('gemini')}
        rows, seen_hashes, legacy_mapping = dynamic_team(providers, STATE, bindings)
    except Exception:
        rows = []
    # Only query standalone Claude Code OAuth when TeamAI did not already return Claude accounts.
    has_team_claude = any(r is not None and r.get('service') == 'Claude' for r in rows)
    if read_cli and not has_team_claude:
        try:
            oauth_row = current_claude_oauth(HOME, STATE, skip_hashes=seen_hashes)
            if oauth_row is not None:
                h = oauth_row.pop('_hash')
                if h in legacy_mapping and len(rows) >= 6 and rows[legacy_mapping[h] - 1] is None:
                    slot_idx = legacy_mapping[h] - 1
                    oauth_row['fixedSlot'] = slot_idx
                    oauth_row['claudeTier'] = 'Max' if slot_idx == 5 else 'Team'
                    rows[slot_idx] = oauth_row
                    bindings[slot_idx] = 'claude:' + h
                else:
                    if legacy_mapping:
                        idx = len(rows)
                        rows.append(oauth_row)
                        bindings[idx] = 'claude:' + h
                    else:
                        insert_at = next(
                            (i for i, r in enumerate(rows) if r is not None and r.get('service') == 'Gemini'),
                            len(rows))
                        rows.insert(insert_at, oauth_row)
                        shifted = {k + 1 if k >= insert_at else k: v for k, v in bindings.items()}
                        shifted[insert_at] = 'claude:' + h
                        bindings.clear()
                        bindings.update(shifted)
                seen_hashes.add(h)
        except Exception:
            pass
    now = dt.datetime.now()
    sessions = []
    try:
        cost, codex = scan(HOME, now, sessions_out=sessions)
    except Exception:
        cost, codex, sessions = dict(at=None, day=None, month=None), [], []
    if read_cli:
        codex = with_current_quota(codex, current_codex())
    anonymous = [r for r in codex if r.get('accountUnverified')]
    codex_base = max(7, len(rows))
    try:
        codex = codex_slots([r for r in codex if '_hash' in r], STATE/'codex-slots.json', bindings, base=codex_base)
    except Exception:
        codex = []
    try:
        bind_rows(rows, codex, bindings, STATE/'display-codes.json', codex_base=codex_base)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return dict(local=cost, codex=codex + anonymous, rows=rows, sessions=sessions)


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'display':
            send_masks()
        elif sys.argv[1] == 'audit':
            counts = Counter()
            scan(HOME, dt.datetime.now(), counts)
            print(json.dumps(counts, allow_nan=False))
        elif sys.argv[1] == 'local':
            print(json.dumps(local(read_cli=True), allow_nan=False))
        else:
            sys.exit(2)
    except Exception:
        sys.exit(1)
