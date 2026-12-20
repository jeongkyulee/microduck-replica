"""Studio 用户模型库；运行配置的成功以主程序实际加载回读为准。"""
import asyncio
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import tomllib
import uuid
from pathlib import Path

from .model_package import PackageError, extract_package, validate_policy
from .rpc import call_once

SCHEMA = 'microduck-studio-model-library/v1'
META = '.studio-model.json'
BASE = '/opt/robot/feetech-ft5-r5'
PREFLIGHT = BASE + '/robotd'
SLOTS = ('walk', 'sitstand', 'ground_pick', 'kick_left', 'kick_right', 'roulade', 'stand')
LABELS = dict(zip(SLOTS, ('걷기 / 유지', '앉기 / 일어서기', '숙여 줍기', '왼발 차기', '오른발 차기', '앞구르기', '서기 (단독)')))
SKILLS = {'sitstand': 'sit_toggle', 'ground_pick': 'ground_pick', 'kick_left': 'kick_left',
          'kick_right': 'kick_right', 'roulade': 'roulade'}
DEFAULT_KEYS = {'a': 'ground_pick', 'x': 'roulade', 'lb': 'kick_left', 'rb': 'kick_right', 'dpad_down': 'sit_toggle'}
BUTTONS = {'a': 'A', 'x': 'X', 'lb': 'LB', 'rb': 'RB', 'dpad_down': '십자 아래'}
JOINTS = ('left_hip_yaw,left_hip_roll,left_hip_pitch,left_knee,left_ankle,neck_pitch,'
          'head_pitch,head_yaw,head_roll,right_hip_yaw,right_hip_roll,right_hip_pitch,right_knee,right_ankle').split(',')
READBACK_TIMEOUT = 25.0
READBACK_POLL = 0.2


