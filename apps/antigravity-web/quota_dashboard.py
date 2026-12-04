"""Read-only multi-slot quota dashboard. No generation, switching or credential storage."""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time


def parse_usage(raw):
    """Accept only the dedicated CLI usage command, never an assistant answer."""
    payload = json.loads(raw)
    if payload.get('status') != 'SUCCESS' or (payload.get('command') or {}).get('name') != 'usage':
        raise ValueError('额度命令未成功，请检查账号登录状态')
    if payload.get('num_turns', 0) or (payload.get('usage') or {}).get('total_tokens', 0):
        raise ValueError('额度命令返回异常生成记录，已拒绝')
    rows = []
    for group in (payload['command'].get('data') or {}).get('groups') or []:
        for bucket in group.get('buckets') or []:
            fraction = bucket.get('remaining_fraction')
            if isinstance(fraction, bool) or not isinstance(fraction, (int, float)):
                continue
            if not math.isfinite(fraction) or not 0 <= fraction <= 1:
                continue
            reset = str(bucket.get('reset_time') or '')
            if reset.startswith('1970-01-01'):
                reset = ''
            rows.append({'group': str(group.get('name') or '其他')[:100],
                         'label': str(bucket.get('name') or '')[:100],
                         'window': str(bucket.get('window') or '')[:32],
                         'pct': round(fraction * 100, 1), 'resetAt': reset[:80]})
    if not rows:
        raise ValueError('没有可识别的剩余额度，未记为零')
    return {'ok': True, 'quotas': rows, 'fetchedAt': int(time.time())}


class QuotaDashboard:
    cooldown = 180
    manual_cooldown = 35

    def __init__(self, state, slots, query, clock=time.time):
        self.path = Path(state) / 'quota_dashboard.json'
        self.slots = slots
        self.query = query
        self.clock = clock
        self.lock = threading.RLock()
        self.records = {}
        self.pending = set()
        self.worker = None
        self.generation = 0
        try:
            data = json.loads(self.path.read_text())
            if data.get('version') == 1 and isinstance(data.get('records'), dict):
                self.records = data['records']
        except (OSError, ValueError, TypeError):
            pass

    @staticmethod
    def identity(slot):
        cfg = slot.get('_slot') or {}
        # A re-login with a different known email or route must not reuse another identity's quota.
        value = [slot.get('id'), slot.get('email'), slot.get('loggedIn'),
                 cfg.get('appDataDir'), cfg.get('region'), cfg.get('lockedCountry')]
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def _record(self, slot):
        rec = self.records.get(slot['id'])
        return rec if isinstance(rec, dict) and rec.get('identity') == self.identity(slot) else {}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='.quota-dashboard-', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump({'version': 1, 'records': self.records}, f, ensure_ascii=False, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def snapshot(self, slots=None):
        slots = self.slots() if slots is None else slots
        now = self.clock()
        rows = []
        with self.lock:
            for slot in slots:
                rec = self._record(slot)
                fetched = rec.get('fetchedAt') or 0
                error = rec.get('error') or ''
                alert = slot.get('countryAlert') or {}
                blocked = alert.get('level') == 'error'
                state = ('querying' if slot['id'] in self.pending else
                         'logged_out' if not slot.get('loggedIn') else
                         'blocked' if blocked else 'error' if error else
                         'ready' if fetched else 'unknown')
                rows.append({**{k: slot.get(k) for k in (
                    'id', 'name', 'email', 'active', 'loggedIn', 'regionLabel', 'lockedCountryLabel')},
                    'status': state, 'error': ('出口保护阻止查询，请检查账号地区与代理' if blocked else error),
                    'quotas': copy.deepcopy(rec.get('quotas') or []), 'fetchedAt': fetched,
                    'stale': bool(fetched and (now - fetched >= self.cooldown or error)),
                    'retryAfter': max(0, math.ceil(self.cooldown - (now - rec.get('lastAttempt', 0)))),
                    'manualRetryAfter': max(0, math.ceil(self.manual_cooldown - (now - rec.get('lastAttempt', 0))))})
            return {'ok': True, 'slots': rows, 'refreshing': bool(self.pending),
                    'checkedAt': int(now), 'cooldownSec': self.cooldown,
                    'manualCooldownSec': self.manual_cooldown, 'queryGen': self.generation}

    def refresh(self, slot_id=None, manual=False):
        slots = self.slots()
        if slot_id is not None and (not isinstance(slot_id, str) or slot_id not in {s['id'] for s in slots}):
            raise ValueError('账号槽位不存在')
        now = self.clock()
        eff_cooldown = self.manual_cooldown if manual else self.cooldown
        with self.lock:
            if self.pending:
                return self.snapshot(slots)
            todo = []
            before = copy.deepcopy(self.records)
            ordered_slots = sorted(slots, key=lambda s: 0 if s.get('active') else 1)
            for slot in ordered_slots:
                if slot_id is not None and slot['id'] != slot_id:
                    continue
                rec = self._record(slot)
                if (not slot.get('loggedIn') or (slot.get('countryAlert') or {}).get('level') == 'error'
                        or now - rec.get('lastAttempt', 0) < eff_cooldown):
                    continue
                todo.append(copy.deepcopy(slot))
                self.records[slot['id']] = {**rec, 'identity': self.identity(slot), 'lastAttempt': now}
            if todo:
                try:
                    self._save()  # Do not announce queued work if persistence failed.
                    self.generation += 1
                    self.pending = {s['id'] for s in todo}
                    self.worker = threading.Thread(target=self._work, args=(todo,), daemon=True,
                                                   name='account-quota-dashboard')
                    self.worker.start()
                except Exception:
                    self.pending.clear()
                    self.records = before
                    raise
            return self.snapshot(slots)

    def _work(self, todo):
        # Sequential: at most one read-only CLI query, never switches the active ACP account.
        for slot in todo:
            sid = slot['id']
            try:
                fresh = next((s for s in self.slots() if s['id'] == sid), None)
                if fresh is None or self.identity(fresh) != self.identity(slot):
                    raise RuntimeError('账号配置已变化，请重新刷新')
                if not fresh.get('loggedIn') or (fresh.get('countryAlert') or {}).get('level') == 'error':
                    raise RuntimeError('账号未登录或出口保护阻止查询')
                data = self.query(fresh)
                if not data.get('ok') or not data.get('quotas'):
                    raise RuntimeError('未获取到额度')
                with self.lock:
                    self.records[sid].update(quotas=data['quotas'], fetchedAt=data['fetchedAt'], error='')
                    self._save()
            except Exception as exc:
                with self.lock:
                    self.records[sid]['error'] = ('查询失败或超时；请检查登录与出口后重试'
                                                  if not isinstance(exc, RuntimeError) else str(exc)[:120])
                    try:
                        self._save()
                    except OSError:
                        self.records[sid]['error'] = '额度快照保存失败；聊天不受影响'
            finally:
                with self.lock:
                    self.pending.discard(sid)

    def busy(self):
        with self.lock:
            return bool(self.pending)
