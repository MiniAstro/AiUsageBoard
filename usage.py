"""Local-only counters. Never serialize source records or exception details."""
import base64
from collections import Counter
from contextlib import contextmanager
import datetime as dt
import errno
try:
    import fcntl
except ImportError:
    fcntl = None
import hashlib
import hmac
import http.client
import json
import math
import os
import re
import secrets
import select
import signal
import stat
import string
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
STATE = HOME / 'Library/Application Support/UsageBoard'

MAX_CRED_BYTES = 1048576
MAX_CLAUDE_CONFIG_BYTES = 4 * 1024 * 1024
MAX_SESSION_BYTES = 50 * 1024 * 1024
MAX_META_BYTES = 262144
MAX_TEAMAI_BYTES = 1048576
MAX_HISTORY_BYTES = 2 * 1024 * 1024

HISTORY_VERSION = 1
HISTORY_RETENTION_SECONDS = 8 * 86400
HISTORY_MAX_POINTS = 300
HISTORY_MAX_ACCOUNTS = 100
HISTORY_DEBOUNCE_SECONDS = 60
HISTORY_OUTPUT_MAX_POINTS = 48
SHORT_WINDOW_SECONDS = 18000
WEEK_WINDOW_SECONDS = 604800
SALT_BYTES = 32
SALT_VERSION = 1
_UNSALTED_LITERAL_KEYS = frozenset({'gemini:models'})
_SALT_HEX_RE = re.compile(r'^[0-9a-fA-F]{64}$')
_HISTORY_KEY_RE = re.compile(r'^(claude|gemini|codex):[A-Za-z0-9_-]{1,128}$')
_ACTIVE_SALT = None
_EPHEMERAL_SALT = None


def atomic(path, value):
    path = _valid_abs_path(path)
    if path is None:
        raise ValueError('invalid atomic target path')
    if not _validate_safe_parent(path.parent, create=True):
        raise OSError('unsafe parent directory')
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise OSError('refusing to overwrite non-regular file')
    except FileNotFoundError:
        pass
    data = json.dumps(value, allow_nan=False).encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            try:
                st = os.lstat(path)
                if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                    raise OSError('refusing to overwrite non-regular file')
            except FileNotFoundError:
                pass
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
    return type(x) in (int, float) and math.isfinite(x) and 0 <= x <= limit


def window(used, reset):
    if number(used, 100):
        return dict(left=round(100 - used, 9), reset=reset if number(reset, 4102444800) else None)


def team_window(windows, key):
    if not isinstance(windows, dict):
        return None
    w = windows.get(key)
    if isinstance(w, dict) and number(w.get('usage'), 1):
        return window(100 * w['usage'], epoch(w.get('resetsAt')))
    return None


def _ephemeral_salt():
    global _EPHEMERAL_SALT
    if _EPHEMERAL_SALT is None:
        _EPHEMERAL_SALT = secrets.token_bytes(SALT_BYTES)
    return _EPHEMERAL_SALT


def _stable_fallback_salt(path=None):
    """Derive a stable 32-byte in-memory fallback key when hash-salt is unusable.

    Never written to disk; paired strictly with writable=False so display codes
    and row identities stay steady across refreshes while the issue persists.
    """
    parts = ['aiusageboard-fallback-v1', str(os.geteuid()), str(path or '')]
    for target in (path, path.parent if path is not None else None):
        if target is None:
            continue
        try:
            st = os.lstat(target)
            parts.append(f'{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_mode}')
            break
        except OSError:
            continue
    return hashlib.sha256('|'.join(parts).encode('utf-8')).digest()


def _select_fallback_salt(path=None, fallback_salt=None):
    if isinstance(fallback_salt, (bytes, bytearray)) and len(fallback_salt) == SALT_BYTES:
        return bytes(fallback_salt)
    return _stable_fallback_salt(path)


def salt_file_path(salt_file=None):
    """Resolve local device salt file path with test/env isolation.

    Returns None if an explicit override or AIUSAGEBOARD_SALT_FILE is relative
    or contains '..' segments, so invalid overrides never touch the default file.
    """
    if salt_file is not None:
        return _valid_abs_path(salt_file)
    override = os.environ.get('AIUSAGEBOARD_SALT_FILE')
    if override is not None and override.strip():
        return _valid_abs_path(override)
    return _valid_abs_path(STATE / 'hash-salt')


def _read_salt_file(path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return 'missing', None
    except OSError:
        return 'unreadable', None
    if stat.S_ISLNK(st.st_mode):
        return 'symlink', None
    if not stat.S_ISREG(st.st_mode):
        return 'corrupt', None

    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return 'missing', None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return 'symlink', None
        return 'unreadable', None
    try:
        f_st = os.fstat(fd)
        if not stat.S_ISREG(f_st.st_mode):
            return 'corrupt', None
        if f_st.st_uid != os.geteuid():
            return 'unsafe_owner', None
        if f_st.st_size > 128:
            return 'corrupt', None
        raw = bytearray()
        while len(raw) <= 128:
            chunk = os.read(fd, 129 - len(raw))
            if not chunk:
                break
            raw.extend(chunk)
        if len(raw) == 0 or len(raw) > 128:
            return 'corrupt', None
        try:
            text = raw.decode('ascii').rstrip('\r\n')
        except UnicodeDecodeError:
            return 'corrupt', None
        if not _SALT_HEX_RE.fullmatch(text):
            return 'corrupt', None
        salt_bytes = bytes.fromhex(text)
        if len(salt_bytes) != SALT_BYTES:
            return 'corrupt', None
        if stat.S_IMODE(f_st.st_mode) & 0o077:
            try:
                os.fchmod(fd, 0o600)
                re_st = os.fstat(fd)
                if stat.S_IMODE(re_st.st_mode) & 0o077:
                    return 'unsafe_permissions', None
            except OSError:
                return 'unsafe_permissions', None
            return 'permissions_repaired', salt_bytes
        return 'ok', salt_bytes
    except OSError:
        return 'unreadable', None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _is_salted_version(val):
    return type(val) is int and val >= 1


def _is_salt_dependent_key(key):
    """Return True if key depends on hash-salt (excludes fixed literal keys like gemini:models)."""
    return isinstance(key, str) and key not in _UNSALTED_LITERAL_KEYS


def _service_from_key(key):
    if isinstance(key, str) and ':' in key:
        prefix = key.split(':', 1)[0]
        if prefix in ('claude', 'gemini', 'codex'):
            return prefix
    return None


def _inspect_existing_persistent_data(state_dir=None, history_file=None):
    """Inspect existing persistent files for salt-dependent data, saltVersion markers, and services."""
    has_data = False
    has_salt_marker = False
    services = set()
    target_state = STATE if state_dir is None else _valid_abs_path(state_dir)
    if target_state is not None:
        for svc, slot_name in (
            ('claude', 'claude-slots.json'),
            ('gemini', 'gemini-slots.json'),
            ('codex', 'codex-slots.json'),
        ):
            try:
                slots, ok = _load_slots_file(target_state / slot_name)
                if ok and slots:
                    if any(_is_salt_dependent_key(f'{svc}:{k}') for k in slots):
                        has_data = True
                        services.add(svc)
            except (OSError, ValueError, TypeError, KeyError):
                pass
        try:
            entries = load_registry(target_state / 'display-codes.json')
            if entries:
                for key, entry in entries.items():
                    if not _is_salt_dependent_key(key):
                        continue
                    has_data = True
                    svc = _service_from_key(key)
                    if svc is not None:
                        services.add(svc)
                    if isinstance(entry, dict) and _is_salted_version(entry.get('saltVersion')):
                        has_salt_marker = True
        except (OSError, ValueError, TypeError, KeyError):
            pass
    hist_path = history_file_path(history_file)
    if hist_path is not None:
        try:
            accounts, _, hist_salt_ver = _load_quota_history_with_meta(hist_path)
            salted_hist_keys = [k for k in accounts if _is_salt_dependent_key(k)]
            if salted_hist_keys:
                has_data = True
                for key in salted_hist_keys:
                    svc = _service_from_key(key)
                    if svc is not None:
                        services.add(svc)
            if _is_salted_version(hist_salt_ver):
                has_salt_marker = True
        except (OSError, ValueError, TypeError, KeyError):
            pass
    return dict(has_data=has_data, has_salt_marker=has_salt_marker, services=services)


def _has_existing_persistent_data(state_dir=None, history_file=None):
    """Return True if any valid persistent slot, display-code, or quota-history file already exists."""
    return _inspect_existing_persistent_data(state_dir=state_dir, history_file=history_file)['has_data']


def _salt_notice_payload(status, persistent):
    if status in ('ok', 'created'):
        return None
    return dict(code=status, persistent=bool(persistent))


def resolve_salt(salt_file=None, *, state_dir=None, history_file=None,
                 fallback_salt=None, check_existing=False, existing_out=None):
    """Load, repair, or atomically create a 32-byte per-device HMAC salt (0o600, 64-char hex).

    Returns (salt_bytes, persistent, status). When the salt file cannot be safely read,
    repaired, or created, falls back to a stable in-memory key with persistent=False so
    collection succeeds without polluting persistent state files.
    """
    path = salt_file_path(salt_file)
    if path is None:
        return _select_fallback_salt(None, fallback_salt), False, 'unreadable'

    parent_status, _ = _inspect_safe_parent(path.parent)
    if parent_status == 'unsafe':
        return _select_fallback_salt(path, fallback_salt), False, 'symlink'

    if parent_status == 'ok':
        status, existing = _read_salt_file(path)
        if status in ('ok', 'permissions_repaired'):
            return existing, True, status
        if status != 'missing':
            return _select_fallback_salt(path, fallback_salt), False, status

    existing_info = None
    if check_existing:
        existing_info = _inspect_existing_persistent_data(state_dir=state_dir, history_file=history_file)
        if isinstance(existing_out, dict):
            existing_out.update(existing_info)
    had_existing = bool(existing_info and existing_info['has_data'])

    if not _validate_safe_parent(path.parent, create=True):
        return _select_fallback_salt(path, fallback_salt), False, 'unreadable'

    salt_bytes = secrets.token_bytes(SALT_BYTES)
    payload = salt_bytes.hex().encode('ascii')
    flags = os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | os.O_WRONLY
    tmp_path = None
    fd = None
    try:
        for _ in range(8):
            candidate = path.parent / f'.{path.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp'
            try:
                fd = os.open(candidate, flags, 0o600)
                tmp_path = candidate
                break
            except FileExistsError:
                continue
        if fd is None or tmp_path is None:
            return _select_fallback_salt(path, fallback_salt), False, 'unreadable'

        os.fchmod(fd, 0o600)
        view = memoryview(payload)
        written = 0
        while written < len(payload):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError('short write')
            written += n
        os.fsync(fd)
        os.close(fd)
        fd = None

        try:
            os.link(tmp_path, path)
        except FileExistsError:
            r_status, existing = _read_salt_file(path)
            if r_status in ('ok', 'permissions_repaired'):
                return existing, True, r_status
            err_status = r_status if r_status != 'missing' else 'unreadable'
            return _select_fallback_salt(path, fallback_salt), False, err_status
        return salt_bytes, True, ('recreated' if had_existing else 'created')
    except OSError:
        return _select_fallback_salt(path, fallback_salt), False, 'unreadable'
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def load_or_create_salt(salt_file=None):
    """Load or atomically create a 32-byte per-device HMAC salt, returning (salt_bytes, persistent)."""
    salt_bytes, persistent, _ = resolve_salt(salt_file=salt_file)
    return salt_bytes, persistent


@contextmanager
def _use_salt(salt_bytes):
    global _ACTIVE_SALT
    prev = _ACTIVE_SALT
    _ACTIVE_SALT = salt_bytes
    try:
        yield salt_bytes
    finally:
        _ACTIVE_SALT = prev


@contextmanager
def _ensure_active_salt(salt_file=None):
    if _ACTIVE_SALT is not None and salt_file is None:
        yield _ACTIVE_SALT
        return
    salt_bytes, _ = load_or_create_salt(salt_file=salt_file)
    with _use_salt(salt_bytes):
        yield salt_bytes


def legacy_digest(s):
    """Legacy unsalted SHA-256 digest used in v1.2.0-v1.3.0 (in-memory migration lookup only)."""
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def digest(s, salt=None):
    """Per-device salted HMAC-SHA256 hex digest."""
    if salt is None:
        if _ACTIVE_SALT is not None:
            salt = _ACTIVE_SALT
        else:
            salt, _ = load_or_create_salt()
    return hmac.new(salt, s.encode('utf-8'), hashlib.sha256).hexdigest()


def _valid_token_str(token):
    return (isinstance(token, str) and bool(token.strip()) and token == token.strip()
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in token))


