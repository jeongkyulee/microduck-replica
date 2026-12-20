"""写进主程序：把舵机零位、方向、IMU 方向一次写进 robotd 的标定文件。

为什么要有这一个文件：舵机页的中位校准只改舵机自己的 EEPROM，方向只存在 Studio 的
servo-directions.json，IMU 方向只在页面里算出来。robotd 读的是另一个文件
/etc/robot/feetech-ft5/hd1910-calibration.toml；运动模式下它没写好就会卡在 waiting_for_bus，鸭子站不起来。

这里做三件事：
- 记下 Studio 这边做过什么（state 目录的 servo-centered.json、imu-pending.json）；
- 算「准备情况」、拼要写的内容（跟 root 小助手共用同一套组 TOML / 校验的代码，小助手那边复制了一份）；
- 接 calib.op：preview 给页面看要写什么，commit 调小助手（dry_run=False）真正写、重启主程序。

小助手是独立的 root 脚本，不能 import Studio；所以 build_calibration / render_calibration /
validate_calibration 这三个函数在 deploy/microduck-helper 里有一份逐字相同的副本，
tests/test_commit.py 会拿同一份输入核对两边的输出完全一样。
"""
import json
import math
import os
import tempfile
import threading
import time

JOINT_ORDER = (
    "left_hip_yaw", "left_hip_roll", "left_hip_pitch", "left_knee", "left_ankle",
    "neck_pitch", "head_pitch", "head_yaw", "head_roll", "mouth",
    "right_hip_yaw", "right_hip_roll", "right_hip_pitch", "right_knee", "right_ankle",
)
JOINT_ID = {
    "left_hip_yaw": 20, "left_hip_roll": 21, "left_hip_pitch": 22, "left_knee": 23, "left_ankle": 24,
    "neck_pitch": 30, "head_pitch": 31, "head_yaw": 32, "head_roll": 33, "mouth": 34,
    "right_hip_yaw": 10, "right_hip_roll": 11, "right_hip_pitch": 12, "right_knee": 13, "right_ankle": 14,
}
JOINT_IDS = JOINT_ID       # 旧名字（Studio 别的模块 / 测试在用）
# fork robotd 的官方 HOME（deployment.rs 的 DEFAULT_POSITION），按 JOINT_ORDER
HOME_RAD = {
    "left_hip_yaw": 0.0, "left_hip_roll": -0.0873, "left_hip_pitch": -0.4579, "left_knee": -0.0049,
    "left_ankle": 0.453, "neck_pitch": 0.3491, "head_pitch": 0.3491, "head_yaw": 0.0, "head_roll": 0.0,
    "mouth": 0.0, "right_hip_yaw": 0.0, "right_hip_roll": 0.0873, "right_hip_pitch": 0.4579,
    "right_knee": 0.0049, "right_ankle": -0.453,
}
# 真鸭子上用的标准限位（度）：左右髋偏航是镜像的
LIMITS_DEG = {
    "left_hip_yaw": (-25.0, 30.0), "left_hip_roll": (-22.0, 22.0), "left_hip_pitch": (-90.0, 90.0),
    "left_knee": (-90.0, 90.0), "left_ankle": (-70.0, 70.0),
    "neck_pitch": (-90.0, 70.0), "head_pitch": (-90.0, 90.0), "head_yaw": (-170.0, 170.0),
    "head_roll": (-20.0, 20.0), "mouth": (-5.0, 30.0),
    "right_hip_yaw": (-30.0, 25.0), "right_hip_roll": (-22.0, 22.0), "right_hip_pitch": (-90.0, 90.0),
    "right_knee": (-90.0, 90.0), "right_ankle": (-70.0, 70.0),
}
IMU_SOURCES = ("bus", "bno08x", "lsm6dsv16x")
CHIP_CN = {"bus": "버스 보드 (ID 200)", "bno08x": "BNO085 (I²C)", "lsm6dsv16x": "LSM6DSV16X (I²C)"}
DEFAULT_BUS_QUAT = [math.sqrt(0.5), 0.0, math.sqrt(0.5), 0.0]     # fork imu.rs: SflpDecoder::DEFAULT_MOUNT
# 第 2 步标了已完成 / 跳过、主程序里方向没确认、IMU 页也没校过时，第 3 步按这些「默认装法」写（任务 17，用户 10-21：
# 「我一直跳过跳过，最后还是不进运动模式」）。总线小板用文件里现有的 imu_mount_quat（出厂就是上面的官方装法）
DEFAULT_MOUNTS = {
    "bno08x": [0.5, 0.5, 0.5, 0.5],                                  # fork duck-control/src/trunk_imu.rs: BNO08X_DEFAULT_MOUNT
    # 复刻推荐装法：模块 x 朝下、z 朝前（二号鸭 10-17 实测）。fork 给的是单位四元数（「小板没有公认的朝上方向」），不用它
    "lsm6dsv16x": [0.7071067811865476, 0.0, 0.7071067811865476, 0.0],
}
DEFAULT_HOW = {"bus": "공식 장착 방식", "bno08x": "fork 기본 장착 방식", "lsm6dsv16x": "복제판 권장 장착 방식: 모듈 x축은 아래, z축은 앞"}
TOP_KEYS = ("motion_enabled", "imu_mount_verified", "imu_mount_quat", "imu_bus_protocol", "current_ma_per_count", "units_verified")
TAU = 2.0 * math.pi

SERVO_CENTERED = "servo-centered.json"
IMU_PENDING = "imu-pending.json"
COMMIT_LAST = "commit-last.json"
COMMIT_WAIT_S = 180.0


class CalibError(Exception):
    """要写进主程序的这份标定没过 robotd 的校验。消息直接给页面 / 人看。"""


class Refused(Exception):
    """现在不能做（准备没齐、读不到标定、小助手不在）。原因直接给页面看。"""


# ---------------- 组 TOML / 校验（小助手里有逐字相同的一份） ----------------

def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _quat(q, what):
    if not isinstance(q, (list, tuple)) or len(q) != 4 or not all(_is_num(x) for x in q):
        raise CalibError(f"{what}은(는) 유한한 숫자 4개 [w, x, y, z]여야 해요")
    return [float(x) for x in q]


def normalize_quat(q):
    """单位化；零向量、nan、inf 都拒。误差 1e-6 之内才算数（跟 robotd 一样）。"""
    v = _quat(q, "쿼터니언")
    n = math.sqrt(sum(x * x for x in v))
    if not math.isfinite(n) or n <= 1e-12:
        raise CalibError("쿼터니언이 영벡터라 정규화할 수 없어요")
    return [x / n for x in v]


def _num_text(v):
    return repr(float(v))


def _bool_text(v):
    return "true" if v else "false"