class ModelError(ValueError):
    def __init__(self, message, *, code=None, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def _json(path, limit=8 << 20):
    if path.is_symlink() or path.stat().st_size > limit:
        raise ValueError('파일이 링크이거나 크기 제한을 넘었어요')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('JSON 객체여야 해요')
    return value


def _atomic_json(path, value):
    """同目录临时文件、落盘、原子替换，避免掉电留下半份库记录。"""
    fd, name = tempfile.mkstemp(prefix='.write-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        if os.name != 'nt':
            dfd = os.open(path.parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _signature(contract):
    """HOME/P 是进程启动时安装的全局量，热换不能改变它们。"""
    try:
        if (type(contract.get('input_dim')) is not int or contract['input_dim'] != 61 or
                type(contract.get('output_dim')) is not int or contract['output_dim'] != 14 or
                contract.get('obs_normalizer') != 'baked_in_onnx'):
            raise ValueError('관측 인터페이스는 정규화된 61차원 입력 / 14차원 동작이어야 해요')
        model = contract['model']
        names = contract['onnx_metadata']['joint_names'].split(',')
        if names != JOINTS:
            raise ValueError('관절 순서가 달라요')
        rows = model['joints']
        if not isinstance(rows, list):
            raise ValueError('HOME 관절 수가 완전하지 않아요')
        homes = {}
        for name in JOINTS:
            matches = [r for r in rows if isinstance(r, dict) and r.get('name') == name]
            if len(matches) != 1:
                raise ValueError('HOME 관절 이름이 없거나 중복됐어요: ' + name)
            homes[name] = matches[0]['home_rad']
        if any(isinstance(homes[n], bool) or not isinstance(homes[n], (float, int))
               or not math.isfinite(homes[n]) for n in JOINTS):
            raise ValueError('HOME에 잘못된 각도가 있어요')
        actuators = model['actuators']
        if not isinstance(actuators, list) or len(actuators) != 1:
            raise ValueError('서보 P 파라미터가 완전하지 않아요')
        kp = actuators[0]['kp_fw']
        if isinstance(kp, bool) or not isinstance(kp, (int, float)) or not math.isfinite(kp) or int(kp) != kp:
            raise ValueError('서보 P 파라미터가 올바르지 않아요')
        return {'joints': names, 'home': [float(homes[n]) for n in JOINTS], 'kp_fw': int(kp)}
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
        raise ModelError(f'모델 제어 계약(HOME / 서보 P / 관절 순서)을 확인할 수 없어요: {exc}') from exc


class Models:
    def __init__(self, rd, log, state_dir, tune=None, root='/', validator=None, rpc=None):
        self.rd, self.log, self.tune = rd, log, tune
        self.root = Path(root)
        self.directory = Path(state_dir) / 'models'
        self.catalog = self.directory / 'library.json'
        self.validator, self.rpc = validator, rpc
        self._lock = asyncio.Lock()
        self._disk_lock = threading.RLock()

    def _local(self, path):
        if not isinstance(path, str) or not path.startswith('/'):
            raise ModelError('메인 프로그램의 모델 경로는 절대 경로여야 해요')
        return self.root / path.lstrip('/')

    def _remote(self, path):
        path = Path(path).resolve()
        if str(self.root) == '/':
            return str(path)
        try:
            return '/' + path.relative_to(self.root.resolve()).as_posix()
        except ValueError:
            # 用于电脑端独立 state 目录；生产 state 在 /var/lib 下。
            return path.as_posix()

    def _managed(self, path):
        try:
            self._local(path).resolve().relative_to(self.directory.resolve())
            return True
        except (ValueError, ModelError, OSError):
            return False

    def _init_dir(self):
        if self.directory.is_symlink():
            raise ModelError('모델 라이브러리 디렉터리는 심볼릭 링크일 수 없어요')
        self.directory.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _name(value):
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80 or any(ord(c) < 32 for c in value):
            raise ModelError('모델 이름은 보이는 문자 1–80자여야 해요')
        return value.strip()

    async def _call(self, method, params=None, timeout=2.0):
        if self.rpc is not None:
            return await self.rpc(method, params or {}, timeout=timeout)
        return await call_once(self.rd.addr, method, params, timeout=timeout, name='models', log=self.log)

    async def _snapshot(self):
        names = ('robot.policies', 'robot.busStatus', 'pad.bindings', 'robot.skills')
        values = await asyncio.gather(*(self._call(n) for n in names), return_exceptions=True)
        snap, errors = {}, []
        for name, val in zip(('policies', 'bus', 'bindings', 'skills'), values):
            if self._report_valid(name, val):
                snap[name] = val
            else:
                snap[name] = None
                errors.append(name)
        snap['error'] = '메인 프로그램 연결 또는 회신 확인에 실패해서 지금은 실행 설정을 확인할 수 없어요' if errors else None
        return snap

    @staticmethod
    def _report_valid(name, value):
        """空对象/半份报告不是权威回读，特别不能据此判定模型无人引用。"""
        if not isinstance(value, dict):
            return False
        def path_ok(path):
            return path is None or isinstance(path, str) and path.startswith('/')
        def rows_ok(key, check):
            rows = value.get(key)
            return isinstance(rows, list) and all(isinstance(row, dict) and check(row) for row in rows)
        if name == 'policies':
            if not isinstance(value.get('enabled'), bool) or not isinstance(value.get('skills'), list) or not all(isinstance(s, str) for s in value['skills']):
                return False
            if not rows_ok('slots', lambda r: isinstance(r.get('slot'), str) and r['slot'] in SLOTS and
                           path_ok(r.get('path')) and isinstance(r.get('overridden'), bool)):
                return False
            return sorted(r['slot'] for r in value['slots']) == sorted(SLOTS)
        if name == 'bus':
            lm = value.get('loaded_models')
            return isinstance(value.get('mode'), str) and isinstance(lm, dict) and all(
                isinstance(k, str) and (v is None or isinstance(v, dict) and path_ok(v.get('path'))) for k, v in lm.items())
        if name == 'bindings':
            return rows_ok('bindings', lambda r: isinstance(r.get('button'), str) and r['button'] in BUTTONS and
                           isinstance(r.get('skill'), str) and isinstance(r.get('overridden'), bool)) and sorted(
                               r['button'] for r in value['bindings']) == sorted(BUTTONS)
        if name == 'skills':
            return rows_ok('skills', lambda r: isinstance(r.get('name'), str) and path_ok(r.get('path'))) and isinstance(
                value.get('built_in'), list) and all(isinstance(n, str) for n in value['built_in'])
        return False

    @staticmethod
    def _idle_reason(snap):
        bus, pol = snap.get('bus'), snap.get('policies')
        if not isinstance(bus, dict) or not isinstance(pol, dict):
            return '메인 프로그램 연결 또는 회신 확인에 실패해서 토크 해제 상태를 확인할 수 없어요'
        native = bus.get('native')
        if not isinstance(native, dict) or native.get('torque_enabled') is not False or native.get('torque_state_confirmed') is not False:
            return '먼저 토크 해제하고, 메인 프로그램이 토크 해제됨을 확인한 뒤 모델이나 버튼을 바꾸세요'
        if bus.get('policy_enabled') is not False:
            return '먼저 정책을 멈추고 토크 해제한 뒤 모델이나 버튼을 바꾸세요'
        if bus.get('mode') != 'motion' or pol.get('enabled') is not True:
            return '현재 모드에서는 모델 실행기가 켜져 있지 않아요. 동작 모드로 돌아가서 토크 해제 상태를 유지하세요'
        if snap.get('error'):
            return snap['error']
        return None

    async def _require_idle(self):
        snap = await self._snapshot()
        reason = self._idle_reason(snap)
        if reason:
            raise ModelError(reason, status=409, code='not_idle')
        return snap

    @staticmethod
    def _rows(value, key):
        rows = value.get(key) if isinstance(value, dict) else None
        return rows if isinstance(rows, list) else []

    def _load_catalog(self):
        if not self.catalog.exists():
            return {'schema': SCHEMA, 'defaults': {}}, None
        try:
            data = _json(self.catalog, 1 << 20)
            if data.get('schema') != SCHEMA or not isinstance(data.get('defaults'), dict):
                raise ValueError('라이브러리 형식이 맞지 않아요')
            for slot, d in data['defaults'].items():
                if slot not in SLOTS or not isinstance(d, dict) or d.get('id') != 'builtin-' + slot:
                    raise ValueError('기본 모델 기록이 올바르지 않아요')
                path = d.get('path')
                disabled = d.get('disabled') is True and slot != 'walk' and path is None
                if not disabled and (not isinstance(path, str) or not path.startswith('/') or self._managed(path)):
                    raise ValueError('기본 복원 경로가 올바르지 않거나 가져오기 라이브러리를 가리켜요')
                self._name(d.get('name'))
                if d.get('sha256') is not None and (not isinstance(d['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', d['sha256'])):
                    raise ValueError('기본 모델 다이제스트가 올바르지 않아요')
                sig = d.get('signature')
                if sig is not None:
                    if not isinstance(sig, dict) or sig.get('joints') != JOINTS or not isinstance(sig.get('home'), list) or len(sig['home']) != len(JOINTS):
                        raise ValueError('기본 HOME 계약 기록이 올바르지 않아요')
                    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in sig['home']):
                        raise ValueError('기본 HOME에 잘못된 각도가 있어요')
                    if type(sig.get('kp_fw')) is not int or not 1 <= sig['kp_fw'] <= 32:
                        raise ValueError('기본 서보 P 기록이 올바르지 않아요')
            return data, None
        except (OSError, ValueError, RecursionError, OverflowError) as exc:
            return {'schema': SCHEMA, 'defaults': {}}, f'모델 라이브러리의 기본 기록이 손상돼서 설정 변경을 막았어요: {exc}'

    def _read_library(self, snap=None):
        with self._disk_lock:
            self._init_dir()
            catalog, error = self._load_catalog()
            if not self.catalog.exists() and snap and not snap.get('error'):
                defaults = self._capture_defaults(snap)
                if defaults:
                    catalog['defaults'] = defaults
                    _atomic_json(self.catalog, catalog)
            entries = []
            for child in sorted(self.directory.iterdir()):
                if not re.fullmatch(r'[a-f0-9]{32}', child.name) or child.is_symlink() or not child.is_dir():
                    continue
                try:
                    entry = _json(child / META, 64 << 10)
                    if entry.get('id') != child.name or entry.get('slot') not in SLOTS or not isinstance(entry.get('sha256'), str) or not re.fullmatch(r'[a-f0-9]{64}', entry['sha256']):
                        raise ValueError('모델 식별 기록이 올바르지 않아요')
                    entry['name'] = self._name(entry.get('name'))
                    entry['path'] = self._remote(child / 'policy.onnx')
                    entry['source'] = 'imported'
                    entry['installed'] = self._local(entry['path']).is_file() and not self._local(entry['path']).is_symlink()
                    entries.append(entry)
                except (ValueError, OSError, RecursionError) as exc:
                    error = error or f'모델 {child.name[:8]}의 기록을 읽을 수 없어요: {exc}'
            builtins = [dict(d, source='builtin', slot=s,
                             installed=self._local(d['path']).is_file() and not self._local(d['path']).is_symlink())
                        for s, d in catalog['defaults'].items() if not d.get('disabled')]
            return catalog, builtins + entries, error

    def _capture_defaults(self, snap):
        """优先随镜像的档案；只在首次建立库时记原始显式路径。"""
        candidates, names = {}, {}
        try:
            profile = _json(self._local(BASE + '/management-profile.json'))
            for row in self._rows(profile, 'builtin_models'):
                if not isinstance(row, dict) or row.get('slot') not in SLOTS:
                    continue
                ident = row.get('id')
                if isinstance(ident, str) and re.fullmatch(r'[A-Za-z0-9_-]+', ident):
                    candidates[row['slot']] = BASE + '/models/' + ident + '/policy.onnx'
                    names[row['slot']] = row.get('name')
        except (OSError, ValueError):
            pass
        for row in self._rows(snap.get('policies'), 'slots'):
            if isinstance(row, dict) and row.get('slot') in SLOTS:
                candidates.setdefault(row['slot'], row.get('path'))
        defaults = {}
        tune_names = (getattr(self.tune, 'disk', {}) or {}).get('builtin_names', {})
        for slot, path in candidates.items():
            if not isinstance(path, str) or not path.startswith('/') or self._managed(path):
                continue
            local = self._local(path)
            if not local.is_file() or local.is_symlink():
                continue
            sig, task, sha = None, None, None
            try:
                con = _json(local.with_name('deployment-contract.json'))
                sig, task = _signature(con), con.get('task')
            except (OSError, ValueError):
                pass
            try:
                sha = hashlib.sha256(local.read_bytes()).hexdigest()
            except OSError:
                pass
            defaults[slot] = {'id': 'builtin-' + slot, 'path': path,
                              'name': names.get(slot) or tune_names.get(local.parent.name) or LABELS[slot],
                              'task': task, 'sha256': sha, 'signature': sig}
        for row in self._rows(snap.get('policies'), 'slots'):
            slot = row.get('slot')
            if slot in SLOTS and slot != 'walk' and slot not in defaults and row.get('path') is None:
                defaults[slot] = {'id': 'builtin-' + slot, 'path': None, 'name': LABELS[slot] + ' (기본 미설치)',
                                  'task': None, 'sha256': None, 'signature': None, 'disabled': True}
        return defaults

    def _validator_available(self):
        return self.validator is not None or self._local(PREFLIGHT).is_file()

    def _runtime_env(self):
        env = dict(os.environ)
        if str(self.root) != '/' or os.name == 'nt':
            return env
        try:
            result = subprocess.run(['systemctl', 'show', 'robotd.service', '--property=Environment', '--value'],
                                    capture_output=True, text=True, timeout=3, shell=False)
            if result.returncode == 0:
                for item in shlex.split(result.stdout):
                    key, sep, value = item.partition('=')
                    if sep and key in ('ORT_DYLIB_PATH', 'LD_LIBRARY_PATH'):
                        env[key] = value
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        return env

    def _preflight(self, path):
        if self.validator is not None:
            result = self.validator(path)
        else:
            if not self._validator_available():
                raise ModelError('이 보드에 신뢰할 수 있는 모델 실행기가 없어서 ONNX 사전 검사를 할 수 없어요', status=503)
            result = validate_policy(path, str(self._local(PREFLIGHT)), env=self._runtime_env())
        if not isinstance(result, dict) or result.get('valid') is not True:
            raise ModelError('모델 실행기 사전 검사를 통과하지 못했어요: ' + str((result or {}).get('error', '유효하다고 확인되지 않음') if isinstance(result, dict) else '잘못된 결과가 돌아옴'))

    def _install(self, path, name):
        ident = uuid.uuid4().hex
        stage, final = self.directory / ('.stage-' + ident), self.directory / ident
        try:
            self._init_dir()
            data = extract_package(Path(path), stage)
            self._preflight(stage / data['onnx'])
            slot = data.get('slot')
            if slot not in SLOTS:
                raise ModelError('이 모델의 동작 용도를 알 수 없어서 지금은 설치할 수 없어요')
            record = {'id': ident, 'name': self._name(name or data.get('name') or LABELS[slot]),
                      'task': data['task'], 'slot': slot, 'sha256': data['sha256'], 'files': data['files']}
            _atomic_json(stage / META, record)
            os.replace(stage, final)
        except (PackageError, OSError, KeyError, TypeError) as exc:
            raise ModelError(f'모델 가져오기에 실패했어요: {exc}') from exc
        finally:
            if stage.exists():
                shutil.rmtree(stage)

    async def import_package(self, path, name=''):
        if not isinstance(name, str):
            raise ModelError('모델 이름은 문자열이어야 해요')
        if name:
            self._name(name)
        async with self._lock:
            snap = await self._snapshot()
            _, _, error = await self._disk(self._read_library, snap)
            if error:
                raise ModelError(error, status=409)
            await asyncio.to_thread(self._install, path, name)
        return await self.view()

    @staticmethod
    def _references(snap):
        paths = set()
        for key, field in (('policies', 'slots'), ('skills', 'skills')):
            for row in Models._rows(snap.get(key), field):
                if isinstance(row, dict) and isinstance(row.get('path'), str):
                    paths.add(row['path'])
        lm = (snap.get('bus') or {}).get('loaded_models')
        if isinstance(lm, dict):
            paths.update(v['path'] for v in lm.values() if isinstance(v, dict) and isinstance(v.get('path'), str))
        return paths

    def _configured_refs(self):
        """配置先落盘、加载后失败时，运行快照可能还是旧文件；不能遗漏重启引用。"""
        path = self._local('/etc/robot/feetech-ft5/robotd.toml')
        try:
            if path.stat().st_size > 2 << 20:
                raise ValueError('설정 파일이 크기 제한을 넘었어요')
            with path.open('rb') as f:
                data = tomllib.load(f)
            policy = data.get('policy')
            if not isinstance(policy, dict):
                raise ValueError('policy 설정이 없어요')
            rows = policy.get('skill', [])
            if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
                raise ValueError('policy.skill 형식이 올바르지 않아요')
            paths = [policy.get(s) for s in SLOTS] + [r.get('path') for r in rows]
            if any(p is not None and (not isinstance(p, str) or p != 'none' and not p.startswith('/')) for p in paths):
                raise ValueError('모델 설정 경로가 올바르지 않아요')
            return {p for p in paths if p and p != 'none'}, None
        except (OSError, ValueError, RecursionError) as exc:
            return set(), f'메인 프로그램의 저장된 설정을 읽을 수 없어서 모델을 삭제해도 되는지 확인할 수 없어요: {exc}'

    def _normalize_refs(self, refs):
        try:
            return {self._remote(self._local(path).resolve()) for path in refs}
        except (OSError, RuntimeError) as exc:
            raise ModelError(f'모델 참조 경로를 해석할 수 없어서 삭제해도 되는지 확인할 수 없어요: {exc}') from exc

    @staticmethod
    def _delete_reason(item, snap, refs, config_error):
        if item['source'] == 'builtin':
            return '기본 내장 모델은 삭제할 수 없어요'
        if snap['error'] or config_error:
            return snap['error'] or config_error
        policies = snap.get('policies') or {}
        if policies.get('change_error') or any(r.get('error') for r in Models._rows(policies, 'slots')):
            return '메인 프로그램의 모델 로드에 오류가 있어서 이전 설정의 참조를 확인할 수 없어요. 먼저 로드 문제를 해결하세요'
        if item['path'] in refs:
            return '모델이 아직 실행 슬롯, 스킬 또는 저장된 설정에서 쓰이고 있어요. 먼저 다른 모델로 바꾸거나 기본값으로 되돌리세요'
        return None

    async def view(self):
        snap = await self._snapshot()
        try:
            catalog, entries, library_error = await asyncio.to_thread(self._read_library, snap)
        except (OSError, ValueError) as exc:
            catalog, entries, library_error = {'defaults': {}}, [], f'모델 라이브러리를 읽을 수 없어요: {exc}'
        reason = library_error or self._idle_reason(snap)
        by_path = {i['path']: i['id'] for i in entries}
        slot_rows = {r.get('slot'): r for r in self._rows(snap.get('policies'), 'slots') if isinstance(r, dict)}
        refs = self._references(snap)
        configured, config_error = await asyncio.to_thread(self._configured_refs)
        refs.update(configured)
        try:
            refs = await asyncio.to_thread(self._normalize_refs, refs)
        except ModelError as exc:
            config_error = str(exc)
        slots = []
        for slot in SLOTS:
            row = slot_rows.get(slot, {})
            default = catalog['defaults'].get(slot, {})
            slots.append({'slot': slot, 'label': LABELS[slot], 'model_id': by_path.get(row.get('path')),
                          'path': row.get('path'), 'error': row.get('error'), 'default_id': default.get('id'),
                          'default_disabled': default.get('disabled') is True,
                          'is_default': bool(default and row and row.get('path') == default.get('path') and not row.get('error'))})
        slots_by_name = {s['slot']: s for s in slots}
        bindings = []
        for row in self._rows(snap.get('bindings'), 'bindings'):
            if not isinstance(row, dict) or row.get('button') not in BUTTONS:
                continue
            b, skill = row['button'], row.get('skill')
            slot = next((s for s, sk in SKILLS.items() if sk == skill), None)
            bindings.append({'button': b, 'label': BUTTONS[b], 'slot': slot, 'skill': skill,
                             'model_id': slots_by_name.get(slot, {}).get('model_id'), 'default_skill': DEFAULT_KEYS[b],
                             'overridden': row.get('overridden'), 'error': row.get('error')})
        items = []
        active = (snap.get('bus') or {}).get('active_model')
        for entry in entries:
            path, slot = entry['path'], entry['slot']
            chosen = [s['slot'] for s in slots if s.get('path') == path]
            delete_reason = self._delete_reason(entry, snap, refs, config_error)
            file_reason = None if entry['installed'] else '모델의 policy.onnx 파일이 없거나 안전하지 않아요. 다시 가져오세요'
            items.append({'id': entry['id'], 'name': entry['name'], 'source': entry['source'], 'task': entry.get('task'),
                          'suggested_slot': slot, 'allowed_slots': [slot], 'slots': chosen,
                          'running': bool(isinstance(active, dict) and active.get('path') == path),
                          'buttons': [b['button'] for b in bindings if b.get('model_id') == entry['id']],
                          'can_delete': delete_reason is None, 'reason': file_reason or delete_reason,
                          'sha12': (entry.get('sha256') or '')[:12] or None, 'path': path, 'installed': entry['installed']})
        available = await asyncio.to_thread(self._validator_available)
        reason = reason or (None if available else '이 보드에 신뢰할 수 있는 모델 실행기가 없어서 모델을 사전 검사할 수 없어요')
        return {'items': items, 'slots': slots, 'bindings': bindings,
                'buttons': [{'button': b, 'label': l} for b, l in BUTTONS.items()],
                'capabilities': {'import': available and not library_error, 'select': reason is None,
                                 'rename': not library_error, 'delete': not snap['error'] and not config_error and not library_error,
                                 'reason': reason, 'import_reason': library_error or (None if available else '이 보드에 신뢰할 수 있는 모델 실행기가 없어서 모델을 사전 검사할 수 없어요')},
                'error': library_error or snap['error']}

    async def _library(self, snap):
        catalog, entries, error = await self._disk(self._read_library, snap)
        if error:
            raise ModelError(error, status=409, code='library_corrupt')
        return catalog, entries

    @staticmethod
    async def _disk(function, *args):
        try:
            return await asyncio.to_thread(function, *args)
        except ModelError:
            raise
        except (OSError, ValueError) as exc:
            raise ModelError(f'모델 파일을 읽거나 저장하지 못했어요: {exc}', status=503) from exc

    @staticmethod
    def _item(entries, ident):
        item = next((i for i in entries if i['id'] == ident), None)
        if item is None:
            raise ModelError('이 모델을 찾을 수 없어요. 목록을 새로고침하세요')
        return item

    def _rename(self, item, catalog, name):
        with self._disk_lock:
            if item['source'] == 'builtin':
                catalog['defaults'][item['slot']]['name'] = name
                _atomic_json(self.catalog, catalog)
            else:
                path = self.directory / item['id'] / META
                record = _json(path, 64 << 10)
                record['name'] = name
                _atomic_json(path, record)

    def _delete(self, item):
        if not re.fullmatch(r'[a-f0-9]{32}', item['id']):
            raise ModelError('모델 디렉터리 식별자가 올바르지 않아요')
        target = self.directory / item['id']
        if target.is_symlink() or target.resolve().parent != self.directory.resolve():
            raise ModelError('모델 디렉터리 경로가 안전하지 않아요')
        shutil.rmtree(target)

    def _check_compatibility(self, item, catalog, snap):
        baseline = (catalog['defaults'].get('walk') or {}).get('signature')
        if not isinstance(baseline, dict):
            raise ModelError('부팅 시 걷기 모델의 HOME / 서보 P 계약이 없어서 안전하게 바로 교체할 수 있는지 확인할 수 없어요')
        target = _signature(_json(self._local(item['path']).with_name('deployment-contract.json')))
        current_path = next((r.get('path') for r in self._rows(snap['policies'], 'slots')
                             if isinstance(r, dict) and r.get('slot') == 'walk'), None)
        if not current_path:
            raise ModelError('현재 걷기 모델의 제어 계약을 확인할 수 없어요')
        current = _signature(_json(self._local(current_path).with_name('deployment-contract.json')))
        for candidate in (current, target):
            if candidate.get('joints') != baseline.get('joints'):
                raise ModelError('모델의 관절 순서가 부팅 시 제어 계약과 달라서 바로 교체할 수 없어요')
            if candidate.get('kp_fw') != baseline.get('kp_fw'):
                raise ModelError('모델의 서보 P가 부팅 시 제어 계약과 달라요. 다시 배포하고 메인 프로그램을 재시작해야 해요')
            a, b = candidate.get('home'), baseline.get('home')
            if not isinstance(a, list) or not isinstance(b, list) or len(a) != len(b) or any(abs(x - y) > 1e-8 for x, y in zip(a, b)):
                raise ModelError('모델의 HOME 서기 자세가 부팅 시 제어 계약과 달라요. 다시 배포하고 메인 프로그램을 재시작해야 해요')
        if item['source'] == 'imported':
            digest = hashlib.sha256(self._local(item['path']).read_bytes()).hexdigest()
            if digest != item['sha256']:
                raise ModelError('가져온 모델 파일이 바뀌어서 SHA256 검증을 통과하지 못했어요. 다시 가져오세요')
        self._preflight(self._local(item['path']))

    def _check_selection_files(self, item, catalog, snap):
        try:
            self._check_compatibility(item, catalog, snap)
        except ModelError:
            raise
        except (OSError, ValueError, OverflowError) as exc:
            raise ModelError(f'모델 파일과 배포 계약을 읽거나 사전 검사할 수 없어요: {exc}') from exc

    async def _write_rpc(self, method, params):
        result = await self._call(method, params, timeout=8.0)
        if not isinstance(result, dict) or result.get('accepted') is not True:
            raise ModelError('메인 프로그램이 설정 변경을 거부했어요: ' + str((result or {}).get('reason', '수락이 확인되지 않음') if isinstance(result, dict) else '결과가 돌아오지 않음'), status=409)

    async def _wait_loaded(self, slot, path, expected_skill=None):
        deadline = time.monotonic() + READBACK_TIMEOUT
        last = '모델이 로드됐다는 회신을 아직 받지 못했어요'
        while True:
            snap = await self._snapshot()
            rows = {r.get('slot'): r for r in self._rows(snap.get('policies'), 'slots') if isinstance(r, dict)}
            row = rows.get(slot, {})
            lm = (snap.get('bus') or {}).get('loaded_models')
            lm = lm if isinstance(lm, dict) else {}
            actual = lm.get(slot)
            expected = None if path == 'none' else path
            error = snap['error'] or (snap.get('policies') or {}).get('change_error') or row.get('error')
            skill_ok = True
            if expected_skill:
                sk, skpath = expected_skill
                cfg = next((r for r in self._rows(snap.get('skills'), 'skills') if isinstance(r, dict) and r.get('name') == sk), {})
                loaded = lm.get(sk)
                skill_ok = cfg.get('path') == skpath and isinstance(loaded, dict) and loaded.get('path') == skpath
            loaded_ok = actual is None if expected is None else isinstance(actual, dict) and actual.get('path') == expected
            if not error and row and row.get('path') == expected and isinstance(row.get('overridden'), bool) and loaded_ok and skill_ok:
                return
            last = str(error or ('슬롯 경로와 실제 로드된 모델이 아직 일치하지 않아요' if not loaded_ok else '스킬 모델 또는 슬롯 회신이 아직 일치하지 않아요'))
            if time.monotonic() >= deadline:
                raise ModelError('모델 로드가 확인되지 않았어요: ' + last, status=503, code='load_unconfirmed')
            await asyncio.sleep(READBACK_POLL)

    async def _select(self, item, slot, catalog, snap):
        if slot not in SLOTS or item['slot'] != slot:
            raise ModelError('이 모델의 용도가 선택한 실행 슬롯과 맞지 않아요')
        if not item.get('installed'):
            raise ModelError('모델의 policy.onnx 파일이 없거나 안전하지 않아요. 다시 가져오세요')
        await asyncio.to_thread(self._check_selection_files, item, catalog, snap)
        # 预检可能持续数秒；写配置前重新确认卸力，不能沿用预检前的状态。
        snap = await self._require_idle()
        old = next((r.get('path') for r in self._rows(snap['policies'], 'slots')
                    if isinstance(r, dict) and r.get('slot') == slot), None)
        if old is None and slot == 'walk':
            raise ModelError('현재 걷기 모델의 경로를 알 수 없어서 되돌릴 대상을 저장할 수 없어요')
        canonical = SKILLS.get(slot)
        if canonical and canonical not in snap['policies'].get('skills', []) and canonical not in snap['skills'].get('built_in', []):
            raise ModelError('메인 프로그램에 이 동작 스킬이 없어요. 모델 슬롯만 바꾸고 선택됐다고 할 수는 없어요')
        skill = next((r for r in self._rows(snap['skills'], 'skills')
                      if isinstance(r, dict) and r.get('name') == canonical and isinstance(r.get('path'), str)), None)
        changed_skill = skill is not None and slot not in ('sitstand', 'ground_pick') and skill['path'] != item['path']
        expected_skill = (canonical, item['path']) if changed_skill else None
        try:
            await self._write_rpc('robot.loadPolicy', {'slot': slot, 'path': item['path']})
            if changed_skill:
                await self._require_idle()
                await self._write_rpc('robot.setSkill', {'name': canonical, 'path': item['path']})
            await self._wait_loaded(slot, item['path'], expected_skill)
        except Exception as exc:
            try:
                await self._require_idle()
                await self._write_rpc('robot.loadPolicy', {'slot': slot, 'path': old or 'none'})
                if changed_skill:
                    await self._write_rpc('robot.setSkill', {'name': canonical, 'path': skill['path']})
                await self._wait_loaded(slot, old or 'none', (canonical, skill['path']) if changed_skill else None)
            except Exception as rollback:
                raise ModelError(f'모델 전환에 실패했어요: {exc}; 이전 설정으로 되돌리기도 확인되지 않았어요: {rollback}', status=503, code='rollback_failed') from exc
            raise ModelError(f'모델 전환에 실패했어요: {exc}; 원래 모델로 되돌렸어요', status=503, code='load_failed') from exc

    async def _restore_disabled(self, slot, snap):
        old = next((r.get('path') for r in self._rows(snap['policies'], 'slots') if r['slot'] == slot), None)
        try:
            await self._require_idle()
            await self._write_rpc('robot.loadPolicy', {'slot': slot, 'path': 'none'})
            await self._wait_loaded(slot, 'none')
        except Exception as exc:
            try:
                await self._require_idle()
                await self._write_rpc('robot.loadPolicy', {'slot': slot, 'path': old or 'none'})
                await self._wait_loaded(slot, old or 'none')
            except Exception as rollback:
                raise ModelError(f'기본 미설치 상태로 되돌리기에 실패했어요: {exc}; 되돌리기도 확인되지 않았어요: {rollback}', status=503, code='rollback_failed') from exc
            raise ModelError(f'기본 미설치 상태로 되돌리기에 실패했어요: {exc}; 원래 설정으로 되돌렸어요', status=503, code='load_failed') from exc

    async def _wait_bindings(self, expected):
        deadline = time.monotonic() + READBACK_TIMEOUT
        while True:
            try:
                data = await self._call('pad.bindings')
                rows = {r.get('button'): r for r in self._rows(data, 'bindings') if isinstance(r, dict)}
                if all(b in rows and rows[b].get('skill') == spec['skill'] and
                       rows[b].get('overridden') is spec['overridden'] and not rows[b].get('error')
                       for b, spec in expected.items()):
                    return
            except Exception:
                pass
            if time.monotonic() >= deadline:
                raise ModelError('버튼 설정을 쓴 뒤 회신으로 확인하지 못했어요', status=503)
            await asyncio.sleep(READBACK_POLL)

    async def _bind(self, args, snap):
        op = args['op']
        rows = {r.get('button'): r for r in self._rows(snap['bindings'], 'bindings') if isinstance(r, dict)}
        changes = []
        if op == 'reset_bindings':
            changes = [(b, None) for b in BUTTONS]
        else:
            button = args.get('button')
            if not isinstance(button, str) or button not in BUTTONS:
                raise ModelError('A, X, LB, RB, 십자 아래 버튼만 지원해요')
            skill = ''
            if op == 'bind':
                slot = args.get('slot')
                if not isinstance(slot, str) or slot not in SKILLS:
                    raise ModelError('걷기와 단독 서기는 버튼에 할당할 수 있는 단발 스킬이 아니에요')
                selected = next((r for r in self._rows(snap['policies'], 'slots')
                                 if isinstance(r, dict) and r.get('slot') == slot), {})
                if not selected.get('path') or selected.get('error'):
                    raise ModelError('이 동작에 쓸 수 있는 모델이 아직 없어요. 먼저 모델을 선택하세요')
                skill = SKILLS[slot]
                current = rows.get(button, {}).get('skill')
                if current and current != skill and args.get('replace') is not True:
                    label = next((LABELS[s] for s, sk in SKILLS.items() if sk == current), current)
                    raise ModelError(f'{BUTTONS[button]} 버튼은 지금 ‘{label}’에 쓰이고 있어요. 바꾸기를 확인한 뒤 변경하세요', status=409, code='binding_conflict')
            changes = [(button, skill)]
        if any(b not in rows or not isinstance(rows[b].get('skill'), str) or not isinstance(rows[b].get('overridden'), bool) for b, _ in changes):
            raise ModelError('버튼의 원래 설정 회신이 완전하지 않아서 되돌릴 대상을 저장할 수 없어요', status=503)
        attempted = []
        try:
            expected = {}
            for button, skill in changes:
                await self._require_idle()
                attempted.append(button)
                params = {'button': button}
                if skill is not None:
                    params['skill'] = skill
                await self._write_rpc('pad.bind', params)
                target_skill = DEFAULT_KEYS[button] if skill is None else skill
                expected[button] = {'skill': target_skill, 'overridden': target_skill != DEFAULT_KEYS[button]}
            await self._wait_bindings(expected)
        except Exception as exc:
            try:
                for button in reversed(attempted):
                    await self._require_idle()
                    params = {'button': button}
                    if rows[button]['overridden']:
                        params['skill'] = rows[button]['skill']
                    await self._write_rpc('pad.bind', params)
                await self._wait_bindings({b: rows[b] for b in attempted})
            except Exception as rollback:
                raise ModelError(f'버튼 변경에 실패했어요: {exc}; 원래 버튼 설정으로 되돌리기도 확인되지 않았어요: {rollback}', status=503, code='rollback_failed') from exc
            raise ModelError(f'버튼 변경에 실패했어요: {exc}; 원래 버튼 설정으로 되돌렸어요', status=503, code='binding_failed') from exc

    async def handle(self, args, by=None):
        if not isinstance(args, dict) or args.get('op') not in ('rename', 'select', 'restore', 'delete', 'bind', 'unbind', 'reset_bindings'):
            raise ModelError('지원하지 않는 모델 관리 작업이에요')
        op = args['op']
        async with self._lock:
            snap = await self._snapshot()
            catalog, entries = await self._library(snap)
            if op == 'rename':
                item = self._item(entries, args.get('id'))
                await self._disk(self._rename, item, catalog, self._name(args.get('name')))
            elif op == 'delete':
                item = self._item(entries, args.get('id'))
                refs, config_error = await asyncio.to_thread(self._configured_refs)
                refs.update(self._references(snap))
                refs = await asyncio.to_thread(self._normalize_refs, refs)
                reason = self._delete_reason(item, snap, refs, config_error)
                if reason:
                    raise ModelError(reason, status=409, code='model_in_use')
                await self._disk(self._delete, item)
            else:
                reason = self._idle_reason(snap)
                if reason:
                    raise ModelError(reason, status=409, code='not_idle')
                if op in ('select', 'restore'):
                    slot = args.get('slot')
                    if slot not in SLOTS:
                        raise ModelError('이 모델 실행 슬롯을 알 수 없어요')
                    ident = args.get('id') if op == 'select' else (catalog['defaults'].get(slot) or {}).get('id')
                    if not ident:
                        raise ModelError('이 동작의 기본 내장 모델이 저장돼 있지 않아서 되돌릴 수 없어요')
                    if op == 'restore' and catalog['defaults'][slot].get('disabled'):
                        await self._restore_disabled(slot, snap)
                    else:
                        item = self._item(entries, ident)
                        await self._select(item, slot, catalog, snap)
                else:
                    await self._bind(args, snap)
        if self.log:
            self.log.write('모델 관리 설정이 확인됐어요', cat='models', raw=f'op={op}; by={by or "web"}')
        return await self.view()