def _safe_read_file(path, limit):
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > limit:
            return None
        return path.read_bytes()
    except OSError:
        return None


def _check_expiry(expires, now=None):
    """Validate optional numeric expiry (seconds or milliseconds). Reject NaN/Inf/bool/expired."""
    if expires is None:
        return True
    if type(expires) not in (int, float) or not math.isfinite(expires):
        return False
    exp_sec = expires / 1000.0 if expires > 1e12 else float(expires)
    current = time.time() if now is None else now
    return math.isfinite(exp_sec) and exp_sec > current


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


def gemini_plan_fields(tier=None):
    """Allowlisted Gemini plan metadata only. Never expose raw strings."""
    if isinstance(tier, dict):
        candidates = [tier.get('id'), tier.get('name')]
    elif isinstance(tier, str):
        candidates = [tier]
    else:
        return {}
    for raw in candidates:
        if not isinstance(raw, str):
            continue
        norm = raw.strip().lower()
        if not norm:
            continue
        if 'ultra' in norm:
            return dict(geminiPlan='AI Ultra')
        if 'enterprise' in norm:
            return dict(geminiPlan='Enterprise')
        if 'business' in norm or 'standard' in norm or 'team' in norm:
            return dict(geminiPlan='Business')
        if 'pro' in norm:
            return dict(geminiPlan='AI Pro')
        if 'plus' in norm:
            return dict(geminiPlan='AI Plus')
        if 'free' in norm or 'legacy' in norm or 'individual' in norm:
            return dict(geminiPlan='Free')
    return {}


def _compact_slots(slots):
    return {k: idx for idx, (k, _) in enumerate(sorted(slots.items(), key=lambda item: item[1]))}


def _apply_slot_migration(slots, rows, migrated_out=None, service_prefix=''):
    changed = False
    needs_compact = False
    for row in rows:
        key = row['_hash']
        legacy = row.get('_legacy_hash')
        if legacy and legacy != key and legacy in slots:
            if key not in slots:
                slots[key] = slots.pop(legacy)
            else:
                slots.pop(legacy)
                needs_compact = True
            changed = True
            if migrated_out is not None:
                migrated_out.add(service_prefix + key)
    if needs_compact:
        slots = _compact_slots(slots)
    return slots, changed


def _load_slots_file(path):
    status, raw = _safe_read_regular_file(path, MAX_META_BYTES)
    if status == 'unsafe':
        return None, False
    if status == 'missing':
        return {}, True
    if status != 'ok':
        raise ValueError()
    slots = json.loads(raw)
    if (not isinstance(slots, dict) or any(type(i) is not int for i in slots.values())
            or sorted(slots.values()) != list(range(len(slots)))):
        raise ValueError()
    return slots, True


def service_slots(rows, path, *, writable=True, migrated_out=None, service_prefix=''):
    if not rows:
        return []
    if not writable:
        return list(rows)
    path = _valid_abs_path(path)
    if path is None:
        return list(rows)
    with _file_lock(path) as acquired:
        if not acquired:
            return list(rows)
        slots, ok = _load_slots_file(path)
        if not ok:
            return list(rows)
        slots, migrated = _apply_slot_migration(
            slots, rows, migrated_out=migrated_out, service_prefix=service_prefix)
        initial = len(slots)
        indexed = []
        for row in rows:
            key = row['_hash']
            indexed.append((slots.setdefault(key, len(slots)), row))
        if migrated or initial != len(slots):
            atomic(path, slots)
    return [row for _, row in sorted(indexed, key=lambda item: item[0])]


def _read_claude_account_ids(config_file):
    """Extract allowlisted (accountUuid, organizationUuid) from a Claude config file in memory."""
    raw = _safe_read_file(config_file, MAX_CLAUDE_CONFIG_BYTES)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    oa = data.get('oauthAccount')
    if not isinstance(oa, dict):
        return None
    au = oa.get('accountUuid')
    ou = oa.get('organizationUuid')
    au_val = au if isinstance(au, str) and bool(au.strip()) and au == au.strip() else None
    ou_val = ou if isinstance(ou, str) and bool(ou.strip()) and ou == ou.strip() else None
    if au_val is None and ou_val is None:
        return None
    return (au_val, ou_val)


def _extract_claude_oauth(raw, now=None, fallback_ids=None):
    """Parse local Claude Code OAuth credentials in memory. Never persist tokens."""
    if not isinstance(raw, dict):
        return None
    oauth = raw.get('claudeAiOauth')
    if not isinstance(oauth, dict):
        return None
    token = oauth.get('accessToken')
    if not _valid_token_str(token):
        return None
    if not _check_expiry(oauth.get('expiresAt'), now=now):
        return None
    au = oauth.get('accountUuid')
    ou = oauth.get('organizationUuid')
    au_ok = isinstance(au, str) and bool(au.strip()) and au == au.strip()
    ou_ok = isinstance(ou, str) and bool(ou.strip()) and ou == ou.strip()
    if fallback_ids is not None and (not au_ok or not ou_ok):
        fb_au, fb_ou = fallback_ids
        fb_au_ok = isinstance(fb_au, str) and bool(fb_au.strip()) and fb_au == fb_au.strip()
        fb_ou_ok = isinstance(fb_ou, str) and bool(fb_ou.strip()) and fb_ou == fb_ou.strip()
        if not au_ok and not ou_ok:
            if fb_au_ok:
                au, au_ok = fb_au, True
            if fb_ou_ok:
                ou, ou_ok = fb_ou, True
        elif au_ok and not ou_ok and fb_ou_ok and (not fb_au_ok or fb_au == au):
            ou, ou_ok = fb_ou, True
        elif ou_ok and not au_ok and fb_au_ok and (not fb_ou_ok or fb_ou == ou):
            au, au_ok = fb_au, True
    if au_ok and ou_ok:
        raw_id, has_identity = au + ':' + ou, True
    elif au_ok:
        raw_id, has_identity = 'claude-oauth:' + au, True
    elif ou_ok:
        raw_id, has_identity = 'claude-oauth-org:' + ou, True
    else:
        raw_id, has_identity = 'claude-oauth:local', False
    account_hash = digest(raw_id)
    legacy_hash = legacy_digest(raw_id)
    plan_fields = claude_plan_fields(oauth.get('rateLimitTier'), oauth.get('subscriptionType'))
    return dict(token=token, hash=account_hash, legacy_hash=legacy_hash,
                has_identity=has_identity, plan_fields=plan_fields)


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


def _read_claude_keychain(service_name, state_dir=None, now=None, fallback_ids=None):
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
            ['/usr/bin/security', 'find-generic-password', '-s', service_name],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, timeout=2)
        if probe.returncode != 0:
            return None
        secret = subprocess.run(
            ['/usr/bin/security', 'find-generic-password', '-s', service_name, '-w'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, timeout=3)
        if secret.returncode != 0:
            # Deny / locked keychain failure: back off to prevent repeated Keychain prompts.
            _record_keychain_backoff(backoff_file, current + 1800)
            return None
        if not secret.stdout or len(secret.stdout) > MAX_CRED_BYTES:
            return None
        return _extract_claude_oauth(
            json.loads(secret.stdout.decode('utf-8')), now=now, fallback_ids=fallback_ids)
    except subprocess.TimeoutExpired:
        _record_keychain_backoff(backoff_file, current + 1800)
        return None
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, UnicodeDecodeError):
        return None


def read_claude_oauth_credentials(home=None, state_dir=None, now=None):
    """Read local Claude Code OAuth token safely without blocking or leaking secrets."""
    root = HOME if home is None else home
    fallback_ids = _read_claude_account_ids(root / '.claude.json')
    claude_dir = root / '.claude'
    if not claude_dir.is_symlink() and claude_dir.is_dir():
        raw = _safe_read_file(claude_dir / '.credentials.json', MAX_CRED_BYTES)
        if raw is not None:
            try:
                creds = _extract_claude_oauth(json.loads(raw), now=now, fallback_ids=fallback_ids)
                if creds is not None:
                    return creds
            except (ValueError, TypeError):
                pass
    return _read_claude_keychain(
        'Claude Code-credentials', state_dir=state_dir, now=now, fallback_ids=fallback_ids)


def read_all_claude_oauth_credentials(home=None, state_dir=None, now=None):
    """Discover standalone Claude Code OAuth credentials across default and CLAUDE_CONFIG_DIR."""
    found = []
    seen = set()
    primary = read_claude_oauth_credentials(home=home, state_dir=state_dir, now=now)
    if primary is not None:
        seen.add(primary['hash'])
        found.append(primary)
    extra_dir = os.environ.get('CLAUDE_CONFIG_DIR', '').strip()
    if extra_dir:
        extra_path = Path(extra_dir)
        root = HOME if home is None else home
        try:
            if (extra_path.is_absolute() and not extra_path.is_symlink()
                    and extra_path.is_dir() and extra_path.resolve() != (root / '.claude').resolve()):
                # Only pair custom CLAUDE_CONFIG_DIR with its own .claude.json; never mix with ~/.claude.json.
                extra_ids = _read_claude_account_ids(extra_path / '.claude.json')
                creds = None
                raw = _safe_read_file(extra_path / '.credentials.json', MAX_CRED_BYTES)
                if raw is not None:
                    try:
                        creds = _extract_claude_oauth(json.loads(raw), now=now, fallback_ids=extra_ids)
                    except (ValueError, TypeError):
                        pass
                if creds is None:
                    resolved_str = str(extra_path.resolve())
                    kc_suffixes = []
                    for candidate_str in (resolved_str, extra_dir):
                        suffix = hashlib.sha256(candidate_str.encode()).hexdigest()[:8]
                        if suffix not in kc_suffixes:
                            kc_suffixes.append(suffix)
                    for suffix in kc_suffixes:
                        creds = _read_claude_keychain(
                            'Claude Code-credentials-' + suffix,
                            state_dir=state_dir, now=now, fallback_ids=extra_ids)
                        if creds is not None:
                            break
                if creds is not None and creds['hash'] not in seen:
                    seen.add(creds['hash'])
                    found.append(creds)
        except (OSError, ValueError, TypeError):
            pass
    return found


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
            raw = resp.read(MAX_META_BYTES)
        payload = json.loads(raw.decode('utf-8'))
        return payload if isinstance(payload, dict) else None
    except (urllib.error.URLError, urllib.error.HTTPError, http.client.HTTPException,
            OSError, ValueError, TypeError, TimeoutError):
        return None