def build_calibration(current, joints, imu):
    """按现在文件里的 name / id，加这次的方向和 IMU 方向，组一份完整的标定。

    current：现在文件的字典（calibration-status 里的 calibration，或者 tomllib 读出来的）；
    joints：[{"id": int, "direction": 1|-1}, ... 15 个]；
    imu：{"source": "bus"|"bno08x"|"lsm6dsv16x", "quat": [w,x,y,z]}。
    """
    if not isinstance(current, dict):
        raise CalibError("메인 프로그램의 현재 캘리브레이션 파일이 객체가 아니에요")
    rows = current.get("joints")
    if not isinstance(rows, list):
        raise CalibError("메인 프로그램의 현재 캘리브레이션 파일에 joints가 없어요")
    by_name = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            raise CalibError("메인 프로그램의 현재 캘리브레이션 파일에 name이 없는 관절 항목이 있어요")
        name = row["name"]
        if name not in JOINT_ID:
            raise CalibError(f"메인 프로그램의 현재 캘리브레이션 파일에 알 수 없는 관절이 있어요: {name}")
        if name in by_name:
            raise CalibError(f"메인 프로그램의 현재 캘리브레이션 파일에 {name}이(가) 두 번 나와요")
        by_name[name] = row
    if set(by_name) != set(JOINT_ORDER):
        missing = [n for n in JOINT_ORDER if n not in by_name]
        raise CalibError("메인 프로그램의 현재 캘리브레이션 파일이 공식 관절 15개 구성이 아니에요" + (f" (빠진 관절: {', '.join(missing)})" if missing else ""))

    if not isinstance(joints, list) or len(joints) != 15:
        raise CalibError("joints는 정확히 15개의 {id, direction}이어야 해요")
    dirs = {}
    for row in joints:
        if not isinstance(row, dict) or not _is_int(row.get("id")) or row.get("direction") not in (-1, 1):
            raise CalibError("joints의 각 항목은 {id: 정수, direction: 1 또는 -1}이어야 해요")
        if row["id"] in dirs:
            raise CalibError(f"joints에 id {row['id']}이(가) 두 번 나와요")
        dirs[row["id"]] = row["direction"]
    file_ids = {row.get("id") for row in by_name.values()}
    if set(dirs) != file_ids:
        raise CalibError(f"이번 서보 15개 ({sorted(dirs)})가 메인 프로그램 파일의 것 ({sorted(file_ids, key=str)})과 맞지 않아요")

    out_joints = []
    for name in JOINT_ORDER:
        src = by_name[name]
        jid = src.get("id")
        if not _is_int(jid):
            raise CalibError(f"{name}의 id가 정수가 아니에요")
        lo, hi = LIMITS_DEG[name]
        out_joints.append({
            "name": name, "id": jid, "zero_raw": 2048, "direction": dirs[jid], "calibrated": True,
            "min_rad": math.radians(lo), "max_rad": math.radians(hi),
        })

    out = {
        "motion_enabled": True,
        "imu_mount_verified": bool(current.get("imu_mount_verified", False)),
        "imu_mount_quat": DEFAULT_BUS_QUAT,
        "current_ma_per_count": float(current.get("current_ma_per_count") or 0.0),
        "units_verified": bool(current.get("units_verified", False)),
        "imu_mounts": {},
        "joints": out_joints,
    }
    raw_bus = current.get("imu_mount_quat")
    if raw_bus is not None:
        out["imu_mount_quat"] = _quat(raw_bus, "imu_mount_quat")
    if "imu_bus_protocol" in current:
        protocol = current["imu_bus_protocol"]
        if protocol not in ("feetech", "dxl2"):
            raise CalibError("imu_bus_protocol은 feetech 또는 dxl2만 가능해요 (메인 프로그램이 검증한 뒤 기록)")
        out["imu_bus_protocol"] = protocol

    raw_mounts = current.get("imu_mounts")
    if isinstance(raw_mounts, dict):
        for kind in ("bno08x", "lsm6dsv16x"):
            mount = raw_mounts.get(kind)
            if mount is None:
                continue
            if not isinstance(mount, dict):
                raise CalibError(f"imu_mounts.{kind}이(가) 객체가 아니에요")
            out["imu_mounts"][kind] = {"quat": _quat(mount.get("quat"), f"imu_mounts.{kind}.quat"),
                                       "verified": bool(mount.get("verified", False))}

    if not isinstance(imu, dict):
        raise CalibError("imu는 객체여야 해요")
    source = imu.get("source")
    if source not in IMU_SOURCES:
        raise CalibError(f"imu.source는 bus / bno08x / lsm6dsv16x만 가능해요. 지금 값: {source!r}")
    quat = normalize_quat(imu.get("quat"))
    if source == "bus":
        out["imu_mount_quat"], out["imu_mount_verified"] = quat, True
    else:
        out["imu_mounts"][source] = {"quat": quat, "verified": True}
    return out


def _raw_position(zero_raw, radians, direction):
    return float(zero_raw) + float(radians) * float(direction) * 4096.0 / TAU


