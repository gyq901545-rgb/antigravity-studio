"""Local independent relay tasks. No model, CLI, or outbound network calls.
Session/history isolation is NOT an OS sandbox. Explicit targets are staged copies.
"""
from contextlib import contextmanager
try:
    import fcntl
except ImportError:
    fcntl = None
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
import uuid


class SpaceError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class TaskSpaces:
    def __init__(self, root, load_session, save_session, get_provider, active, allowed_file):
        self.root = Path(root)
        self.load_session = load_session
        self.save_session = save_session
        self.get_provider = get_provider
        self.active = active
        self.allowed_file = allowed_file
        self.lock = threading.RLock()

    @contextmanager
    def locked(self):
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with open(self.root / '.lock', 'a') as fh:
                try:
                    os.chmod(fh.name, 0o600)
                except OSError:
                    pass
                if fcntl is not None:
                    fcntl.flock(fh, fcntl.LOCK_EX)
                yield

    def path(self, space_id):
        if not isinstance(space_id, str) or not re.fullmatch(r'ts_[0-9a-f]{24}', space_id):
            raise SpaceError('无效子空间 ID')
        return self.root / space_id

    @staticmethod
    def write(path, raw, mode=0o600):
        path = Path(path)
        fd, tmp = tempfile.mkstemp(prefix='.space-', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as fh:
                fh.write(raw)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def save(self, rec):
        self.write(self.path(rec['id']) / 'space.json', json.dumps(rec, ensure_ascii=False).encode())

    def read(self, space_id):
        try:
            return json.loads((self.path(space_id) / 'space.json').read_text())
        except FileNotFoundError:
            raise SpaceError('子空间不存在', 404)

    @staticmethod
    def fingerprint(path):
        p = Path(path)
        if p.is_symlink():
            raise SpaceError('目标变成软链，已拒绝覆盖', 409)
        if not p.exists():
            return None
        if not p.is_file():
            raise SpaceError('目标不是普通文件', 409)
        if p.stat().st_size > 32 * 1024 * 1024:
            raise SpaceError('目标文件超过32MiB，请改用专用文件工作流')
        return hashlib.sha256(p.read_bytes()).hexdigest()

    def _target(self, value):
        if not isinstance(value, str) or not value.startswith('/') or '\x00' in value:
            raise SpaceError('目标必须为绝对文件路径')
        raw = Path(os.path.normpath(value))
        if raw.is_symlink() or any(x.is_symlink() for x in raw.parents):
            raise SpaceError('目标路径包含软链，请明确选择真实路径')
        resolved = raw.resolve()
        if resolved == self.root or self.root in resolved.parents:
            raise SpaceError('不能将子空间状态作为修改目标')
        if not self.allowed_file(str(resolved)):
            raise SpaceError('该路径不在现有附件/工作区授权范围内', 403)
        if not resolved.parent.is_dir():
            raise SpaceError('原目标父目录不存在')
        return resolved

    def create(self, payload):
        if not isinstance(payload, dict):
            raise SpaceError('请求必须是对象')
        task = payload.get('task')
        constraints = payload.get('constraints', '')
        parent = payload.get('parent') or None
        if parent is not None and (not isinstance(parent, str) or len(parent) > 160 or not re.fullmatch(r'[A-Za-z0-9_-]+', parent)):
            raise SpaceError('无效父会话')
        if not isinstance(task, str) or not task.strip() or not isinstance(constraints, str):
            raise SpaceError('任务与限制必须是完整文字')
        if len((task + constraints).encode()) > 512 * 1024:
            raise SpaceError('交接超过512KiB，未截断，请明确拆分任务', 413)
        provider, model = payload.get('provider'), payload.get('model')
        pr = self.get_provider(provider) if isinstance(provider, str) and provider else None
        if not pr or not isinstance(model, str) or model not in (pr.get('models') or []):
            raise SpaceError('必须显式选择已配置的中转模型，不可自动替换')
        effort = payload.get('effort') or ''
        if effort not in ('', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
            raise SpaceError('无效思考档位')
        targets, files = payload.get('targets') or [], payload.get('files') or []
        if not isinstance(targets, list) or len(targets) > 64 or not isinstance(files, list) or len(files) > 64:
            raise SpaceError('目标/附件必须为列表且每类不超过64项')
        originals = [self._target(x) for x in targets]
        if len(set(originals)) != len(originals):
            raise SpaceError('目标文件重复')
        for file in files:
            if not isinstance(file, dict) or not isinstance(file.get('path'), str) or not self.allowed_file(file['path']) or not Path(file['path']).is_file():
                raise SpaceError('附件不存在或不在现有授权范围内', 403)
        key = payload.get('requestKey')
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,100}', key):
            raise SpaceError('缺少有效幂等请求标识')
        signature = hashlib.sha256(json.dumps({k: payload.get(k) for k in ('parent','task','constraints','provider','model','effort','targets','files')}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        with self.locked():
            for fp in self.root.glob('ts_*/space.json'):
                rec = json.loads(fp.read_text())
                if rec.get('requestKey') == key:
                    if rec.get('signature') != signature:
                        raise SpaceError('同一请求标识内容已变化', 409)
                    return self.public(rec)
            if parent and self.active(parent):
                raise SpaceError('父会话仍在运行，未创建子空间', 409)
            space_id = 'ts_' + uuid.uuid4().hex[:24]
            folder = self.path(space_id)
            folder.mkdir(mode=0o700)
            work = folder / 'work'; work.mkdir(mode=0o700)
            (folder / 'backup').mkdir(mode=0o700)
            mapped = []
            for index, original in enumerate(originals):
                fingerprint = self.fingerprint(original)
                mode = stat.S_IMODE(original.stat().st_mode) if fingerprint else 0o644
                staged = work / ('%02d_' % index + original.name)
                if fingerprint is not None:
                    raw = original.read_bytes()
                    if hashlib.sha256(raw).hexdigest() != fingerprint:
                        raise SpaceError('准备副本期间原文件已改变，请重试', 409)
                    self.write(staged, raw, mode & 0o777)
                    self.write(folder / 'backup' / str(index), raw)
                mapped.append({'original':str(original), 'staged':str(staged), 'before':fingerprint, 'mode':mode})
            rec = {'id':space_id, 'session':'r' + uuid.uuid4().hex, 'parent':parent,
                   'route':{'provider':provider,'model':model,'effort':effort},
                   'task':task,'constraints':constraints,'files':files,'targets':mapped,
                   'workspace':str(work),'created':time.time(),'requestKey':key,'signature':signature,
                   'applyState':'not-applied'}
            prompt = ('[独立中转维护任务]\n只执行本任务，不假设知道父会话历史。保持指定模型和思考档位。\n'
                      '代码在下面的副本修改，未经应用确认不得直接写原目标。相对路径基于工作目录。'
                      '这不是OS沙箱；工具仍遵守现有权限，遇到范围外操作先确认。\n'
                      '不自动重启服务、不切账号、不更改父会话、不压缩父历史。GPU操作先读取相关技能，'
                      '记录本任务实例与作业，完成后核验产物并释放本任务资源，不停止别人的实例。\n'
                      '交付须含：完成/未完成、差异、实际验证、产物、残留资源、限制及回滚。\n\n'
                      '任务原文：\n' + task + '\n\n完整限制：\n' + constraints + '\n\n目标映射：\n' +
                      json.dumps(mapped, ensure_ascii=False, indent=2))
            session = {'messages':[{'role':'user','text':prompt,'files':files,'ts':int(time.time())}],
                       'usage':{},'cwd':str(work),'title':'维护子空间：' + task[:60],
                       'taskSpaceId':space_id,'lastModel':'relay:' + provider + ':' + model,'lastEffort':effort}
            self.save_session(rec['session'], session)
            self.save(rec)
            return self.public(rec)

    def public(self, rec):
        history = self.load_session(rec['session'])
        messages = history.get('messages') or []
        active = bool(self.active(rec['session']))
        replies = [m for m in messages if m.get('role') == 'assistant']
        last = replies[-1] if replies else {}
        result = last.get('text') or ''
        status = 'running' if active else ('interrupted' if last.get('aborted') or last.get('isError') else ('reported' if result else 'created'))
        return {k:rec.get(k) for k in ('id','session','parent','route','task','constraints','files','targets','workspace','created','applyState')} | {
            'active':active, 'status':status, 'result':result,
            'lastActivity':max([m.get('ts', 0) or 0 for m in messages] + [rec['created']]),
            'error':rec.get('lastError') or '',
            'note':'reported仅表示有回答；不代表改动已应用、答案正确或云资源已释放'}

    def get(self, space_id):
        with self.locked():
            return self.public(self.read(space_id))

    def list(self, parent):
        parent = parent or None
        with self.locked():
            return [self.public(json.loads(fp.read_text())) for fp in sorted(self.root.glob('ts_*/space.json'))
                    if json.loads(fp.read_text()).get('parent') == parent]

    def route_for_session(self, sid):
        meta = self.load_session(sid)
        space_id = meta.get('taskSpaceId')
        if not space_id:
            return None
        with self.locked():
            rec = self.read(space_id)
            if rec['session'] != sid:
                raise SpaceError('子空间身份不匹配', 409)
            if rec.get('applyState') == 'applying':
                raise SpaceError('副本应用尚未完成，请先处理恢复状态', 409)
            return dict(rec['route'])

    def change(self, space_id, rollback=False):
        with self.locked():
            rec = self.read(space_id)
            if self.active(rec['session']) or (rec['parent'] and self.active(rec['parent'])):
                raise SpaceError('父会话或子空间仍在运行，禁止应用/回滚', 409)
            state = rec.get('applyState')
            if (rollback and state == 'rolled-back') or (not rollback and state == 'applied'):
                return self.public(rec)
            if state not in (('applied',) if rollback else ('not-applied','rolled-back')):
                raise SpaceError('存在未完成应用，请核对应用日志，不自动重试', 409)
            folder = self.path(space_id)
            plan = []
            for index, t in enumerate(rec['targets']):
                original = self._target(t['original'])
                current = self.fingerprint(original)
                expected = t.get('applied') if rollback else t['before']
                if current != expected:
                    raise SpaceError('原文件已被其他任务修改，未覆盖：' + str(original), 409)
                staged = Path(t['staged'])
                if staged.parent != folder / 'work' or staged.is_symlink():
                    raise SpaceError('副本路径异常，拒绝应用', 409)
                staged_fp = self.fingerprint(staged)
                if rollback:
                    desired = (folder / 'backup' / str(index)).read_bytes() if t['before'] is not None else None
                else:
                    # Deleting a staged copy is never interpreted as permission to delete an original.
                    if staged_fp is None:
                        raise SpaceError('副本缺失，未删除任何原文件：' + str(staged), 409)
                    desired = staged.read_bytes()
                    if hashlib.sha256(desired).hexdigest() != staged_fp:
                        raise SpaceError('副本在准备期间发生变化', 409)
                plan.append((t, original, desired, original.read_bytes() if current is not None else None, current))
            if not plan:
                raise SpaceError('未登记目标文件，无需应用；GPU和命令副作用不属于文件回滚')
            rec['applyState'] = 'applying'
            rec['pendingOperation'] = 'rollback' if rollback else 'apply'
            rec['journal'] = []
            self.save(rec)
            changed = []
            try:
                for t, original, raw, previous, expected in plan:
                    if self.fingerprint(original) != expected:
                        raise SpaceError('写入前发现文件冲突：' + str(original), 409)
                    # Journal is flushed BEFORE mutation. A crash cannot masquerade as success.
                    rec['journal'].append({'original':str(original),'expected':expected,
                                           'desired':hashlib.sha256(raw).hexdigest() if raw is not None else None})
                    self.save(rec)
                    if raw is None:
                        original.unlink()
                    else:
                        self.write(original, raw, t['mode'] & 0o777)
                    changed.append((original, previous, raw, t))
                    if not rollback:
                        t['applied'] = hashlib.sha256(raw).hexdigest()
                rec['applyState'] = 'rolled-back' if rollback else 'applied'
                rec.pop('pendingOperation', None); rec.pop('lastError', None)
                self.save(rec)
            except Exception as exc:
                restore_errors = []
                for original, previous, written, t in reversed(changed):
                    try:
                        wanted = hashlib.sha256(written).hexdigest() if written is not None else None
                        if self.fingerprint(original) != wanted:
                            raise SpaceError('补偿恢复遇到后续修改')
                        if previous is None:
                            original.unlink()
                        else:
                            self.write(original, previous, t['mode'] & 0o777)
                    except Exception as restore:
                        restore_errors.append(str(restore))
                rec['applyState'] = 'needs-review' if restore_errors else state
                rec['lastError'] = str(exc) + ('；恢复失败：' + ';'.join(restore_errors) if restore_errors else '')
                self.save(rec)
                raise SpaceError('应用未成功：' + rec['lastError'], 409)
            return self.public(rec)