def parse_claude_oauth_usage(payload, at, account_hash, plan_fields=None, legacy_hash=None):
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
    if legacy_hash:
        row['_legacy_hash'] = legacy_hash
    if isinstance(plan_fields, dict):
        for key in ('claudeTier', 'claudePlan'):
            if key in plan_fields:
                row[key] = plan_fields[key]
    return row


def current_claude_oauth(home=None, state_dir=None):
    """Fetch standalone local Claude Code account quota."""
    creds = read_claude_oauth_credentials(home=home, state_dir=state_dir)
    if creds is None:
        return None
    payload = fetch_claude_oauth_usage(creds['token'])
    if payload is None:
        return None
    return parse_claude_oauth_usage(
        payload, time.time(), creds['hash'], creds.get('plan_fields'),
        legacy_hash=creds.get('legacy_hash'))


def current_claude_accounts(home=None, state_dir=None, skip_hashes=None, require_identity=False):
    rows = []
    skipped = skip_hashes or set()
    for creds in read_all_claude_oauth_credentials(home=home, state_dir=state_dir):
        if creds['hash'] in skipped:
            continue
        if require_identity and not creds.get('has_identity', True):
            continue
        payload = fetch_claude_oauth_usage(creds['token'])
        if payload is None:
            continue
        row = parse_claude_oauth_usage(
            payload, time.time(), creds['hash'], creds.get('plan_fields'),
            legacy_hash=creds.get('legacy_hash'))
        if row is not None:
            rows.append(row)
    return rows


def _jwt_subject_hashes(id_token):
    """Extract stable (hmac_hash, legacy_hash) from a JWT payload in memory. Never return raw claims."""
    if not isinstance(id_token, str):
        return None
    parts = id_token.split('.')
    if len(parts) != 3 or not parts[1]:
        return None
    try:
        padded = parts[1] + '=' * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8'))
        if not isinstance(claims, dict):
            return None
        for key in ('sub', 'email'):
            val = claims.get(key)
            if isinstance(val, str) and val.strip():
                raw = 'gemini-jwt-' + key + ':' + val.strip().lower()
                return digest(raw), legacy_digest(raw)
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    return None


def _jwt_subject_hash(id_token):
    """Extract a stable hashed identity from a JWT payload in memory. Never return raw claims."""
    pair = _jwt_subject_hashes(id_token)
    return pair[0] if pair is not None else None


def _read_gemini_active_account_hashes(gemini_dir):
    raw = _safe_read_file(gemini_dir / 'google_accounts.json', MAX_META_BYTES)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        active = data.get('active') if isinstance(data, dict) else None
        if isinstance(active, str) and active.strip():
            raw_id = 'gemini-account:' + active.strip().lower()
            return digest(raw_id), legacy_digest(raw_id)
    except (ValueError, TypeError):
        pass
    return None


def _read_gemini_active_account_hash(gemini_dir):
    pair = _read_gemini_active_account_hashes(gemini_dir)
    return pair[0] if pair is not None else None


def _extract_gemini_oauth(raw, now=None, active_account_hash=None, active_account_legacy_hash=None):
    """Parse local Gemini CLI OAuth credentials in memory. Never persist or expose tokens."""
    if not isinstance(raw, dict):
        return None
    token = raw.get('access_token')
    if not _valid_token_str(token):
        return None
    expires = raw.get('expiry_date')
    if expires is None:
        expires = raw.get('expires_at')
    if expires is None:
        expires = raw.get('expiresAt')
    if not _check_expiry(expires, now=now):
        return None
    jwt_pair = _jwt_subject_hashes(raw.get('id_token'))
    if jwt_pair:
        account_hash, legacy_hash, has_identity = jwt_pair[0], jwt_pair[1], True
    elif active_account_hash:
        account_hash, legacy_hash, has_identity = active_account_hash, active_account_legacy_hash, True
    else:
        raw_local = 'gemini-oauth:local'
        account_hash, legacy_hash, has_identity = digest(raw_local), legacy_digest(raw_local), False
    return dict(token=token, hash=account_hash, legacy_hash=legacy_hash, has_identity=has_identity)


def read_gemini_oauth_credentials(home=None, now=None):
    """Read local Gemini CLI OAuth credentials safely (no symlinks, size cap, expiry/NaN guard)."""
    root = HOME if home is None else home
    gemini_dir = root / '.gemini'
    if gemini_dir.is_symlink() or not gemini_dir.is_dir():
        return None
    raw = _safe_read_file(gemini_dir / 'oauth_creds.json', MAX_CRED_BYTES)
    if raw is None:
        return None
    try:
        active_pair = _read_gemini_active_account_hashes(gemini_dir)
        active_hash = active_pair[0] if active_pair is not None else None
        active_legacy = active_pair[1] if active_pair is not None else None
        return _extract_gemini_oauth(
            json.loads(raw), now=now,
            active_account_hash=active_hash,
            active_account_legacy_hash=active_legacy)
    except (ValueError, TypeError):
        return None


def _post_json(url, token, body, timeout=8):
    data = json.dumps(body, allow_nan=False).encode('utf-8')
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            'Authorization': 'Bearer ' + token,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': 'gemini-cli/1.0.0',
        },
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, 'status', 200) != 200:
                return None, getattr(resp, 'status', 0)
            raw = resp.read(MAX_META_BYTES)
        payload = json.loads(raw.decode('utf-8'))
        return (payload if isinstance(payload, dict) else None), 200
    except urllib.error.HTTPError as exc:
        return None, getattr(exc, 'code', 0)
    except (urllib.error.URLError, http.client.HTTPException,
            OSError, ValueError, TypeError, TimeoutError):
        return None, 0


def fetch_gemini_oauth_quota(token, timeout=8):
    """Read-only POST to Google Code Assist standard endpoints for Gemini CLI quota."""
    deadline = time.monotonic() + timeout
    load_body = dict(metadata=dict(
        ideType='IDE_UNSPECIFIED',
        platform='PLATFORM_UNSPECIFIED',
        pluginType='GEMINI',
    ))
    load_resp, status = _post_json(
        'https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist',
        token, load_body, timeout=timeout)
    if status in (0, 401, 403):
        return None
    project_id = None
    plan_fields = {}
    if isinstance(load_resp, dict):
        proj = load_resp.get('cloudaicompanionProject')
        if isinstance(proj, str) and proj.strip():
            project_id = proj.strip()
        elif isinstance(proj, dict) and isinstance(proj.get('id'), str) and proj['id'].strip():
            project_id = proj['id'].strip()
        plan_fields = gemini_plan_fields(load_resp.get('currentTier') or load_resp.get('userTier'))
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None
    quota_body = dict(project=project_id) if project_id else {}
    quota_resp, _ = _post_json(
        'https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota',
        token, quota_body, timeout=remaining)
    if quota_resp is None:
        return None
    proj_raw = ('gemini-project:' + project_id) if project_id else None
    return dict(
        payload=quota_resp,
        project_hash=digest(proj_raw) if proj_raw else None,
        legacy_project_hash=legacy_digest(proj_raw) if proj_raw else None,
        plan_fields=plan_fields,
    )


def _pick_conservative(candidates):
    if not candidates:
        return None
    return min(candidates, key=lambda w: (w['left'], -(w['reset'] if w['reset'] is not None else -1)))


def parse_gemini_oauth_quota(payload, at, account_hash, plan_fields=None, legacy_hash=None):
    """Keep only allowlisted Gemini quota windows and plan metadata."""
    if not isinstance(payload, dict):
        return None
    short_candidates = []
    week_candidates = []

    def inspect_bucket(bucket):
        if not isinstance(bucket, dict):
            return
        frac = bucket.get('remainingFraction')
        if not number(frac, 1.0):
            return
        model_id = bucket.get('modelId')
        if isinstance(model_id, str):
            m_low = model_id.strip().lower()
            if any(other in m_low for other in ('claude', 'gpt', 'openai', 'anthropic')):
                return
        used = round((1.0 - float(frac)) * 100.0, 9)
        item = window(used, epoch(bucket.get('resetTime')))
        if item is None:
            return
        hints = ' '.join(str(bucket.get(k) or '') for k in ('window', 'bucketId', 'displayName')).lower()
        if 'week' in hints or '7d' in hints:
            week_candidates.append(item)
        else:
            short_candidates.append(item)

    groups = payload.get('groups')
    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict):
                continue
            gname = str(group.get('displayName') or group.get('name') or '').lower()
            if gname and 'gemini' not in gname:
                continue
            gbuckets = group.get('buckets')
            if isinstance(gbuckets, list):
                for b in gbuckets:
                    inspect_bucket(b)
    buckets = payload.get('buckets')
    if isinstance(buckets, list):
        for b in buckets:
            inspect_bucket(b)

    short = _pick_conservative(short_candidates)
    week = _pick_conservative(week_candidates)
    if short is None and week is None:
        return None
    row = dict(at=at, service='Gemini', sourceLabel='Gemini CLI',
               _hash=account_hash, short=short, week=week)
    if legacy_hash:
        row['_legacy_hash'] = legacy_hash
    if isinstance(plan_fields, dict) and 'geminiPlan' in plan_fields:
        row['geminiPlan'] = plan_fields['geminiPlan']
    return row


def current_gemini_oauth(home=None, now=None):
    """Fetch standalone local Gemini CLI account quota."""
    creds = read_gemini_oauth_credentials(home=home, now=now)
    if creds is None:
        return None
    fetched = fetch_gemini_oauth_quota(creds['token'])
    if fetched is None:
        return None
    account_hash = creds['hash']
    legacy_hash = creds.get('legacy_hash')
    if not creds.get('has_identity') and fetched.get('project_hash'):
        account_hash = fetched['project_hash']
        legacy_hash = fetched.get('legacy_project_hash')
    return parse_gemini_oauth_quota(
        fetched['payload'], time.time(), account_hash, fetched.get('plan_fields'),
        legacy_hash=legacy_hash)


LEADING_CONTAINERS = frozenset({
    'workspaces', 'workspace', 'projects', 'project', 'repos', 'repo',
    'src', 'dev', 'code', 'work', 'desktop', 'documents', 'downloads',
    'orca', 'bots', 'github', 'gitlab', 'git', 'home', 'users', 'private', 'var', 'tmp',
})