def validate_calibration(cal, source=None):
    """照 fork robotd 的 Calibration::validate 一条一条查。不过就抛 CalibError，说清哪颗、哪条。"""
    if not isinstance(cal, dict):
        raise CalibError("캘리브레이션이 객체가 아니에요")
    allowed = set(TOP_KEYS) | {"imu_mounts", "joints"}
    extra = sorted(set(cal) - allowed)
    if extra:
        raise CalibError(f"최상위에 알 수 없는 키가 있어요: {extra} (robotd가 파일 전체를 거부해요)")

    if not isinstance(cal.get("motion_enabled"), bool):
        raise CalibError("motion_enabled는 true / false여야 해요")
    if not isinstance(cal.get("imu_mount_verified"), bool):
        raise CalibError("imu_mount_verified는 true / false여야 해요")
    if "imu_bus_protocol" in cal and cal["imu_bus_protocol"] not in ("feetech", "dxl2"):
        raise CalibError("imu_bus_protocol은 feetech 또는 dxl2만 가능해요")
    if not _is_num(cal.get("current_ma_per_count")):
        raise CalibError("current_ma_per_count는 유한한 숫자여야 해요")
    if not isinstance(cal.get("units_verified"), bool):
        raise CalibError("units_verified는 true / false여야 해요")

    bus_q = _quat(cal.get("imu_mount_quat"), "imu_mount_quat")
    mounts = cal.get("imu_mounts")
    mounts = mounts if isinstance(mounts, dict) else {}
    if set(mounts) - {"bno08x", "lsm6dsv16x"}:
        raise CalibError(f"imu_mounts에 알 수 없는 소스가 있어요: {sorted(set(mounts) - {'bno08x', 'lsm6dsv16x'})}")
    checked = [("버스 보드", bus_q)]
    for kind in ("bno08x", "lsm6dsv16x"):
        mount = mounts.get(kind)
        if mount is None:
            continue
        if not isinstance(mount, dict):
            raise CalibError(f"imu_mounts.{kind}이(가) 객체가 아니에요")
        if not isinstance(mount.get("verified"), bool):
            raise CalibError(f"imu_mounts.{kind}.verified는 true / false여야 해요")
        checked.append((CHIP_CN[kind], _quat(mount.get("quat"), f"imu_mounts.{kind}.quat")))
    for label, q in checked:
        norm = sum(x * x for x in q)
        if not math.isfinite(norm) or abs(norm - 1.0) > 1e-6:
            raise CalibError(f"{label}의 장착 방향 쿼터니언이 단위 길이가 아니에요 (오차 ≤ 1e-6이어야 함, 지금 {norm - 1.0:+.2e})")

    if cal.get("units_verified") and float(cal["current_ma_per_count"]) <= 0.0:
        raise CalibError("units_verified = true일 때 current_ma_per_count는 양수여야 해요")

    joints = cal.get("joints")
    if not isinstance(joints, list) or len(joints) != 15:
        raise CalibError("관절이 정확히 15개여야 해요 (공식 순서)")
    seen = set()
    for i, name in enumerate(JOINT_ORDER):
        j = joints[i]
        if not isinstance(j, dict):
            raise CalibError(f"{name} ({i + 1}번째)이(가) 객체가 아니에요")
        if j.get("name") != name:
            raise CalibError(f"{i + 1}번째는 {name}이어야 하는데 지금은 {j.get('name')!r}이에요 (15개는 공식 순서대로여야 해요)")
        jid = j.get("id")
        if not _is_int(jid) or jid >= 254 or jid == 200:
            raise CalibError(f"{name}: id는 254보다 작은 정수여야 하고 200(IMU 보드)은 안 돼요. 지금 값: {jid!r}")
        if jid in seen:
            raise CalibError(f"{name}: id {jid}이(가) 앞의 것과 중복돼요")
        seen.add(jid)
        zero = j.get("zero_raw")
        if not _is_int(zero) or not 0 <= zero <= 4095:
            raise CalibError(f"{name}: zero_raw는 0–4095여야 해요. 지금 값: {zero!r}")
        direction = j.get("direction")
        if direction not in (-1, 1):
            raise CalibError(f"{name}: direction은 1 또는 -1만 가능해요. 지금 값: {direction!r}")
        if not isinstance(j.get("calibrated"), bool):
            raise CalibError(f"{name}: calibrated는 true / false여야 해요")
        lo, hi = j.get("min_rad"), j.get("max_rad")
        if lo is None and hi is None:
            if j.get("calibrated"):
                raise CalibError(f"{name}: calibrated로 표시했다면 가동 범위 제한이 있어야 해요")
            continue
        if not (_is_num(lo) and _is_num(hi)):
            raise CalibError(f"{name}: 가동 범위 제한은 두 값이 모두 있어야 하고 둘 다 유한한 숫자여야 해요")
        lo, hi = float(lo), float(hi)
        if not lo < hi:
            raise CalibError(f"{name}: min_rad는 max_rad보다 작아야 해요 ({lo:g} / {hi:g})")
        for edge, value in (("min", lo), ("max", hi)):
            raw = _raw_position(zero, value, direction)
            if not math.isfinite(raw) or not 0.0 <= round(raw) <= 4095.0:
                raise CalibError(f"{name}: {edge}_rad를 환산한 값 {raw:.1f}이(가) 0–4095 범위 밖이에요 (한 바퀴 경계를 넘어가요)")
        home = HOME_RAD[name]
        if not lo <= home <= hi:
            raise CalibError(f"{name}: 가동 범위 {lo:.4f}–{hi:.4f}이(가) 공식 HOME {home:.4f}을(를) 포함하지 않아요")

    if cal.get("motion_enabled"):
        if any(not j.get("calibrated") or j.get("min_rad") is None or j.get("max_rad") is None for j in joints):
            raise CalibError("motion_enabled = true일 때는 15개 모두 calibrated이고 가동 범위 제한이 있어야 해요")
        if source in ("bno08x", "lsm6dsv16x"):
            mount = mounts.get(source) or {}
            verified = bool(mount.get("verified")) if isinstance(mount, dict) else False
            label = CHIP_CN[source]
        elif source == "bus":
            verified, label = bool(cal.get("imu_mount_verified")), CHIP_CN["bus"]
        else:
            verified = bool(cal.get("imu_mount_verified")) or any(
                isinstance(m, dict) and m.get("verified") for m in mounts.values())
            label = "(칩 미상)"
        if not verified:
            raise CalibError(f"motion_enabled = true일 때는 사용 중인 {label} IMU 방향이 verified여야 해요")
    return cal


def render_calibration(cal):
    """自己写 TOML：顶层键 → [imu_mounts.*] → [[joints]]。写完要再用 tomllib 读回来核对。"""
    lines = [
        f"motion_enabled = {_bool_text(cal.get('motion_enabled'))}",
        f"imu_mount_verified = {_bool_text(cal.get('imu_mount_verified'))}",
        "imu_mount_quat = [" + ", ".join(_num_text(x) for x in cal.get("imu_mount_quat") or []) + "]",
        f"current_ma_per_count = {_num_text(cal.get('current_ma_per_count') or 0.0)}",
        f"units_verified = {_bool_text(cal.get('units_verified'))}",
    ]
    if "imu_bus_protocol" in cal:
        if cal["imu_bus_protocol"] not in ("feetech", "dxl2"):
            raise CalibError("imu_bus_protocol은 feetech 또는 dxl2만 가능해요")
        lines.append(f'imu_bus_protocol = "{cal["imu_bus_protocol"]}"')
    mounts = cal.get("imu_mounts") or {}
    for kind in ("bno08x", "lsm6dsv16x"):
        mount = mounts.get(kind)
        if mount is None:
            continue
        lines += ["", f"[imu_mounts.{kind}]",
                  "quat = [" + ", ".join(_num_text(x) for x in mount.get("quat") or []) + "]",
                  f"verified = {_bool_text(mount.get('verified'))}"]
    for j in cal.get("joints") or []:
        lines += ["", "[[joints]]",
                  f'name = "{j.get("name")}"',
                  f'id = {int(j.get("id"))}',
                  f'zero_raw = {int(j.get("zero_raw"))}',
                  f'direction = {int(j.get("direction"))}',
                  f'calibrated = {_bool_text(j.get("calibrated"))}']
        if j.get("min_rad") is not None:
            lines.append(f'min_rad = {_num_text(j.get("min_rad"))}')
        if j.get("max_rad") is not None:
            lines.append(f'max_rad = {_num_text(j.get("max_rad"))}')
    return "\n".join(lines) + "\n"


def normalized_calibration(cal):
    """读回来以后比对用：空的 [imu_mounts] 不写出来，读回来就没有这个键。"""
    out = dict(cal)
    out["imu_mounts"] = dict(cal.get("imu_mounts") or {})
    return out


