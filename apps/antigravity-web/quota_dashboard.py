"""Read-only multi-slot quota dashboard. No generation, switching or credential storage."""
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time


def _parse_iso_ts(value):
    s = str(value or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _annotate_estimated_reset(quotas, now_ts):
    """Add non-destructive estimatedReset/estimatedPct fields when resetAt has passed.

    Never overwrites observed `pct` so read-only contract tests stay 100% intact.
    """
    out = []
    any_reset = False
    for q in quotas or []:
        item = dict(q)
        rts = _parse_iso_ts(item.get("resetAt"))
        if rts is not None and rts <= now_ts:
            item["estimatedReset"] = True
            item["estimatedPct"] = 100.0
            any_reset = True
        else:
            item["estimatedReset"] = False
        out.append(item)
    return out, any_reset


def _extract_gemini_windows(quotas):
    """Extract (five_hour_bucket, weekly_bucket) prioritizing Gemini Models group."""
    if not quotas:
        return None, None
    gemini = [q for q in quotas if "gemini" in str(q.get("group") or "").lower()]
    pool = gemini if gemini else list(quotas)
    five = None
    week = None
    for q in pool:
        win = str(q.get("window") or "").lower()
        lbl = str(q.get("label") or "").lower()
        if five is None and (win == "5h" or "five" in lbl or "5-hour" in lbl or "5 hour" in lbl):
            five = q
        elif week is None and (win == "weekly" or "week" in lbl):
            week = q
    return five, week


def _effective_bucket_pct(bucket):
    if not isinstance(bucket, dict):
        return None, False
    if bucket.get("estimatedReset") and isinstance(bucket.get("estimatedPct"), (int, float)):
        return float(bucket["estimatedPct"]), True
    pct = bucket.get("pct")
    if isinstance(pct, (int, float)) and math.isfinite(pct):
        return float(pct), False
    return None, False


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
    query_timeout_sec = 12.0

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
                annotated_quotas, any_reset = _annotate_estimated_reset(rec.get('quotas') or [], now)
                rows.append({**{k: slot.get(k) for k in (
                    'id', 'name', 'email', 'maskedEmail', 'note', 'disabled', 'health', 'lastUsedAt',
                    'active', 'loggedIn', 'region', 'regionLabel', 'regionShort',
                    'lockedCountry', 'lockedCountryLabel', 'installationIdShort', 'tunnelProbe')},
                    'status': state, 'error': ('出口保护阻止查询，请检查账号地区与代理' if blocked else error),
                    'quotas': annotated_quotas, 'estimatedAnyReset': any_reset, 'tier': rec.get('tier') or '', 'fetchedAt': fetched,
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

    def _run_query_with_deadline(self, fresh):
        """Enforce single-slot hard timeout so one slow account never stalls the entire dashboard."""
        box = {}
        err = {}

        def _target():
            try:
                box['data'] = self.query(fresh)
            except Exception as exc:
                err['exc'] = exc

        t = threading.Thread(target=_target, daemon=True)
        t.start()
        t.join(timeout=float(self.query_timeout_sec))
        if t.is_alive():
            raise RuntimeError('查询超过 %.0fs 超时，已保留上次快照' % float(self.query_timeout_sec))
        if 'exc' in err:
            raise err['exc']
        return box.get('data')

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
                data = self._run_query_with_deadline(fresh)
                if not data or not data.get('ok') or not data.get('quotas'):
                    raise RuntimeError('未获取到额度')
                with self.lock:
                    upd = {'quotas': data['quotas'], 'fetchedAt': data['fetchedAt'], 'error': ''}
                    if data.get('tier'):
                        upd['tier'] = str(data['tier'])[:16]
                    self.records[sid].update(upd)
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

    def recommend_best_slot(self, country_filter=None, threshold_pct=10):
        """Recommend the best backup slot using dual-window weekly circuit-breaker + local reset inference."""
        snap = self.snapshot()
        rows = snap.get('slots') or []
        cf = str(country_filter or '').strip().upper()
        thresh = max(1.0, min(50.0, float(threshold_pct or 10)))

        current_row = next((r for r in rows if r.get('active')), None)
        candidates = []
        for r in rows:
            if r.get('active') or not r.get('loggedIn'):
                continue
            if r.get('disabled') or r.get('status') == 'blocked':
                continue
            if str(r.get('health') or 'healthy') in ('forbidden', 'verify_required'):
                continue
            if cf and str(r.get('lockedCountry') or '').upper() != cf:
                continue

            five_b, week_b = _extract_gemini_windows(r.get('quotas') or [])
            five_pct, five_est = _effective_bucket_pct(five_b)
            week_pct, week_est = _effective_bucket_pct(week_b)
            any_est = bool(five_est or week_est)

            if five_pct is None and week_pct is None:
                # Tier 1: no snapshot yet -> fallback to least recently used
                tier = 1
                eff_min = -1.0
                eff_week = -1.0
                eff_five = -1.0
                reason = '暂无额度快照（最久未用，建议切换后自动校准）'
            else:
                eff_week = week_pct if week_pct is not None else five_pct
                eff_five = five_pct if five_pct is not None else week_pct
                # Dual-window weekly circuit-breaker: weekly <= 5% means exhausted regardless of 5h
                if week_pct is not None and week_pct <= 5.0:
                    eff_min = 0.0
                    tier = 0
                    reason = '每周额度已触底（%.1f%%），已熔断跳过' % week_pct
                else:
                    eff_min = min(eff_week, eff_five)
                    if eff_min <= thresh:
                        tier = 0
                        reason = '余量低于阈值（%.1f%% ≤ %.0f%%）' % (eff_min, thresh)
                    elif any_est:
                        tier = 2
                        reason = '重置时间已过，预计已重置（≈%.0f%%）' % eff_min
                    else:
                        tier = 3
                        reason = '实测余量充裕（5h %.0f%% / 每周 %.0f%%）' % (eff_five, eff_week)

            if tier == 0:
                continue
            candidates.append({
                '_sort': (tier, eff_min, eff_week, eff_five, -float(r.get('lastUsedAt') or 0.0)),
                'id': r['id'],
                'name': r.get('name') or r['id'],
                'email': r.get('email') or '',
                'maskedEmail': r.get('maskedEmail') or '',
                'lockedCountry': r.get('lockedCountry') or '',
                'lockedCountryLabel': r.get('lockedCountryLabel') or '',
                'regionLabel': r.get('regionLabel') or '',
                'fiveHourPct': five_pct,
                'weeklyPct': week_pct,
                'estimatedReset': any_est,
                'fetchedAt': r.get('fetchedAt') or 0,
                'tier': tier,
                'reason': reason,
            })

        candidates.sort(key=lambda x: x['_sort'], reverse=True)
        for c in candidates:
            c.pop('_sort', None)

        cur_summary = None
        if current_row:
            c5, cw = _extract_gemini_windows(current_row.get('quotas') or [])
            c5p, c5e = _effective_bucket_pct(c5)
            cwp, cwe = _effective_bucket_pct(cw)
            cur_summary = {
                'id': current_row['id'],
                'name': current_row.get('name') or current_row['id'],
                'email': current_row.get('email') or '',
                'maskedEmail': current_row.get('maskedEmail') or '',
                'lockedCountry': current_row.get('lockedCountry') or '',
                'lockedCountryLabel': current_row.get('lockedCountryLabel') or '',
                'fiveHourPct': c5p,
                'weeklyPct': cwp,
                'estimatedReset': bool(c5e or cwe),
            }

        return {
            'ok': True,
            'current': cur_summary,
            'recommended': candidates[0] if candidates else None,
            'candidates': candidates[:8],
            'countryFilter': cf,
            'thresholdPct': int(round(thresh)),
        }

    def busy(self):
        with self.lock:
            return bool(self.pending)