def model_label(model, provider):
    if not isinstance(model, str):
        return None
    raw = model.strip().lower()
    if provider is True:
        provider = 'claude'
    elif provider is False:
        provider = 'codex'
    if provider == 'codex':
        if raw == 'gpt-6.3-astra':
            return 'Astra 6.3'
        if raw.startswith('gpt-5'):
            return 'GPT-5'
        if raw.startswith('gpt-'):
            return 'GPT'
        if raw.startswith(('o3', 'o4')):
            return raw[:2].upper()
        return None
    if provider == 'gemini':
        if raw.startswith('gemini-2.5-pro'):
            return 'Gemini 2.5 Pro'
        if raw.startswith('gemini-2.5-flash-lite'):
            return 'Gemini 2.5 Flash-Lite'
        if raw.startswith('gemini-2.5-flash'):
            return 'Gemini 2.5 Flash'
        if raw.startswith('gemini-2.0-flash-lite'):
            return 'Gemini 2.0 Flash-Lite'
        if raw.startswith('gemini-2.0-flash'):
            return 'Gemini 2.0 Flash'
        if raw.startswith(('gemini-3.5-pro', 'gemini-3-5-pro')):
            return 'Gemini 3.5 Pro'
        if raw.startswith(('gemini-3.5-flash', 'gemini-3-5-flash')):
            return 'Gemini 3.5 Flash'
        if raw.startswith(('gemini-3-pro', 'gemini-3.0-pro')):
            return 'Gemini 3 Pro'
        if raw.startswith(('gemini-3-flash', 'gemini-3.0-flash')):
            return 'Gemini 3 Flash'
        if 'gemini' in raw:
            return 'Gemini'
        return None
    known = {
        'claude-fable-5-2': 'Fable 5.2',
        'claude-opus-5-6': 'Opus 5.6',
        'claude-sonnet-5-6': 'Sonnet 5.6',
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


def project_from_gemini_dir(proj_dir, current_user=None):
    """Resolve a safe basename project name for a ~/.gemini/tmp/<dir> folder."""
    raw_root = _safe_read_file(proj_dir / '.project_root', 4096)
    if raw_root is not None:
        try:
            lines = raw_root.decode('utf-8').splitlines()
            text = lines[0].strip() if lines else ''
            if text.startswith('/'):
                # Explicit absolute .project_root is authoritative; never bypass privacy rejection via proj_dir.name.
                return project_from_cwd(text, current_user=current_user)
        except UnicodeDecodeError:
            pass
    slug = proj_dir.name
    if re.fullmatch(r'[0-9a-fA-F]{64}', slug):
        return None
    blocked = {current_user.lower()} if isinstance(current_user, str) and current_user else set()
    return sanitize_candidate(slug, blocked)


def safe_project_name(cwd, dir_name, session_hash, current_user=None):
    user = HOME.name if current_user is None else current_user
    name = project_from_cwd(cwd, current_user=user)
    if name:
        return name
    name = project_from_claude_dir(dir_name, current_user=user)
    if name:
        return name
    return '세션 ' + session_hash[:8]


def _normalize_gemini_tokens(msg):
    """Extract and validate Gemini token counts from CLI `tokens` or API `usageMetadata`."""
    def opt_count(mapping, key):
        val = mapping.get(key)
        return 0 if val is None else val

    raw = msg.get('tokens')
    if isinstance(raw, dict) and 'input' in raw and 'output' in raw:
        fields = {
            'input_tokens': raw.get('input'),
            'output_tokens': raw.get('output'),
            'cached_input_tokens': opt_count(raw, 'cached'),
            'thoughts_tokens': opt_count(raw, 'thoughts'),
            'tool_tokens': opt_count(raw, 'tool'),
        }
    else:
        meta = msg.get('usageMetadata')
        if not isinstance(meta, dict):
            return None
        if 'promptTokenCount' not in meta or 'candidatesTokenCount' not in meta:
            return None
        fields = {
            'input_tokens': meta.get('promptTokenCount'),
            'output_tokens': meta.get('candidatesTokenCount'),
            'cached_input_tokens': opt_count(meta, 'cachedContentTokenCount'),
            'thoughts_tokens': opt_count(meta, 'thoughtsTokenCount'),
            'tool_tokens': opt_count(meta, 'toolUsePromptTokenCount'),
        }
    for val in fields.values():
        if type(val) is not int or not 0 <= val <= 10**10:
            return None
    if fields['cached_input_tokens'] > fields['input_tokens']:
        return None
    return fields


def price(model, u):
    def count(data, key, default=None):
        n = data.get(key, default) if default is not None else data[key]
        if type(n) != int or not 0 <= n <= 10**10:
            raise ValueError()
        return n
    try:
        if not isinstance(model, str):
            return None
        raw = model.strip().lower()
        i, o = count(u, 'input_tokens'), count(u, 'output_tokens')
        if raw == 'gpt-6.3-astra':
            c = count(u, 'cached_input_tokens')
            if c > i or u.get('cache_write_input_tokens', 0) != 0:
                return None
            a, b, r = (8, 40, .4) if i <= 272000 else (16, 60, .8)
            return ((i - c) * a + o * b + c * r) / 1e6
        if raw.startswith('gemini-'):
            c = count(u, 'cached_input_tokens', 0)
            th = count(u, 'thoughts_tokens', 0)
            tl = count(u, 'tool_tokens', 0)
            if c > i:
                return None
            prompt = i + tl
            if raw == 'gemini-2.5-pro' or raw.startswith('gemini-2.5-pro-'):
                a, b, r = (1.25, 10.0, 0.125) if prompt <= 200000 else (2.50, 15.0, 0.25)
            elif raw == 'gemini-2.5-flash-lite' or raw.startswith('gemini-2.5-flash-lite-'):
                a, b, r = (0.10, 0.40, 0.01)
            elif raw == 'gemini-2.5-flash' or raw.startswith('gemini-2.5-flash-'):
                a, b, r = (0.30, 2.50, 0.03)
            elif raw == 'gemini-2.0-flash-lite' or raw.startswith('gemini-2.0-flash-lite-'):
                if c > 0:
                    return None
                a, b, r = (0.075, 0.30, 0.0)
            elif raw == 'gemini-2.0-flash' or raw.startswith('gemini-2.0-flash-'):
                a, b, r = (0.10, 0.40, 0.025)
            else:
                return None
            return ((i - c + tl) * a + (o + th) * b + c * r) / 1e6
        c = count(u, 'cache_read_input_tokens')
        w = count(u, 'cache_creation_input_tokens')
        haiku = (.1, .5, .01) if i + c + w <= 100000 else (.5, 2.5, .05)
        a, b, r = {'claude-fable-5-2': (8, 40, .2), 'claude-opus-5-6': (4, 20, .2), 'claude-sonnet-5-6': (2, 10, .1),
                   'claude-haiku-5-5': haiku, 'claude-opus-5-5': (4, 20, .2), 'claude-sonnet-5-5': (2, 10, .1),
                   'claude-opus-5': (5, 25, .5), 'claude-opus-4-8': (5, 25, .5),
                   'claude-sonnet-4-6': (3, 15, .3)}[raw]
        hour = count(u['cache_creation'], 'ephemeral_1h_input_tokens') if w else 0
        if w and hour + count(u['cache_creation'], 'ephemeral_5m_input_tokens') != w:
            return None
        return (a * (i + 1.25 * (w - hour) + 2 * hour) + b * o + c * r) / 1e6
    except (KeyError, ValueError, TypeError):
        return None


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
    stats[provider + '_events'] += 1
    if amount is None:
        stats[provider + '_excluded'] += 1
        return
    stats[provider + '_usd'] += amount
    stats[provider + '_output'] += u['output_tokens']
    if provider == 'codex':
        stats['codex_uncached'] += u['input_tokens'] - u['cached_input_tokens']
        stats['codex_read'] += u['cached_input_tokens']
    elif provider == 'gemini':
        stats['gemini_uncached'] += u['input_tokens'] - u.get('cached_input_tokens', 0) + u.get('tool_tokens', 0)
        stats['gemini_read'] += u.get('cached_input_tokens', 0)
        stats['gemini_thoughts'] += u.get('thoughts_tokens', 0)
    else:
        stats['claude_uncached'] += u['input_tokens']
        stats['claude_read'] += u['cache_read_input_tokens']
        w = u['cache_creation_input_tokens']
        h = u['cache_creation']['ephemeral_1h_input_tokens'] if w else 0
        stats['claude_write_5m'] += w - h
        stats['claude_write_1h'] += h


def token_count(provider, counts):
    if provider is True:
        provider = 'claude'
    elif provider is False:
        provider = 'codex'
    if provider == 'gemini':
        keys = ('input_tokens', 'output_tokens', 'thoughts_tokens', 'tool_tokens')
        if any(type(counts.get(k, 0)) is not int or not 0 <= counts.get(k, 0) <= 10**10 for k in keys):
            return None
        return sum(counts.get(k, 0) for k in keys)
    # Codex input already contains cache hits. Claude's cache fields are disjoint.
    keys = ['input_tokens', 'output_tokens']
    if provider == 'claude':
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


def _quota_account_hashes(payload, limits):
    # Optional per-observation evidence only. A creator can differ after resume.
    value = limits.get('account_id')
    if (isinstance(value, str) and value.strip() and value == value.strip()
            and payload.get('account_id', value) == value):
        return digest(value), legacy_digest(value)
    return None, None


def quota_account(payload, limits):
    return _quota_account_hashes(payload, limits)[0]


def scan(home, now, audit=None, sessions_out=None):
    with _ensure_active_salt():
        return _scan_impl(home, now, audit=audit, sessions_out=sessions_out)


def _scan_impl(home, now, audit=None, sessions_out=None):
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    period = now.date() - dt.timedelta(days=83)
    cutoff = dt.datetime.combine(period, dt.time.min, tzinfo=now.tzinfo).timestamp()
    thirty_days_ago = now.timestamp() - 30 * 86400
    current_user = home.name
    records, quotas, quota_times, codex_legacy = {}, {}, {}, {}
    claude_session_names, codex_session_names, gemini_session_names = {}, {}, {}
    readings = []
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
            audit[provider + '_before_events'] += 1
            if value is not None:
                audit[provider + '_before_usd'] += value

    def provider_of(key):
        tag = key[0]
        if tag == 'a':
            return 'claude'
        if tag == 'g':
            return 'gemini'
        return 'codex'

    def record(key, when, name, counts, sess=None):
        provider = provider_of(key)
        amount = price(name, counts)
        if audit is not None and when >= today:
            if key in records and records[key][2] is not None:
                audit.subtract(records[key][2])
            stats = Counter()
            audit_counts(stats, provider, counts, amount)
            audit.update(stats)
        else:
            stats = None
        records[key] = when, amount, stats, token_count(provider, counts), sess, model_label(name, provider)

    for root in ('.claude/projects', '.codex/sessions', '.codex/archived_sessions'):
        claude = root.startswith('.claude')
        root_path = home / root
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
                if file.is_symlink():
                    continue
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
                                limits = p.get('rate_limits')
                                account, legacy_account = _quota_account_hashes(p, limits) if isinstance(limits, dict) else (None, None)
                                if account is not None and legacy_account is not None:
                                    codex_legacy[account] = legacy_account
                                info = p.get('info')
                                totals = info.get('total_token_usage') if isinstance(info, dict) else None
                                total = totals.get('total_tokens') if isinstance(totals, dict) else None
                                key = ('o', session, total) if session and type(total) is int and total > 0 else None
                                if (session and t >= quota_start and isinstance(limits, dict)
                                        and limits.get('limit_id') == 'codex'):
                                    readings.append((instant, account, quota(limits, t)))
                                if key is None:
                                    continue
                                if t < cutoff:
                                    baseline[session] = max(baseline.get(session, 0), total)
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
                                candidates.append((instant, key, model, counts))
                        except (ValueError, TypeError, AttributeError, KeyError):
                            continue
            except OSError:
                continue

    # Scan Gemini CLI local chat logs (~/.gemini/tmp/*/chats/*.json & *.jsonl)
    gemini_tmp = home / '.gemini/tmp'
    if gemini_tmp.is_dir() and not gemini_tmp.is_symlink():
        try:
            proj_dirs = sorted(gemini_tmp.iterdir(), key=lambda p: p.name)
        except OSError:
            proj_dirs = []
        for proj_dir in proj_dirs:
            if proj_dir.is_symlink() or not proj_dir.is_dir():
                continue
            chats_dir = proj_dir / 'chats'
            if chats_dir.is_symlink() or not chats_dir.is_dir():
                continue
            dir_project = project_from_gemini_dir(proj_dir, current_user=current_user)
            try:
                chat_files = [
                    f for f in chats_dir.rglob('*')
                    if not f.is_symlink() and f.is_file() and f.suffix in ('.json', '.jsonl')
                ]
            except OSError:
                chat_files = []
            for file in chat_files:
                try:
                    st = file.stat()
                    if st.st_mtime < cutoff or st.st_size > MAX_SESSION_BYTES:
                        continue
                except OSError:
                    continue

                def ingest_gemini_msg(msg, s_hash, default_model=None, cwd_hint=None):
                    if not isinstance(msg, dict):
                        return
                    mtype = str(msg.get('type') or '').lower()
                    role = str(msg.get('role') or '').lower()
                    if mtype not in ('gemini', 'model') and role != 'model':
                        return
                    counts = _normalize_gemini_tokens(msg)
                    if counts is None:
                        return
                    t = epoch(msg.get('timestamp'))
                    if not t or t < cutoff or t > now.timestamp():
                        return
                    m_name = msg.get('model') if isinstance(msg.get('model'), str) else default_model
                    raw_cwd = cwd_hint if isinstance(cwd_hint, str) and cwd_hint.strip() else msg.get('cwd')
                    if isinstance(raw_cwd, str) and raw_cwd.strip():
                        cname = project_from_cwd(raw_cwd, current_user=current_user)
                        gemini_session_names[s_hash] = cname if cname else None
                    elif s_hash not in gemini_session_names and dir_project:
                        gemini_session_names[s_hash] = dir_project
                    msg_id = msg.get('id')
                    if isinstance(msg_id, str) and msg_id.strip():
                        key = ('g', s_hash, msg_id.strip())
                    else:
                        key = ('g', s_hash, str(msg.get('timestamp')), str(m_name or ''),
                               counts['input_tokens'], counts['output_tokens'],
                               counts['cached_input_tokens'], counts['thoughts_tokens'], counts['tool_tokens'])
                    before('gemini', t, m_name, counts)
                    if key in records and audit is not None and t >= today:
                        audit['gemini_duplicates'] += 1
                    if key not in records or records[key][0] <= t:
                        record(key, t, m_name, counts, sess=s_hash)

                if file.suffix == '.json':
                    raw_bytes = _safe_read_file(file, MAX_SESSION_BYTES)
                    if raw_bytes is None:
                        continue
                    try:
                        doc = json.loads(raw_bytes)
                        if not isinstance(doc, dict):
                            continue
                        raw_sid = doc.get('sessionId')
                        s_hash = (digest(raw_sid.strip()) if isinstance(raw_sid, str) and raw_sid.strip()
                                  else digest('gemini-file:' + proj_dir.name + ':' + file.stem))
                        cwd_hint = doc.get('cwd') or doc.get('projectRoot')
                        default_model = doc.get('model') if isinstance(doc.get('model'), str) else None
                        msgs = doc.get('messages')
                        if isinstance(msgs, list):
                            for msg in msgs:
                                ingest_gemini_msg(msg, s_hash, default_model=default_model, cwd_hint=cwd_hint)
                    except (ValueError, TypeError, AttributeError):
                        continue
                else:
                    try:
                        s_hash = digest('gemini-file:' + proj_dir.name + ':' + file.stem)
                        cwd_hint = None
                        default_model = None
                        with file.open('rb') as stream:
                            for line in stream:
                                try:
                                    entry = json.loads(line)
                                    if not isinstance(entry, dict):
                                        continue
                                    raw_sid = entry.get('sessionId')
                                    if isinstance(raw_sid, str) and raw_sid.strip():
                                        s_hash = digest(raw_sid.strip())
                                    if isinstance(entry.get('cwd'), str):
                                        cwd_hint = entry['cwd']
                                    elif isinstance(entry.get('projectRoot'), str):
                                        cwd_hint = entry['projectRoot']
                                    if isinstance(entry.get('model'), str) and entry.get('type') not in ('gemini', 'model'):
                                        default_model = entry['model']
                                    ingest_gemini_msg(entry, s_hash, default_model=default_model, cwd_hint=cwd_hint)
                                except (ValueError, TypeError, AttributeError):
                                    continue
                    except OSError:
                        continue

    for instant, account, row in readings:
        if account not in quota_times or instant > quota_times[account]:
            quotas[account], quota_times[account] = row, instant
        elif instant == quota_times[account]:
            previous = quotas[account]
            for name in ('short', 'week'):
                if previous.get(name) != row.get(name):
                    previous.pop(name, None)

    high, increases, groups = baseline.copy(), {}, {}
    accepted = []
    for instant, key, model, counts in sorted(candidates, key=lambda c: (c[0], c[1][2])):
        _, session, total = key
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
            provider = provider_of(key)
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
        names_by_provider = {
            'claude': claude_session_names,
            'codex': codex_session_names,
            'gemini': gemini_session_names,
        }
        for (provider, sess), acc in acc_map.items():
            if acc['models']:
                best_model = min(
                    acc['models'].items(),
                    key=lambda item: (-item[1], 0 if item[0] == acc['latest_model'] else 1, item[0])
                )[0]
            else:
                best_model = acc['latest_model']
            proj = names_by_provider[provider].get(sess) or ('세션 ' + sess[:8])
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
        (dict(quotas[k], _hash=k, _legacy_hash=codex_legacy[k]) if k in codex_legacy
         else dict(quotas[k], _hash=k)) if k else dict(quotas[k], accountUnverified=True)
        for k in sorted(quotas, key=lambda key: (key is None, key))]