def same_calibration(a, b):
    """逐项严格比：TOML 用 repr 写浮点，读回来一定一模一样。"""
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(same_calibration(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_calibration(x, y) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, float) or isinstance(b, float):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and float(a) == float(b)
    return a == b


# ---------------- Studio 这边的状态文件 ----------------

def _path(state_dir, name):
    return os.path.join(state_dir or ".", name)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else None
    except (OSError, ValueError):
        return None


def _write_json(path, obj):
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def record_centered(state_dir, ids, by, at=None):
    """中位校准成功一颗记一颗：{id: {"at": 墙钟, "by": 谁}}。"""
    ids = [int(i) for i in ids]
    if not ids:
        return {}
    p = _path(state_dir, SERVO_CENTERED)
    data = _read_json(p) or {}
    now = time.time() if at is None else at
    for jid in ids:
        data[str(jid)] = {"at": now, "by": by or "서보 페이지"}
    _write_json(p, data)
    return data


def load_centered(state_dir):
    data = _read_json(_path(state_dir, SERVO_CENTERED)) or {}
    out = {}
    for key, row in data.items():
        try:
            jid = int(key)
        except (TypeError, ValueError):
            continue
        if isinstance(row, dict) and isinstance(row.get("at"), (int, float)):
            out[jid] = row
    return out


def save_pending(state_dir, source, quat, quality=None, by=None, at=None, *, imu_bus=None):
    """IMU 页站着完整校完、结果 ok 的那一份：Studio 重启也不丢。"""
    if source not in IMU_SOURCES:
        raise Refused(f"알 수 없는 IMU 소스: {source!r}")
    row = {"at": time.time() if at is None else at, "by": by, "source": source,
           "quat": normalize_quat(quat), "quality": quality if isinstance(quality, dict) else {}}
    if source == "bus" and imu_bus is not None:
        row["imu_bus"] = imu_bus
    _write_json(_path(state_dir, IMU_PENDING), row)
    return row


def load_pending(state_dir):
    row = _read_json(_path(state_dir, IMU_PENDING))
    if not isinstance(row, dict) or row.get("source") not in IMU_SOURCES:
        return None
    try:
        q = normalize_quat(row.get("quat"))
    except CalibError:
        return None
    out = dict(row)
    out["quat"] = q
    return out


def clear_pending(state_dir):
    try:
        os.unlink(_path(state_dir, IMU_PENDING))
        return True
    except FileNotFoundError:
        return False


def pending_matches(pending, source, bus):
    """旧站姿结果只兼容 Feetech；新结果要跟采数时的总线板卡完全相同。"""
    from .imu import bus_imu_of
    if not pending or pending.get("source") != source:
        return False
    if source != "bus":
        return True
    actual, saved = bus_imu_of(bus), pending.get("imu_bus")
    if saved is None:
        return actual is None or actual["protocol"] == "feetech"
    return actual == saved


def forget_centered(state_dir, ids):
    """撤销中位校准时，把那几颗从 servo-centered.json 里删掉。回删掉的 id。"""
    p = _path(state_dir, SERVO_CENTERED)
    data = _read_json(p) or {}
    gone = []
    for jid in ids:
        if data.pop(str(int(jid)), None) is not None:
            gone.append(int(jid))
    if gone:
        _write_json(p, data)
    return gone


def _load_directions(state_dir):
    """servo-directions.json 里明确设过的那几颗（只有这些算「Studio 的方向」）；没有就空。"""
    try:
        with open(_path(state_dir, "servo-directions.json"), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if str(k).isdigit() and v in (1, -1) and not isinstance(v, bool):
                out[int(k)] = int(v)
    return out


def _file_directions(cal):
    """主程序文件里 15 颗现有的方向 {id: ±1}；读不到的不放。"""
    out = {}
    for j in (cal or {}).get("joints") or []:
        if isinstance(j, dict) and isinstance(j.get("id"), int) and j.get("direction") in (1, -1):
            out[j["id"]] = j["direction"]
    return out


# ---------------- 准备情况 / 预览 / 写入 ----------------

class CommitService:
    def __init__(self, robotd, log, state_dir, simulate=False):
        self.rd, self.log, self.state_dir = robotd, log, state_dir
        self.simulate = simulate
        self.centered, self.pending, self.directions = {}, None, {}
        self._mt = {}
        self.file_calib = None
        self._file_calib_at = -1e9
        self.cal_from_file = False
        self.job = None
        self.onboard = None                    # 上手清单（app 接上）：第 1 / 2 步用户标了「已完成」「跳过」，准备情况要知道
        self._writing = threading.Lock()
        self._reload_at = -1e9
        self.reload(force=True)
        self.job = self._job_from_last_result()

    # ---- 状态文件：按修改时间缓存（state.summarize 每帧都会调 view，不能每帧读盘） ----

    def _sig(self, path):
        try:
            st = os.stat(path)
            return (st.st_mtime_ns, st.st_size, getattr(st, "st_ino", 0))
        except OSError:
            return None

    def reload(self, force=False):
        now = time.monotonic()
        if not force and now - self._reload_at < 1.0:
            return
        self._reload_at = now
        specs = (
            ("centered", SERVO_CENTERED, lambda: load_centered(self.state_dir)),
            ("pending", IMU_PENDING, lambda: load_pending(self.state_dir)),
            ("directions", "servo-directions.json", lambda: _load_directions(self.state_dir)),
        )
        for key, name, fn in specs:
            path = _path(self.state_dir, name)
            sig = self._sig(path)
            if force or self._mt.get(key) != sig:
                self._mt[key] = sig
                if key == "centered":
                    self.centered = fn()
                elif key == "pending":
                    self.pending = fn()
                else:
                    self.directions = fn()

    def _calibration(self, rd=None):
        """优先用这次 hello 之后的 calibration-status；拿不到时（运动模式卡在 waiting_for_bus）
        调小助手 calib-read 读文件。文件兜底最多 5 秒问一次，页面每帧不跑 sudo。"""
        from .robotd import fresh_calib
        from . import helper
        rd = rd or self.rd
        calib = fresh_calib(rd)
        if isinstance(calib, dict) and isinstance(calib.get("calibration"), dict):
            self.cal_from_file = False
            return calib.get("calibration"), calib
        if isinstance(calib, dict) and isinstance(calib.get("joints"), list):
            self.cal_from_file = False
            return calib, calib
        now = time.monotonic()
        if self.file_calib is None or now - self._file_calib_at >= 5.0:
            self._file_calib_at = now
            self.file_calib = None
            if helper.available():
                ok, _result, detail = helper.calib_read(by="Studio 준비 상태", timeout=10)
                if ok and isinstance(detail, dict) and isinstance(detail.get("calibration"), dict):
                    self.file_calib = {"calibration": detail["calibration"],
                                       "imu_source": detail.get("imu_source"),
                                       "mode": detail.get("mode"), "path": detail.get("path")}
        if self.file_calib is not None:
            self.cal_from_file = True
            return self.file_calib["calibration"], self.file_calib
        self.cal_from_file = False
        return None, (calib if isinstance(calib, dict) else None)

    def _current_bus(self, rd=None):
        rd = rd or self.rd
        return rd.bus.value if isinstance(rd.bus.value, dict) else {}

    def _mtime(self, name):
        try:
            return os.stat(_path(self.state_dir, name)).st_mtime_ns
        except OSError:
            return None

    def _last_commit(self):
        row = _read_json(_path(self.state_dir, COMMIT_LAST))
        return row if isinstance(row, dict) else None

    def _dirty(self, cal):
        why = []
        if self.pending:
            why.append("아직 저장하지 않은 새 IMU 방향 보정이 있어요")
        last = self._last_commit() or {}
        cm = self._mtime(SERVO_CENTERED)
        if cm is not None and cm > int(last.get("centered_mtime_ns") or -1):
            why.append("서보 영점 기록이 마지막 저장 성공 이후에 바뀌었어요")
        # 只比舵机页里明确设过方向的那几颗：没设过的写的时候沿用文件里的，不算改动
        rows = {j.get("id"): j for j in (cal or {}).get("joints") or [] if isinstance(j, dict)}
        if rows and any(jid in rows and rows[jid].get("direction") != d for jid, d in self.directions.items()):
            why.append("서보 페이지에서 설정한 방향이 메인 프로그램 파일과 달라요")
        return why

    def _user_mark(self, step):
        """上手清单第 step 步是不是用户自己标的（done / skip / None）；没接上清单、出错都当没标。"""
        ob = self.onboard
        if ob is None:
            return None
        try:
            return ob.user_mark(step)
        except Exception:  # noqa: BLE001 —— 准备情况每帧都算，清单出错不能把它弄没
            return None

    def _default_imu(self, source, mount, cal, mark=None):
        """第 2 步标了「已完成」/「跳过」、主程序里正在用的那颗 IMU 方向没确认、也没有 imu-pending.json：
        按默认装法写这颗、标成已确认（任务 17）。回 {source, quat, label, how, mark}；不该用默认的回 None。
        有 pending（站着校过）照旧用 pending；方向已确认照旧用主程序的；芯片不知道的不猜。"""
        if self.pending or source not in IMU_SOURCES or (mount or {}).get("verified") is True:
            return None
        mark = self._user_mark("imu") if mark is None else mark
        if mark not in ("done", "skip"):
            return None
        if source == "bus":
            quat = list(DEFAULT_BUS_QUAT)
            raw = (cal or {}).get("imu_mount_quat") if isinstance(cal, dict) else None
            if raw is not None:
                try:
                    quat = normalize_quat(raw)
                except CalibError:
                    pass
        else:
            quat = list(DEFAULT_MOUNTS[source])
        return {"source": source, "quat": quat, "label": CHIP_CN[source], "how": DEFAULT_HOW[source], "mark": mark}

    def readiness(self, rd=None, servo=None):
        from .estop import STARTING_LONG_S, STARTING_PHASES
        from .imu import bus_protocol_mismatch, mount_of
        from .state import JOINT_CN, STILL_STARTING, starting_secs
        self.reload()
        rd = rd or self.rd
        cal, calib = self._calibration(rd)
        cal = cal if isinstance(cal, dict) else {}
        bus = self._current_bus(rd)
        mode = bus.get("mode") if isinstance(bus, dict) else None
        phase = bus.get("phase") if isinstance(bus, dict) else None
        native = bus.get("native") if isinstance(bus.get("native"), dict) else {}
        items = []

        online = rd.present is True and isinstance(bus, dict)
        items.append({"key": "robotd", "label": "메인 프로그램", "ok": online,
                      "text": "메인 프로그램 온라인" if online else "메인 프로그램이 실행 중이 아니에요 (또는 아직 연결 전): 몇 초 기다려 보세요. 계속 안 되면 로그 페이지에서 시작되지 않은 이유를 확인하세요", "action": None})

        sample = bus.get("last_sample") if isinstance(bus.get("last_sample"), dict) else {}
        servos = sample.get("servos") if isinstance(sample.get("servos"), list) else []
        try:
            age = rd.bus.age()
        except Exception:  # noqa: BLE001
            age = None
        fresh = age is not None and age <= 3.0
        starting_s = starting_secs(rd, bus)
        err = bus.get("error") if isinstance(bus, dict) else None
        if not online:
            mode_ok, mode_text = False, "메인 프로그램에 연결돼야 지금 어떤 모드인지 알 수 있어요"
        elif mode == "commissioning" and phase in STARTING_PHASES:
            # 标定模式的启动报告（还没第一次读成功）：不是「last_sample 里只有 0 颗」。旧 fork 永远停在这里（10-20 真机验收）
            mode_ok = False
            if phase == "waiting_for_bus":
                mode_text = "캘리브레이션 모드: 메인 프로그램이 서보 버스를 기다리고 있어요 (대개 서보 전원이 꺼진 경우예요)" + (f": {err}" if err else "")
            elif starting_s is not None and starting_s >= STARTING_LONG_S:
                mode_text = f"캘리브레이션 모드: 메인 프로그램이 계속 ‘시작 중’이라고 보고해요 (phase={phase}, 벌써 {starting_s}초째): {STILL_STARTING}"
            else:
                mode_text = f"캘리브레이션 모드: 메인 프로그램이 아직 시작 중이에요 (phase={phase}). 시작돼야 서보 값이 나오니 몇 초 기다리세요"
        elif mode == "commissioning" and phase == "read_error":
            # 起来了（实时快照），只是这一拍读舵机出错：照原样把主程序的原话带出来
            mode_ok = False
            cycle_err = bus.get("last_cycle_error")
            mode_text = "캘리브레이션 모드: 메인 프로그램은 시작됐지만 서보를 읽다가 오류가 났어요" + (f": {cycle_err}" if cycle_err else "") + ". 먼저 서보 전원과 배선을 확인하세요"
        elif mode == "commissioning":
            mode_ok = len(servos) == 15 and fresh
            mode_text = ("캘리브레이션 모드: 서보 15개 모두 새 값이 있어요" if mode_ok
                         else f"캘리브레이션 모드지만 last_sample에 서보가 {len(servos)}개뿐이에요" +
                              ("" if fresh else ", 값도 오래됐어요") + ": 먼저 서보 전원을 켜고 몇 초 기다리세요")
        elif mode == "motion":
            mode_ok = phase == "control"
            if mode_ok:
                mode_text = "동작 모드: 버스가 열려 있어요"
            else:
                err = bus.get("error") if isinstance(bus, dict) else None
                mode_text = (f"동작 모드지만 메인 프로그램이 아직 제어 단계에 들어가지 않았어요 (phase={phase or '?'})"
                             + (f": {err}" if err else "")
                             + ". 대개 캘리브레이션이 검사를 통과하지 못했거나 서보 버스가 열리지 않은 경우예요: 먼저 서보 전원을 확인하고, 로그 페이지의 안내대로 처리하세요")
        else:
            mode_ok, mode_text = False, f"메인 프로그램: {mode or '?'} 모드, {phase or '?'} 단계"
        items.append({"key": "mode", "label": "메인 프로그램 모드", "ok": mode_ok, "text": mode_text,
                      "action": {"do": "robotd", "label": "로그 페이지 보기"} if online and not mode_ok else None,
                      "mode": mode, "phase": phase})

        safe_ok = True
        safe_text = "덕이 걷거나 서 있어요: 먼저 앉히거나 토크를 해제한 뒤 저장하세요"
        if mode == "motion" and phase == "control":
            if bus.get("policy_enabled") is True or native.get("torque_state_confirmed") is True:
                safe_ok = False
        elif mode == "commissioning" and isinstance(bus.get("hold"), dict):
            # 标定模式「站姿使能」站着：写进主程序会重启主程序，15 颗一下子全卸力，鸭子直接塌
            safe_ok = False
            safe_text = "덕이 캘리브레이션 모드에서 서 있어요 (서기 자세 토크 켜기): 먼저 IMU 페이지에서 ‘토크 끄기’나 맨 위의 ‘토크 해제’를 누르고, 잘 붙잡은 뒤 저장하세요"
        items.append({"key": "safety", "label": "덕 자세", "ok": safe_ok,
                      "text": "걷거나 서 있지 않아서 저장할 수 있어요" if safe_ok else safe_text,
                      "action": None})

        missing = [name for name in JOINT_ORDER if JOINT_ID[name] not in self.centered]
        servo_mark = self._user_mark("servo")
        servo_ok = not missing or servo_mark in ("done", "skip")
        if not missing:
            servo_text = "서보 15개의 영점이 모두 servo-centered.json에 기록돼 있어요"
        elif servo_mark:
            # 用户说第 1 步以前做过 / 先不做（用户 10-20：二号鸭零位早校过，以前被逼着重校）：写的时候 15 颗照样按 2048 写
            servo_text = (("1단계를 ‘완료함’으로 표시했어요" if servo_mark == "done" else "1단계를 건너뛰었어요")
                          + ": 서보 15개의 영점을 2048로 저장해요 (Studio 서보 페이지에서 보정한 영점이어야 맞아요)")
        else:
            names = ", ".join(JOINT_CN.get(n, n) for n in missing[:6]) + ("…" if len(missing) > 6 else "")
            servo_text = f"아직 원클릭 중앙 보정을 하지 않은 서보가 {len(missing)}개 있어요: {names}"
        items.append({"key": "servo", "label": "서보 영점", "ok": servo_ok, "text": servo_text,
                      "action": {"do": "servos", "label": "서보 페이지로"} if not servo_ok else None,
                      "missing": missing, "done": 15 - len(missing), "by_mark": servo_mark if missing else None})

        # 写的方向：舵机页明确设过的用舵机页的，其余沿用主程序文件里现有的（不拿默认 −1 去盖）
        file_dirs = _file_directions(cal)
        final = {jid: self.directions.get(jid, file_dirs.get(jid, -1)) for jid in JOINT_ID.values()}
        changed = [{"id": jid, "name": name, "cn": JOINT_CN.get(name, name), "direction": final[jid]}
                   for name, jid in JOINT_ID.items() if final[jid] != -1]
        changed.sort(key=lambda r: JOINT_ORDER.index(r["name"]))
        dir_text = ("+1로 저장할 관절: " + ", ".join(f"{r['cn']}" for r in changed) + ". 방향이 맞는지 확인하세요"
                    if changed else "15개 모두 −1")
        if self.directions:
            dir_text += " (서보 페이지에서 설정한 것은 그 값을, 나머지는 메인 프로그램 파일의 값을 그대로 써요)"
        else:
            dir_text += " (서보 페이지에서 방향을 바꾸지 않아서 메인 프로그램 파일의 값을 그대로 써요)"
        items.append({"key": "directions", "label": "방향", "ok": True, "text": dir_text,
                      "action": {"do": "servos", "label": "방향 확인하러 가기"} if changed else None, "changed": changed})

        source, mount = mount_of(bus, calib if isinstance(calib, dict) else {})
        mount = mount if isinstance(mount, dict) else {}
        verified = mount.get("verified") is True
        protocol_changed = bus_protocol_mismatch(bus, calib, source)
        if not source:
            imu_ok, imu_text = False, "메인 프로그램이 어떤 IMU를 쓰는지 아직 보고하지 않았어요"
        elif protocol_changed:
            imu_ok, imu_text = False, "버스 IMU 프로토콜이 장착 방향 캘리브레이션과 맞지 않아요: IMU 페이지에서 다시 보정하고 메인 프로그램에 검증을 맡기세요"
        elif self.pending and self.pending.get("source") != source:
            imu_ok = False
            imu_text = (f"IMU 칩이 바뀌었어요 (지금은 {CHIP_CN.get(source, source)}, "
                        f"기록된 것은 {self.pending.get('source')}): 다시 보정하세요")
        elif self.pending and not pending_matches(self.pending, source, bus):
            imu_ok, imu_text = False, "IMU 버스 보드가 바뀌었어요: IMU 페이지에서 다시 보정하세요"
        elif self.pending:
            imu_ok = True
            imu_text = f"IMU 페이지에서 보정했어요 ({CHIP_CN.get(source, source)}). 저장할 때 이 새 방향을 써요"
        elif verified:
            imu_ok, imu_text = True, f"메인 프로그램의 IMU 방향이 이미 확인됐어요 ({CHIP_CN.get(source, source)})"
        elif mode == "commissioning":
            imu_ok, imu_text = False, "캘리브레이션 모드: 먼저 IMU 페이지에서 대략 보정을 한 번 하고 메인 프로그램에 검증을 맡기세요"
        else:
            imu_ok, imu_text = False, "아직 IMU 페이지에서 장착 방향을 보정하지 않았어요"
        imu_mark = self._user_mark("imu")
        imu_default = None
        if not imu_ok and imu_mark and not protocol_changed:
            said = "2단계를 ‘완료함’으로 표시했어요" if imu_mark == "done" else "2단계를 건너뛰었어요"
            imu_default = self._default_imu(source, mount, cal, imu_mark)
            if imu_default:
                # 用户 10-21：「我一直跳过跳过，最后还是不进运动模式」「我以前 IMU 已经校准过」：按默认装法写、标成已确认
                imu_ok = True
                imu_text = (f"{said}: IMU를 기본 장착 방식으로 저장해요 ({imu_default['label']}: {imu_default['how']}). "
                            "실제 장착이 다르면 일어설 때 한쪽으로 넘어져요. 저장한 뒤 IMU 페이지에서 서서 한 번 보정하고, 메인 프로그램에 다시 저장하세요")
            else:
                # 芯片不知道、或者 IMU 页记下的是另一颗芯片的：没法按默认装法写
                imu_text = f"{said}. 하지만 기본 장착 방식으로 저장할 수 없어요: {imu_text}"
        items.append({"key": "imu", "label": "IMU 방향", "ok": imu_ok, "text": imu_text,
                      "action": {"do": "imu", "label": "IMU 페이지로"} if not imu_ok else None, "source": source,
                      "default": bool(imu_default)})

        servo_open = servo is not None and getattr(servo, "state", None) in ("open", "opening")
        items.append({"key": "bus", "label": "서보 버스", "ok": not servo_open,
                      "text": "서보 페이지가 버스를 열어 두고 있어요: 먼저 서보 페이지에서 ‘제어 돌려주기’를 누르세요" if servo_open else "서보 페이지가 버스를 열어 두지 않았어요",
                      "action": {"do": "servos", "label": "서보 페이지로"} if servo_open else None})

        why = self._dirty(cal)
        note = ("메인 프로그램이 지금 이 캘리브레이션을 쓰고 있지 않아요. 아래는 파일 내용이에요" if self.cal_from_file else None)
        return {"ready": all(i["ok"] for i in items), "items": items, "source": source,
                "imu_default": ({k: imu_default[k] for k in ("source", "label", "how", "quat")} if imu_default else None),
                "pending": bool(self.pending), "centered": len(self.centered),
                "preview_ok": bool(cal.get("joints")), "mode": mode, "phase": phase,
                "from_file": bool(self.cal_from_file), "note": note,
                "dirty": bool(why), "dirty_why": why}

    def view(self, rd=None, servo=None):
        out = self.readiness(rd, servo)
        job = dict(self.job) if isinstance(self.job, dict) else None
        # 写成功 2 分钟后收起进度（页面不再把第 3 步那张卡撑开）；失败的一直留着，等人看原因
        if job and job.get("ok") and job.get("phase") == "done":
            finished = job.get("finished")
            if isinstance(finished, (int, float)) and time.time() - finished > 120:
                job = None
                self.job = None
        out["job"] = job
        out["simulate"] = self.simulate
        return out

    def hold_directions(self, rd=None):
        """标定模式「站姿使能」（fork hold-home）用的 15 颗方向，按 JOINT_ORDER：跟 _payload 写进主程序的同一套
        （舵机页设过的用舵机页的，其余沿用主程序文件里的）。站起来的样子就是写进去以后运动模式的 HOME。"""
        self.reload()
        cal, _calib = self._calibration(rd or self.rd)
        if not isinstance(cal, dict) or not isinstance(cal.get("joints"), list) or len(cal["joints"]) != 15:
            raise Refused("메인 프로그램의 서보 15개 캘리브레이션을 아직 읽지 못했어요: 몇 초 뒤 다시 시도하세요")
        by_name = {j.get("name"): j for j in cal["joints"] if isinstance(j, dict)}
        out = []
        for name in JOINT_ORDER:
            row = by_name.get(name)
            if not isinstance(row, dict) or not _is_int(row.get("id")):
                raise Refused(f"메인 프로그램 캘리브레이션 파일의 {name} 항목이 잘못됐어요: id를 읽을 수 없어요")
            file_dir = row.get("direction") if row.get("direction") in (1, -1) else -1
            out.append(self.directions.get(row["id"], file_dir))
        return out

    def _payload(self, rd=None):
        from .imu import bus_protocol_mismatch, mount_of
        rd = rd or self.rd
        cal, calib = self._calibration(rd)
        if not isinstance(cal, dict) or not isinstance(cal.get("joints"), list) or len(cal["joints"]) != 15:
            raise Refused("메인 프로그램의 서보 15개 캘리브레이션을 아직 읽지 못했어요: 몇 초 뒤 다시 시도하세요")
        by_name = {j.get("name"): j for j in cal["joints"] if isinstance(j, dict)}
        joints = []
        for name in JOINT_ORDER:
            row = by_name.get(name)
            if not isinstance(row, dict) or not _is_int(row.get("id")):
                raise Refused(f"메인 프로그램 캘리브레이션 파일의 {name} 항목이 잘못됐어요: id를 읽을 수 없어요")
            file_dir = row.get("direction") if row.get("direction") in (1, -1) else -1
            joints.append({"id": row["id"], "direction": self.directions.get(row["id"], file_dir)})
        bus = self._current_bus(rd)
        source, mount = mount_of(bus, calib if isinstance(calib, dict) else {})
        if bus_protocol_mismatch(bus, calib, source):
            raise Refused("버스 IMU 프로토콜이 장착 방향 캘리브레이션과 맞지 않아요: 먼저 IMU 페이지에서 다시 보정하고 검증하세요")
        mount = mount if isinstance(mount, dict) else {}
        if source not in IMU_SOURCES:
            if self.pending and self.pending.get("source") in IMU_SOURCES:
                source = self.pending["source"]
            else:
                raise Refused("메인 프로그램이 어떤 IMU를 쓰는지 아직 보고하지 않았어요: 몇 초 뒤 다시 시도하세요")
        # 用哪份 IMU 方向：IMU 页站着校过的（pending）> 主程序里已确认的 > 第 2 步标了时的默认装法（任务 17）> 主程序里没确认的
        # （最后这种只有「先看看要写什么」走得到：准备情况不满足时写不了）
        dflt = None
        if self.pending:
            if self.pending.get("source") != source:
                raise Refused("IMU 칩이 바뀌었어요. 다시 보정하세요")
            if not pending_matches(self.pending, source, bus):
                raise Refused("IMU 버스 보드가 바뀌었어요. 다시 보정하세요")
            quat = self.pending["quat"]
        elif mount.get("verified") is True and mount.get("quat"):
            quat = mount["quat"]
        elif (dflt := self._default_imu(source, mount, cal)) is not None:
            quat = dflt["quat"]
        elif mount.get("quat"):
            quat = mount["quat"]
        else:
            raise Refused("IMU 방향을 아직 읽지 못했어요: 메인 프로그램이 보고할 때까지 기다리거나, IMU 페이지에서 한 번 보정하세요")
        out = {"joints": joints, "imu": {"source": source, "quat": list(quat)}}
        if dflt:
            out["imu_default"] = dflt["how"]          # 只给预览 / 日志看；交给小助手的 imu 照旧只有 {source, quat}
        return out

    def _summary(self, payload, toml, used_helper):
        from .imu_calib import describe_mount
        from .state import JOINT_CN
        q = payload["imu"]["quat"]
        desc = describe_mount(q)
        rows = []
        for name in JOINT_ORDER:
            jid = JOINT_ID[name]
            row = next((j for j in payload["joints"] if j["id"] == jid), None)
            if row is None:
                continue
            lo, hi = LIMITS_DEG[name]
            rows.append({"name": name, "cn": JOINT_CN.get(name, name), "id": jid, "direction": row["direction"],
                         "min_deg": lo, "max_deg": hi})
        return {"imu": {"source": payload["imu"]["source"], "label": CHIP_CN.get(payload["imu"]["source"]),
                        "text": desc["text"], "off_deg": desc["off_deg"], "quat": list(q),
                        "default": payload.get("imu_default")},
                "joints": rows, "toml": toml, "helper": used_helper,
                "from_file": bool(self.cal_from_file), "note": "메인 프로그램이 지금 이 캘리브레이션을 쓰고 있지 않아요. 아래는 파일 내용이에요" if self.cal_from_file else None}

    def preview(self, by=None, rd=None):
        from . import helper
        self.reload(force=True)
        payload = self._payload(rd)
        cal, _ = self._calibration(rd)
        if helper.available():
            ok, result, detail = helper.calib_commit(by or "Studio", payload["joints"], payload["imu"],
                                                     dry_run=True, timeout=90)
            if not ok:
                raise Refused(helper.friendly(result, detail, "calib-commit"))
            toml = (detail or {}).get("toml")
            if not isinstance(toml, str) or not toml.strip():
                raise Refused("도우미가 저장할 내용을 돌려주지 않았어요")
            return self._summary(payload, toml, True)
        built = build_calibration(cal, payload["joints"], payload["imu"])
        validate_calibration(built, payload["imu"]["source"])
        return self._summary(payload, render_calibration(built), False)

    def _record_success(self, payload):
        row = {"at": time.time(), "directions": {str(j["id"]): j["direction"] for j in payload["joints"]},
               "centered_mtime_ns": self._mtime(SERVO_CENTERED), "imu_source": payload["imu"]["source"],
               "imu_quat": list(payload["imu"]["quat"])}
        try:
            _write_json(_path(self.state_dir, COMMIT_LAST), row)
            self._mt["commit-last"] = self._sig(_path(self.state_dir, COMMIT_LAST))
        except OSError as e:
            self.log.warn("저장 성공 기록을 남기지 못했어요 (메인 프로그램의 캘리브레이션에는 영향 없음)", cat="校准", raw=f"{type(e).__name__}: {e}")

    @staticmethod
    def _job_from_result(row):
        if not isinstance(row, dict) or row.get("verb") != "calib-commit":
            return None
        detail = row.get("detail") if isinstance(row.get("detail"), dict) else {}
        ok = row.get("exit") == 0
        return {"phase": "done" if ok else "failed", "ok": ok, "reason": row.get("reason") or detail.get("msg"),
                "started": row.get("wall"), "finished": row.get("wall"), "detail": detail,
                "from_last_result": True, "msg": "지난번 저장 결과" if ok else "지난번 저장 실패"}

    def _job_from_last_result(self):
        from . import helper
        return self._job_from_result(helper.last_result())

    def commit(self, by=None, progress=None, rd=None):
        from . import helper
        if not self._writing.acquire(blocking=False):
            return {"ok": False, "reason": "이미 저장 중이에요. 끝날 때까지 기다리세요", "busy": True}
        started_wall = time.time()
        try:
            by = by or "Studio"
            self.reload(force=True)
            payload = self._payload(rd)
            self.job = {"phase": "running", "msg": "저장 준비 중", "started": started_wall, "steps": []}

            def say(msg, detail=None):
                self.job["msg"] = msg
                self.job["steps"] = (self.job.get("steps") or [])[-30:] + [{"msg": msg, "at": time.time()}]
                if progress is not None:
                    try:
                        progress(msg, detail)
                    except Exception:  # noqa: BLE001
                        pass

            say("저장 준비 중")
            if payload.get("imu_default"):
                src = payload["imu"]["source"]
                self.log.info(f"IMU를 기본 장착 방식으로 저장 ({CHIP_CN.get(src, src)}: {payload['imu_default']}): 2단계를 완료함 / 건너뛰기로 표시했고, "
                              "메인 프로그램의 방향이 확인되지 않았고 IMU 페이지에서도 보정하지 않았어요", cat="校准", raw=json.dumps(payload["imu"]),
                              hint="실제 장착이 다르면 일어설 때 한쪽으로 넘어져요: 저장한 뒤 IMU 페이지에서 서서 한 번 보정하고, 메인 프로그램에 다시 저장하세요")
            if self.simulate:
                cal, _ = self._calibration(rd)
                built = build_calibration(cal, payload["joints"], payload["imu"])
                validate_calibration(built, payload["imu"]["source"])
                toml = render_calibration(built)
                say("PC 데모: 메인 프로그램에 실제로 저장하지 않았어요")
                clear_pending(self.state_dir)
                self._record_success(payload)
                self.reload(force=True)
                done = time.time()
                self.job.update({"phase": "done", "ok": True, "reason": "PC 데모: 저장 완료 (실제 파일은 바꾸지 않았어요)",
                                 "toml": toml, "finished": done})
                self.log.info("메인 프로그램에 저장 (PC 데모, 실제로 저장하지 않음)", cat="校准", raw=toml[:2000])
                return {"ok": True, "reason": self.job["reason"], "detail": {"simulate": True}}
            if not helper.available():
                reason = "PC에서는 메인 프로그램에 저장할 수 없어요"
                self.job.update({"phase": "failed", "ok": False, "reason": reason, "finished": time.time()})
                self.log.warn(reason, cat="校准", hint="메인 프로그램에 저장은 덕에서 해야 해요 (deploy의 도우미를 설치하세요)")
                return {"ok": False, "reason": reason, "detail": {"rolled_back": False}}

            def on_line(obj):
                step, msg = obj.get("step"), obj.get("msg")
                if step in ("mode", "gate", "backup", "write", "check", "restart", "wait", "rollback", "done") and isinstance(msg, str):
                    if step == "done":
                        return
                    say(msg, {"step": step, "level": obj.get("level")})

            say("파일 저장, 모드 전환, 메인 프로그램 재시작 중 (최대 180초)")
            ok, result, detail = helper.calib_commit(by, payload["joints"], payload["imu"], dry_run=False,
                                                     timeout=COMMIT_WAIT_S, on_line=on_line)
            from_last = False
            if result == "TimeoutExpired":
                last = helper.last_result()
                if isinstance(last, dict) and last.get("verb") == "calib-commit" and (last.get("wall") or 0) >= started_wall - 2.0:
                    d = dict(last.get("detail") or {})
                    d["msg"] = last.get("reason") or d.get("msg")
                    ok, result, detail, from_last = last.get("exit") == 0, last.get("result"), d, True
                else:
                    reason = "180초를 기다렸지만 도우미가 최종 결과를 보내지 않았어요. 별도 유닛에서 아직 실행 중일 수 있어요. 잠시 뒤 로그 페이지를 보거나 Studio를 다시 여세요"
                    self.job.update({"phase": "failed", "ok": False, "reason": reason, "finished": time.time()})
                    self.log.warn(reason, cat="校准", hint="도우미의 결과는 /run/microduck-helper/last-result.json에 기록돼요")
                    return {"ok": False, "reason": reason, "detail": {"rolled_back": False}}
            if ok:
                clear_pending(self.state_dir)
                self._record_success(payload)
                self.reload(force=True)
                reason = "메인 프로그램에 저장했고, 메인 프로그램이 동작 모드로 들어갔어요"
                self.job.update({"phase": "done", "ok": True, "reason": reason, "finished": time.time(),
                                 "from_last_result": from_last, "detail": detail or {}})
                self.log.info(reason, cat="校准", raw=json.dumps(detail or {}, ensure_ascii=False)[:2000])
                return {"ok": True, "reason": reason, "detail": detail or {}}
            reason = helper.friendly(result, detail, "calib-commit")
            rolled = bool((detail or {}).get("rolled_back"))
            self.job.update({"phase": "failed", "ok": False, "reason": reason, "rolled_back": rolled,
                             "finished": time.time(), "from_last_result": from_last, "detail": detail or {}})
            self.log.error(f"메인 프로그램에 저장 실패: {reason}", cat="校准", raw=json.dumps(detail or {}, ensure_ascii=False)[:4000],
                           hint="로그에서 도우미가 첨부한 메인 프로그램의 마지막 몇 줄을 확인하세요. 원래 파일로 되돌렸어요" if rolled else "로그에서 도우미 메시지를 확인하세요")
            return {"ok": False, "reason": reason, "detail": detail or {}}
        except (Refused, CalibError) as e:
            reason = str(e)
            self.job = {"phase": "failed", "msg": reason, "ok": False, "reason": reason,
                        "started": started_wall, "finished": time.time()}
            self.log.warn(f"메인 프로그램에 저장을 시작하지 못했어요: {reason}", cat="校准")
            return {"ok": False, "reason": reason, "detail": {"rolled_back": False}}
        except Exception as e:  # noqa: BLE001
            reason = f"Studio 오류: {type(e).__name__}: {e}"
            self.job = {"phase": "failed", "msg": reason, "ok": False, "reason": reason,
                        "started": started_wall, "finished": time.time()}
            self.log.error("메인 프로그램에 저장하는 중 Studio 오류", cat="校准", raw=reason, exc=True,
                           hint="원래 파일은 그대로예요. 진단 패키지를 내보내서 보내 주세요")
            return {"ok": False, "reason": reason, "detail": {"rolled_back": False}}
        finally:
            self._writing.release()