def cli_environment(binary):
    # Finder launches with a minimal PATH. Prefer the existing local mise install.
    node = HOME / '.local/share/mise/installs/node'
    bins = []
    try:
        if node.is_dir():
            bins = sorted(node.glob('*/bin'), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        bins = []
    paths = [str(p) for p in bins if (p / binary).is_file()]
    env = os.environ.copy()
    env['PATH'] = os.pathsep.join(paths + [
        str(HOME / '.local/share/mise/shims'),
        str(HOME / '.local/bin'),
        '/opt/homebrew/bin',
        '/usr/local/bin',
        '/usr/bin',
        '/bin',
    ] + [p for p in env.get('PATH', '').split(os.pathsep) if os.path.isabs(p)])
    if binary == 'codex':
        env['PATH'] += os.pathsep + '/Applications/Codex.app/Contents/Resources'
    return env


def find_teamai(env=None):
    """Safely locate optional `teamai` CLI across PATH, Homebrew, ~/.local/bin, and mise Node."""
    search_env = cli_environment('teamai') if env is None else env
    seen = set()
    for raw_dir in search_env.get('PATH', '').split(os.pathsep):
        if not raw_dir or not os.path.isabs(raw_dir) or raw_dir in seen:
            continue
        seen.add(raw_dir)
        dir_path = Path(raw_dir)
        cand = dir_path / 'teamai'
        try:
            if not cand.exists():
                continue
            if dir_path.stat().st_mode & 0o002:
                continue
            if dir_path.resolve(strict=True).stat().st_mode & 0o002:
                continue
            resolved = cand.resolve(strict=True)
            st = resolved.stat()
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_mode & 0o002:
                continue
            if resolved.parent.stat().st_mode & 0o002:
                continue
            if not os.access(resolved, os.X_OK):
                continue
            return str(cand)
        except (OSError, RuntimeError):
            continue
    return None


def _kill_process_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=2)
    except (subprocess.SubprocessError, OSError):
        pass


def fetch_teamai_usage(timeout=12):
    """Optional, non-blocking read-only TeamAI query with strict full email redaction."""
    proc = None
    try:
        env = cli_environment('teamai')
        binary = find_teamai(env)
        if not binary:
            return None
        deadline = time.monotonic() + timeout
        proc = subprocess.Popen(
            [binary, 'usage', '--json', '--redact', 'full'],
            cwd='/',
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )
        chunks = bytearray()
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise subprocess.TimeoutExpired([binary, 'usage'], timeout)
            ready, _, _ = select.select([proc.stdout], [], [], left)
            if not ready:
                raise subprocess.TimeoutExpired([binary, 'usage'], timeout)
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                break
            if len(chunks) + len(chunk) > MAX_TEAMAI_BYTES:
                _kill_process_group(proc)
                return None
            chunks.extend(chunk)
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired([binary, 'usage'], timeout)
        if proc.wait(timeout=left) != 0 or not chunks:
            return None
        payload = json.loads(chunks.decode('utf-8'))
        return payload if isinstance(payload, dict) else None
    except subprocess.TimeoutExpired:
        if proc is not None:
            _kill_process_group(proc)
        return None
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, UnicodeDecodeError):
        if proc is not None and proc.poll() is None:
            _kill_process_group(proc)
        return None
    finally:
        if proc is not None and proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass


def parse_teamai_usage(payload):
    """Parse dynamic N Claude accounts and optional Gemini quota from TeamAI output.

    TeamAI Codex entries are intentionally ignored; Codex is collected exclusively from
    the local Codex CLI and local session logs. Never retain emails, labels, or raw IDs.
    """
    if not isinstance(payload, dict):
        return [], None, set()
    claude_rows = []
    dedup_hashes = set()
    providers = payload.get('providers')
    claude_section = providers.get('claude') if isinstance(providers, dict) else None
    accounts = claude_section.get('accounts') if isinstance(claude_section, dict) else None
    if isinstance(accounts, list):
        id_counts = Counter(
            a.get('id') for a in accounts
            if isinstance(a, dict) and isinstance(a.get('id'), str)
        )
        for a in accounts:
            if not isinstance(a, dict):
                continue
            aid = a.get('id')
            if (not isinstance(aid, str) or not aid.strip() or aid != aid.strip()
                    or id_counts[aid] != 1 or a.get('enabled') is False
                    or a.get('error') or a.get('measureError')):
                continue
            w = a.get('windows')
            if not isinstance(w, dict):
                continue
            at = epoch(a.get('measuredAt'))
            if at is None:
                continue
            short = team_window(w, '5h')
            week = team_window(w, '7d')
            if short is None and week is None:
                continue
            h = digest(aid)
            legacy_h = legacy_digest(aid)
            row = dict(at=at, service='Claude', _hash=h, _legacy_hash=legacy_h, short=short, week=week)
            row.update(claude_plan_fields(a.get('plan'), a.get('subscriptionType')))
            claude_rows.append(row)
            dedup_hashes.add(h)
            if ':' in aid:
                au, ou = aid.split(':', 1)
                if au.strip() and au == au.strip():
                    dedup_hashes.add(digest('claude-oauth:' + au))
                if ou.strip() and ou == ou.strip():
                    dedup_hashes.add(digest('claude-oauth-org:' + ou))
            else:
                dedup_hashes.add(digest('claude-oauth:' + aid))

    gemini_row = None
    g = payload.get('gemini')
    if not isinstance(g, dict) and isinstance(providers, dict):
        g = providers.get('gemini')
    if isinstance(g, dict) and not g.get('measureError') and not g.get('error'):
        g_at = epoch(g.get('measuredAt'))
        groups = g.get('groups')
        if g_at is not None and isinstance(groups, list):
            matches = [
                item['windows'] for item in groups
                if isinstance(item, dict) and item.get('name') == 'Gemini Models'
                and isinstance(item.get('windows'), dict)
            ]
            if len(matches) == 1:
                w = matches[0]
                short = team_window(w, '5h')
                week = team_window(w, 'weekly')
                if week is None:
                    week = team_window(w, '7d')
                if short is not None or week is not None:
                    gemini_row = dict(at=g_at, service='Gemini',
                                      _hash='models', short=short, week=week)
                    gemini_row.update(gemini_plan_fields(g.get('plan') or g.get('tier')))
    return claude_rows, gemini_row, dedup_hashes


def cli_quota(result, at):
    """Keep only one response's allowlisted fields. Never fill holes from logs."""
    if not isinstance(result, dict):
        return None
    account = result.get('accountId')
    limits = result.get('rateLimits')
    if (not isinstance(account, str) or not account.strip() or account != account.strip()
            or not isinstance(limits, dict) or limits.get('limitId') != 'codex'):
        return None
    row = dict(at=at, _hash=digest(account), _legacy_hash=legacy_digest(account), cliSnapshot=True)
    plans = {'free': 'Free', 'go': 'Go', 'plus': 'Plus', 'pro': 'Pro', 'team': 'Team',
             'business': 'Business', 'enterprise': 'Enterprise', 'edu': 'Edu'}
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
                proc.stdin.write(json.dumps(message).encode() + b'\n')

            def receive(request):
                while True:
                    while 10 not in pending:
                        left = deadline - time.monotonic()
                        if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                            raise TimeoutError()
                        chunk = os.read(proc.stdout.fileno(), 65536)
                        if not chunk or len(pending) + len(chunk) > MAX_CRED_BYTES:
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
                clientInfo=dict(name='usageboard', title='UsageBoard', version='1.1'), capabilities=None)))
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
    # Replace the entire matching row. No attribution of unverified observations
    # to this account, including during switches or when one window is absent.
    return [r for r in rows if '_hash' in r and r['_hash'] != current['_hash']] + [current]


def codex_slots(rows, path, bindings=None, base=0, legacy_bindings=None, *, writable=True, migrated_out=None):
    if not rows:
        return []
    if not writable:
        slots = {}
        for row in rows:
            key = row.pop('_hash')
            legacy = row.pop('_legacy_hash', None)
            row['slot'] = slots.setdefault(key, len(slots))
            if bindings is not None:
                bindings[base + row['slot']] = 'codex:' + key
            if legacy_bindings is not None and legacy and legacy != key:
                legacy_bindings['codex:' + key] = 'codex:' + legacy
        return sorted(rows, key=lambda row: row['slot'])
    path = _valid_abs_path(path)
    if path is None:
        return codex_slots(rows, path, bindings=bindings, base=base,
                           legacy_bindings=legacy_bindings, writable=False)
    with _file_lock(path) as acquired:
        if not acquired:
            return codex_slots(rows, path, bindings=bindings, base=base,
                               legacy_bindings=legacy_bindings, writable=False)
        slots, ok = _load_slots_file(path)
        if not ok:
            return codex_slots(rows, path, bindings=bindings, base=base,
                               legacy_bindings=legacy_bindings, writable=False)
        slots, migrated = _apply_slot_migration(
            slots, rows, migrated_out=migrated_out, service_prefix='codex:')
        initial = len(slots)
        planned = []
        for row in rows:
            key = row['_hash']
            legacy = row.get('_legacy_hash')
            slot_idx = slots.setdefault(key, len(slots))
            planned.append((row, key, legacy, slot_idx))
        if migrated or initial != len(slots):
            atomic(path, slots)
    for row, key, legacy, slot_idx in planned:
        row.pop('_hash', None)
        row.pop('_legacy_hash', None)
        row['slot'] = slot_idx
        if bindings is not None:
            bindings[base + slot_idx] = 'codex:' + key
        if legacy_bindings is not None and legacy and legacy != key:
            legacy_bindings['codex:' + key] = 'codex:' + legacy
    return sorted(rows, key=lambda row: row['slot'])


def load_registry(path):
    status, raw = _safe_read_regular_file(path, MAX_META_BYTES)
    if status == 'missing':
        return {}
    if status != 'ok':
        raise OSError('unsafe registry path')
    entries = json.loads(raw)
    if not isinstance(entries, dict):
        raise ValueError()
    codes, generations = set(), set()
    for entry in entries.values():
        if not isinstance(entry, dict):
            raise ValueError()
        code, generation = entry['code'], entry['generation']
        if (not re.fullmatch('[A-Z0-9]{6}', code) or code.isalpha() or code.isdigit()
                or not re.fullmatch('[a-f0-9]{32}', generation)
                or code in codes or generation in generations):
            raise ValueError()
        codes.add(code)
        generations.add(generation)
    return entries


def _read_manual_names(path):
    names = path.parent / 'Menu/names.json'
    raw = _safe_read_file(names, MAX_META_BYTES)
    if raw is None:
        return set()
    try:
        saved_names = json.loads(raw)
        manual = set(saved_names.get('labels', []))
        custom = saved_names.get('custom')
        if isinstance(custom, dict):
            manual.update(v for v in custom.values() if isinstance(v, str))
        return manual
    except (OSError, TypeError, ValueError, AttributeError):
        return set()


def _deterministic_code_and_generation(key, used, salt=None):
    """Derive a stable 6-char display code and 32-hex generation for read-only fallback."""
    alphabet = string.ascii_uppercase + string.digits
    key_salt = salt if salt is not None else (_ACTIVE_SALT if _ACTIVE_SALT is not None else _ephemeral_salt())
    generation = hmac.new(key_salt, ('generation:' + key).encode('utf-8'), hashlib.sha256).hexdigest()[:32]
    counter = 0
    while True:
        raw = hmac.new(key_salt, f'code:{counter}:{key}'.encode('utf-8'), hashlib.sha256).digest()
        code = ''.join(alphabet[int.from_bytes(raw[i * 2:i * 2 + 2], 'big') % len(alphabet)] for i in range(6))
        if code not in used and not code.isdigit() and not code.isalpha():
            return code, generation
        counter += 1


def _bind_entries_in_memory(entries, bindings, manual, legacy_map=None, migrate=True,
                            deterministic=False, migrated_out=None, mark_salted=False):
    used = {entry['code'] for entry in entries.values()}
    used.update(manual)
    changed = False
    if legacy_map:
        for key in bindings.values():
            legacy_key = legacy_map.get(key)
            if legacy_key and legacy_key != key and legacy_key in entries:
                if migrate:
                    if key not in entries:
                        entries[key] = entries.pop(legacy_key)
                    else:
                        entries.pop(legacy_key)
                    changed = True
                    if migrated_out is not None:
                        migrated_out.add(key)
                elif key not in entries:
                    entries[key] = dict(entries[legacy_key])
    ordered_keys = sorted(set(bindings.values())) if deterministic else list(bindings.values())
    for key in ordered_keys:
        key_mark_salted = mark_salted and _is_salt_dependent_key(key)
        if key in entries and entries[key]['code'] not in manual:
            if key_mark_salted and not _is_salted_version(entries[key].get('saltVersion')):
                entries[key] = dict(entries[key], saltVersion=SALT_VERSION)
                changed = True
            continue
        if deterministic:
            code, det_generation = _deterministic_code_and_generation(key, used)
            generation = entries[key]['generation'] if key in entries else det_generation
        else:
            while True:
                code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
                if code not in used and not code.isdigit() and not code.isalpha():
                    break
            generation = entries[key]['generation'] if key in entries else secrets.token_hex(16)
        used.add(code)
        entry = dict(code=code, generation=generation)
        if key_mark_salted:
            entry['saltVersion'] = SALT_VERSION
        entries[key] = entry
        changed = True
    return changed


def bind_rows(rows, codex, bindings, path, codex_base=None, legacy_map=None, *, writable=True, migrated_out=None):
    path = _valid_abs_path(path)
    if path is None:
        return
    manual = _read_manual_names(path)
    if not writable:
        try:
            entries = load_registry(path)
        except (OSError, ValueError, TypeError, KeyError):
            entries = {}
        _bind_entries_in_memory(
            entries, bindings, manual, legacy_map=legacy_map,
            migrate=False, deterministic=True, mark_salted=False)
    else:
        with _file_lock(path) as acquired:
            if not acquired:
                try:
                    entries = load_registry(path)
                except (OSError, ValueError, TypeError, KeyError):
                    entries = {}
                _bind_entries_in_memory(
                    entries, bindings, manual, legacy_map=legacy_map,
                    migrate=False, deterministic=True, mark_salted=False)
            else:
                entries = load_registry(path)
                changed = _bind_entries_in_memory(
                    entries, bindings, manual, legacy_map=legacy_map,
                    migrate=True, deterministic=False, migrated_out=migrated_out,
                    mark_salted=True)
                if changed:
                    atomic(path, entries)
    offset = len(rows) if codex_base is None else codex_base
    for i, row in list(enumerate(rows)) + [(offset + r['slot'], r) for r in codex]:
        if row is not None and i in bindings and bindings[i] in entries:
            entry = entries[bindings[i]]
            row.update(code=entry['code'], generation=entry['generation'])


def _valid_abs_path(raw):
    """Return Path only for clean absolute paths without '..' segments or NUL bytes."""
    if raw is None:
        return None
    raw_str = os.fspath(raw)
    if not isinstance(raw_str, str):
        return None
    trimmed = raw_str.strip()
    if not trimmed or '\x00' in trimmed:
        return None
    p = Path(trimmed)
    if not p.is_absolute() or '..' in p.parts:
        return None
    return p


_valid_history_path = _valid_abs_path


def history_file_path(history_file=None):
    """Resolve local quota history cache path with test/env isolation.

    Returns None (disabling history I/O) if an explicit override or AIUSAGEBOARD_HISTORY_FILE
    is relative or contains '..' segments, so invalid overrides never touch the default home file.
    """
    if history_file is not None:
        return _valid_abs_path(history_file)
    override = os.environ.get('AIUSAGEBOARD_HISTORY_FILE')
    if override is not None and override.strip():
        return _valid_abs_path(override)
    return HOME / 'Library/Application Support/AiUsageBoard/quota-history.json'


def _is_macos_system_symlink(path):
    """Allow only root-owned macOS system symlinks /tmp -> private/tmp and /var -> private/var."""
    try:
        if path not in (Path('/tmp'), Path('/var')):
            return False
        st = os.lstat(path)
        if not (stat.S_ISLNK(st.st_mode) and st.st_uid == 0):
            return False
        if os.readlink(path) != 'private/' + path.name:
            return False
        return stat.S_ISDIR(os.stat(path).st_mode)
    except OSError:
        return False


def _inspect_safe_parent(parent):
    """Walk every ancestor from root down to parent via os.lstat().

    Returns (status, missing_dirs) where status is 'ok', 'missing', or 'unsafe'.
    Rejects any symlink (except root-owned macOS /tmp and /var), non-directory,
    relative path, or '..' segment along the full ancestor chain.
    """
    if parent is None or not parent.is_absolute() or '..' in parent.parts:
        return 'unsafe', []
    chain = list(reversed(parent.parents)) + [parent]
    missing = []
    for idx, comp in enumerate(chain):
        try:
            st = os.lstat(comp)
        except FileNotFoundError:
            missing = chain[idx:]
            break
        except OSError:
            return 'unsafe', []
        if stat.S_ISLNK(st.st_mode):
            if not _is_macos_system_symlink(comp):
                return 'unsafe', []
        elif not stat.S_ISDIR(st.st_mode):
            return 'unsafe', []
    if missing:
        return 'missing', missing
    return 'ok', []


_inspect_history_parent = _inspect_safe_parent


def _validate_safe_parent(parent, create=False):
    """Validate all existing ancestors of parent (no symlinks except macOS /tmp and /var)."""
    status, missing = _inspect_safe_parent(parent)
    if status == 'unsafe':
        return False
    if status == 'missing':
        if not create:
            return False
        for d in missing:
            try:
                os.mkdir(d, 0o700)
                os.chmod(d, 0o700)
            except FileExistsError:
                try:
                    d_st = os.lstat(d)
                    if stat.S_ISLNK(d_st.st_mode) or not stat.S_ISDIR(d_st.st_mode):
                        return False
                except OSError:
                    return False
            except OSError:
                return False
        return True
    if create and parent.name in ('AiUsageBoard', 'UsageBoard'):
        try:
            st = os.lstat(parent)
            if not stat.S_ISLNK(st.st_mode) and stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid():
                os.chmod(parent, 0o700)
        except OSError:
            pass
    return True


_validate_history_parent = _validate_safe_parent


def _safe_read_regular_file(path, max_bytes):
    """Safely read a regular file with full ancestor and O_NOFOLLOW symlink checks."""
    path = _valid_abs_path(path)
    if path is None:
        return 'unsafe', None
    parent_status, _ = _inspect_safe_parent(path.parent)
    if parent_status == 'unsafe':
        return 'unsafe', None
    if parent_status == 'missing':
        return 'missing', None
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return 'missing', None
    except OSError:
        return 'unsafe', None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return 'unsafe', None
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return 'missing', None
    except OSError:
        return 'unsafe', None
    try:
        f_st = os.fstat(fd)
        if not stat.S_ISREG(f_st.st_mode):
            return 'unsafe', None
        if f_st.st_size > max_bytes:
            return 'oversized', None
        raw = bytearray()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > max_bytes:
                return 'oversized', None
        return 'ok', bytes(raw)
    except OSError:
        return 'unsafe', None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _valid_history_key(key):
    return isinstance(key, str) and bool(_HISTORY_KEY_RE.fullmatch(key))


def _sanitize_history_point(raw):
    if not isinstance(raw, dict):
        return None
    at = raw.get('at')
    if not number(at, 4102444800) or at <= 0:
        return None
    s_rem = raw.get('s_rem')
    s_res = raw.get('s_res')
    w_rem = raw.get('w_rem')
    w_res = raw.get('w_res')
    s_rem_val = round(float(s_rem), 4) if number(s_rem, 100) else None
    s_res_val = float(s_res) if number(s_res, 4102444800) and s_res > 0 else None
    w_rem_val = round(float(w_rem), 4) if number(w_rem, 100) else None
    w_res_val = float(w_res) if number(w_res, 4102444800) and w_res > 0 else None
    if s_rem_val is None and w_rem_val is None:
        return None
    return dict(at=float(at), s_rem=s_rem_val, s_res=s_res_val, w_rem=w_rem_val, w_res=w_res_val)


def _trim_accounts_by_recency(accounts, max_accounts=HISTORY_MAX_ACCOUNTS):
    """Keep up to max_accounts with the most recent snapshot timestamps."""
    if len(accounts) <= max_accounts:
        return accounts
    ranked = sorted(
        accounts.items(),
        key=lambda item: (-(item[1][-1]['at'] if item[1] else -1.0), item[0]),
    )
    return dict(ranked[:max_accounts])


def _serialize_history_bounded(safe_accounts, max_bytes=MAX_HISTORY_BYTES, salt_version=None):
    """Serialize history within max_bytes, trimming oldest points/accounts gracefully if needed."""
    def encode(accts):
        doc = dict(version=HISTORY_VERSION)
        if _is_salted_version(salt_version):
            doc['saltVersion'] = salt_version
        doc['accounts'] = accts
        return json.dumps(
            doc,
            allow_nan=False,
            separators=(',', ':'),
        ).encode('utf-8')

    current = {k: list(v) for k, v in safe_accounts.items() if v}
    payload = encode(current)
    while len(payload) > max_bytes:
        max_len = max((len(pts) for pts in current.values()), default=0)
        if max_len > 1:
            next_limit = max(1, max_len // 2)
            current = {k: pts[-next_limit:] for k, pts in current.items()}
            payload = encode(current)
        elif len(current) > 1:
            keep = max(1, len(current) // 2)
            current = _trim_accounts_by_recency(current, keep)
            payload = encode(current)
        else:
            return None
    return payload


@contextmanager
def _file_lock(path, timeout=1.5):
    """Acquire a non-blocking exclusive flock on a sibling lock file with O_NOFOLLOW/0o600."""
    fd = None
    acquired = False
    if path is not None and _validate_safe_parent(path.parent, create=True):
        lock_path = path.parent / ('.' + path.stem + '.lock')
        try:
            try:
                st = os.lstat(lock_path)
                unsafe_lock = stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode)
            except FileNotFoundError:
                unsafe_lock = False
            if not unsafe_lock:
                flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
                fd = os.open(lock_path, flags, 0o600)
                f_st = os.fstat(fd)
                if stat.S_ISREG(f_st.st_mode):
                    os.fchmod(fd, 0o600)
                    if fcntl is not None:
                        deadline = time.monotonic() + max(0.0, timeout)
                        while True:
                            try:
                                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                acquired = True
                                break
                            except BlockingIOError:
                                if time.monotonic() >= deadline:
                                    break
                                time.sleep(0.02)
                    else:
                        acquired = True
        except OSError:
            acquired = False
        if not acquired and fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
            fd = None
    try:
        yield acquired
    finally:
        if acquired and fd is not None:
            if fcntl is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                os.close(fd)
            except OSError:
                pass


_history_file_lock = _file_lock


def _load_quota_history_with_meta(path):
    """Safely load quota history without following symlinks.

    Returns (accounts_dict, writable, salt_version) where writable=False if path or any
    ancestor is unsafe. Corrupt JSON or oversized files recover cleanly to empty history.
    """
    path = _valid_history_path(path)
    if path is None:
        return {}, False, None
    parent_status, _ = _inspect_history_parent(path.parent)
    if parent_status == 'unsafe':
        return {}, False, None
    if parent_status == 'missing':
        return {}, True, None

    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return {}, True, None
    except OSError:
        return {}, False, None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return {}, False, None

    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return {}, False, None
    try:
        f_st = os.fstat(fd)
        if not stat.S_ISREG(f_st.st_mode):
            return {}, False, None
        if f_st.st_size > MAX_HISTORY_BYTES:
            return {}, True, None
        raw = bytearray()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > MAX_HISTORY_BYTES:
                return {}, True, None
    except OSError:
        return {}, True, None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass

    try:
        doc = json.loads(raw.decode('utf-8'))
    except (ValueError, TypeError, UnicodeDecodeError):
        return {}, True, None
    if not isinstance(doc, dict):
        return {}, True, None
    raw_accounts = doc.get('accounts')
    if not isinstance(raw_accounts, dict):
        return {}, True, None

    raw_salt_ver = doc.get('saltVersion')
    salt_version = raw_salt_ver if _is_salted_version(raw_salt_ver) else None

    accounts = {}
    for key, pts in raw_accounts.items():
        if not _valid_history_key(key) or not isinstance(pts, list):
            continue
        cleaned = []
        for item in pts:
            pt = _sanitize_history_point(item)
            if pt is not None:
                cleaned.append(pt)
        if cleaned:
            cleaned.sort(key=lambda p: p['at'])
            accounts[key] = cleaned[-HISTORY_MAX_POINTS:]
    return _trim_accounts_by_recency(accounts, HISTORY_MAX_ACCOUNTS), True, salt_version


def load_quota_history(path):
    """Safely load quota history without following symlinks.

    Returns (accounts_dict, writable) where writable=False if path or any ancestor is unsafe.
    Corrupt JSON or oversized files recover cleanly to empty history.
    """
    accounts, writable, _ = _load_quota_history_with_meta(path)
    return accounts, writable


def save_quota_history(path, accounts, *, salt_version=None):
    """Atomically persist HMAC-hashed local quota history with 0o700 dir and 0o600 file permissions."""
    path = _valid_history_path(path)
    if path is None or not _validate_history_parent(path.parent, create=True):
        return False
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return False
    except FileNotFoundError:
        pass
    except OSError:
        return False

    safe_accounts = {}
    for key, pts in accounts.items():
        if not _valid_history_key(key) or not isinstance(pts, list):
            continue
        valid_pts = [p for p in (_sanitize_history_point(item) for item in pts) if p is not None]
        if valid_pts:
            valid_pts.sort(key=lambda p: p['at'])
            safe_accounts[key] = valid_pts[-HISTORY_MAX_POINTS:]
    safe_accounts = _trim_accounts_by_recency(safe_accounts, HISTORY_MAX_ACCOUNTS)

    payload = _serialize_history_bounded(safe_accounts, MAX_HISTORY_BYTES, salt_version=salt_version)
    if payload is None:
        return False

    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix='.quota-history.', suffix='.tmp', delete=False
        ) as f:
            tmp_name = f.name
            os.fchmod(f.fileno(), 0o600)
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        try:
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                return False
        except FileNotFoundError:
            pass
        os.replace(tmp_name, path)
        tmp_name = None
        return True
    except OSError:
        return False
    finally:
        if tmp_name is not None:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass


def _append_history_point(points, point):
    """Append snapshot point unless debounced (<60s with identical rem/reset values)."""
    if not points:
        points.append(point)
        return True
    prev = points[-1]
    same_values = (
        prev.get('s_rem') == point.get('s_rem')
        and prev.get('s_res') == point.get('s_res')
        and prev.get('w_rem') == point.get('w_rem')
        and prev.get('w_res') == point.get('w_res')
    )
    if same_values and abs(point['at'] - prev['at']) < HISTORY_DEBOUNCE_SECONDS:
        return False
    if point['at'] <= prev['at']:
        if same_values:
            return False
        for existing in points:
            if (existing['at'] == point['at']
                    and existing.get('s_rem') == point.get('s_rem')
                    and existing.get('s_res') == point.get('s_res')
                    and existing.get('w_rem') == point.get('w_rem')
                    and existing.get('w_res') == point.get('w_res')):
                return False
    points.append(point)
    points.sort(key=lambda p: p['at'])
    return True


def _prune_history(accounts, now_ts):
    cutoff = now_ts - HISTORY_RETENTION_SECONDS
    pruned = {}
    for key, pts in accounts.items():
        if not _valid_history_key(key):
            continue
        kept = [p for p in pts if p['at'] >= cutoff]
        if kept:
            kept.sort(key=lambda p: p['at'])
            pruned[key] = kept[-HISTORY_MAX_POINTS:]
    return pruned


def _downsample_history(samples, max_points=HISTORY_OUTPUT_MAX_POINTS):
    if len(samples) <= max_points:
        return samples
    tail_count = min(24, max_points // 2)
    head_quota = max_points - tail_count
    head = samples[:-tail_count]
    tail = samples[-tail_count:]
    if head_quota <= 1 or len(head) <= head_quota:
        selected_head = head[:head_quota]
    else:
        step = (len(head) - 1) / float(head_quota - 1)
        indices = []
        seen = set()
        for i in range(head_quota):
            idx = int(round(i * step))
            if idx not in seen:
                seen.add(idx)
                indices.append(idx)
        selected_head = [head[idx] for idx in indices]
    return selected_head + tail


def _extract_window_history(points, win, window_seconds, reset_tolerance, upper_at, rem_key, res_key):
    if not isinstance(win, dict):
        return []
    reset_at = win.get('reset')
    if not number(reset_at, 4102444800) or reset_at <= 0:
        return []
    reset_val = float(reset_at)
    window_start = reset_val - window_seconds
    filtered = []
    for p in points:
        rem = p.get(rem_key)
        if rem is None:
            continue
        p_at = p['at']
        if p_at > upper_at:
            continue
        p_res = p.get(res_key)
        if p_res is not None:
            if abs(p_res - reset_val) > reset_tolerance:
                continue
            if p_at < window_start - reset_tolerance:
                continue
        else:
            if p_at < window_start:
                continue
        filtered.append(dict(at=p_at, rem=rem))
    return _downsample_history(filtered, HISTORY_OUTPUT_MAX_POINTS)


def _merge_history_points(existing_pts, legacy_pts):
    """Merge legacy and current history points sorted by timestamp, deduplicating collisions."""
    tagged = [(pt, 0) for pt in legacy_pts] + [(pt, 1) for pt in existing_pts]
    tagged.sort(key=lambda item: (item[0]['at'], item[1]))
    merged = []
    merged_prios = []
    for pt, prio in tagged:
        if merged and abs(pt['at'] - merged[-1]['at']) < 1e-3:
            if prio >= merged_prios[-1]:
                merged[-1] = pt
                merged_prios[-1] = prio
        else:
            merged.append(pt)
            merged_prios.append(prio)
    return merged[-HISTORY_MAX_POINTS:]


def update_quota_history(rows, codex, bindings, codex_base=None, now_ts=None,
                         history_file=None, legacy_map=None, *, writable=True, migrated_out=None):
    """Record current quota snapshots and attach filtered shortHistory/weekHistory."""
    if not writable:
        return
    current_ts = time.time() if now_ts is None else float(now_ts)
    path = history_file_path(history_file)
    if path is None:
        return

    offset = len(rows) if codex_base is None else codex_base
    identified = []
    for i, row in list(enumerate(rows)) + [(offset + r['slot'], r) for r in codex]:
        if row is not None and i in bindings and not row.get('accountUnverified'):
            key = bindings[i]
            if _valid_history_key(key):
                identified.append((key, row))

    parent_status, _ = _inspect_history_parent(path.parent)
    if parent_status == 'unsafe':
        return
    if not identified and (parent_status == 'missing' or not path.exists()):
        return

    with _history_file_lock(path) as acquired:
        if not acquired:
            return
        accounts, file_writable, existing_salt_version = _load_quota_history_with_meta(path)
        pruned_initial = _prune_history(accounts, current_ts)
        changed = pruned_initial != accounts
        accounts = pruned_initial

        if legacy_map:
            for key, _row in identified:
                legacy_key = legacy_map.get(key)
                if legacy_key and legacy_key != key and legacy_key in accounts:
                    legacy_pts = accounts.pop(legacy_key)
                    existing_pts = accounts.get(key, [])
                    merged = _merge_history_points(existing_pts, legacy_pts)
                    if merged:
                        accounts[key] = merged
                    changed = True
                    if migrated_out is not None:
                        migrated_out.add(key)

        for key, row in identified:
            at = row.get('at')
            if not number(at, 4102444800) or at <= 0:
                continue
            short_w = row.get('short') if isinstance(row.get('short'), dict) else None
            week_w = row.get('week') if isinstance(row.get('week'), dict) else None
            pt = _sanitize_history_point(dict(
                at=at,
                s_rem=short_w.get('left') if short_w else None,
                s_res=short_w.get('reset') if short_w else None,
                w_rem=week_w.get('left') if week_w else None,
                w_res=week_w.get('reset') if week_w else None,
            ))
            if pt is None or pt['at'] < current_ts - HISTORY_RETENTION_SECONDS:
                continue
            pts = accounts.setdefault(key, [])
            if _append_history_point(pts, pt):
                changed = True

        accounts = _trim_accounts_by_recency(_prune_history(accounts, current_ts), HISTORY_MAX_ACCOUNTS)
        salted_identified = any(_is_salt_dependent_key(key) for key, _row in identified)
        has_salted_account = any(_is_salt_dependent_key(key) for key in accounts)
        if salted_identified and has_salted_account:
            target_salt_version = SALT_VERSION
            if not _is_salted_version(existing_salt_version):
                changed = True
        else:
            target_salt_version = existing_salt_version
        if file_writable and (changed or (identified and not path.exists())):
            save_quota_history(path, accounts, salt_version=target_salt_version)

    for key, row in identified:
        pts = accounts.get(key, [])
        row_at = row.get('at')
        upper_at = float(row_at) if number(row_at, 4102444800) else current_ts
        short_hist = _extract_window_history(
            pts, row.get('short'), SHORT_WINDOW_SECONDS, 300, upper_at, 's_rem', 's_res')
        week_hist = _extract_window_history(
            pts, row.get('week'), WEEK_WINDOW_SECONDS, 3600, upper_at, 'w_rem', 'w_res')
        if short_hist:
            row['shortHistory'] = short_hist
        if week_hist:
            row['weekHistory'] = week_hist


def local(*, read_cli=False, history_file=None, salt_file=None, fallback_salt=None):
    existing_salt_info = {}
    salt_bytes, salt_persistent, salt_status = resolve_salt(
        salt_file=salt_file,
        state_dir=STATE,
        history_file=history_file,
        fallback_salt=fallback_salt,
        check_existing=True,
        existing_out=existing_salt_info,
    )
    rows = []
    bindings = {}
    legacy_map = {}
    migrated_keys = set()
    with _use_salt(salt_bytes):
        if read_cli:
            team_claude, team_gemini, team_dedup = [], None, set()
            try:
                team_payload = fetch_teamai_usage()
                if team_payload is not None:
                    team_claude, team_gemini, team_dedup = parse_teamai_usage(team_payload)
            except Exception:
                team_claude, team_gemini, team_dedup = [], None, set()

            claude_rows = list(team_claude)
            try:
                standalone_claude = current_claude_accounts(
                    HOME, STATE, skip_hashes=team_dedup, require_identity=bool(team_claude))
                for row in standalone_claude:
                    if row.get('_hash') not in team_dedup:
                        claude_rows.append(row)
                        team_dedup.add(row['_hash'])
            except Exception:
                pass
            if claude_rows:
                try:
                    claude_rows = service_slots(
                        claude_rows, STATE / 'claude-slots.json',
                        writable=salt_persistent, migrated_out=migrated_keys, service_prefix='claude:')
                except (OSError, ValueError, TypeError):
                    pass
                for row in claude_rows:
                    h = row.pop('_hash')
                    lh = row.pop('_legacy_hash', None)
                    idx = len(rows)
                    rows.append(row)
                    key = 'claude:' + h
                    bindings[idx] = key
                    if lh and lh != h:
                        legacy_map[key] = 'claude:' + lh

            gemini_rows = []
            if team_gemini is not None:
                gemini_rows.append(team_gemini)
            else:
                try:
                    gemini_row = current_gemini_oauth(HOME)
                    if gemini_row is not None:
                        gemini_rows.append(gemini_row)
                except Exception:
                    pass
            if gemini_rows:
                try:
                    gemini_rows = service_slots(
                        gemini_rows, STATE / 'gemini-slots.json',
                        writable=salt_persistent, migrated_out=migrated_keys, service_prefix='gemini:')
                except (OSError, ValueError, TypeError):
                    pass
                for row in gemini_rows:
                    h = row.pop('_hash')
                    lh = row.pop('_legacy_hash', None)
                    idx = len(rows)
                    rows.append(row)
                    key = 'gemini:' + h
                    bindings[idx] = key
                    if lh and lh != h:
                        legacy_map[key] = 'gemini:' + lh
        now = dt.datetime.now()
        sessions = []
        try:
            cost, codex = scan(HOME, now, sessions_out=sessions)
        except Exception:
            cost, codex, sessions = dict(at=None, day=None, month=None), [], []
        if read_cli:
            codex = with_current_quota(codex, current_codex())
        unverified = [r for r in codex if r.get('accountUnverified')]
        for r in unverified:
            r.pop('_legacy_hash', None)
        codex_base = len(rows)
        try:
            codex = codex_slots(
                [r for r in codex if '_hash' in r],
                STATE / 'codex-slots.json',
                bindings,
                base=codex_base,
                legacy_bindings=legacy_map,
                writable=salt_persistent,
                migrated_out=migrated_keys,
            )
        except Exception:
            codex = []
        try:
            bind_rows(
                rows, codex, bindings, STATE / 'display-codes.json',
                codex_base=codex_base, legacy_map=legacy_map,
                writable=salt_persistent, migrated_out=migrated_keys)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        try:
            update_quota_history(
                rows, codex, bindings, codex_base=codex_base,
                now_ts=now.timestamp(), history_file=history_file,
                legacy_map=legacy_map, writable=salt_persistent, migrated_out=migrated_keys)
        except Exception:
            pass
    observed_keys = {k for k in bindings.values() if _is_salt_dependent_key(k)}
    if salt_status == 'recreated' and not existing_salt_info.get('has_salt_marker'):
        observed_services = {
            svc for svc in (_service_from_key(k) for k in observed_keys) if svc is not None
        }
        existing_services = existing_salt_info.get('services', set())
        if migrated_keys or not observed_keys:
            salt_status = 'created'
        elif existing_services and observed_services.isdisjoint(existing_services):
            salt_status = 'created'
    result = dict(local=cost, codex=codex + unverified, rows=rows, sessions=sessions)
    salt_notice = _salt_notice_payload(salt_status, salt_persistent)
    if salt_notice is not None:
        result['saltNotice'] = salt_notice
    return result


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'audit':
            counts = Counter()
            scan(HOME, dt.datetime.now(), counts)
            print(json.dumps(counts, allow_nan=False))
        elif sys.argv[1] == 'local':
            fallback_salt = None
            if len(sys.argv) == 3 and sys.argv[2] == '--fallback-salt-stdin':
                raw_fallback = sys.stdin.read(128).strip()
                if _SALT_HEX_RE.fullmatch(raw_fallback):
                    fallback_salt = bytes.fromhex(raw_fallback)
            elif len(sys.argv) != 2:
                sys.exit(2)
            print(json.dumps(local(read_cli=True, fallback_salt=fallback_salt), allow_nan=False))
        else:
            sys.exit(2)
    except Exception:
        sys.exit(1)
