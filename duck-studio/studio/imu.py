"""IMU 页的后端：给页面推 IMU 的状态，接页面的指令（照 servo_ops 的 handle 写法）。

方案：scratchpad console/imu-page-plan.md（子代理 10-18 写的，带出处）。这一步只接「现在就能做」的：
- view()：芯片、读数状态、安装方向（每种芯片各存一份）、最近一次站着校准的时间；
- solve：页面采到的读数交给 imu_calib.solve 算安装方向（纯计算）。

完整站着校完、结果 ok 的那一份记进 state 目录的 imu-pending.json（Studio 重启也不丢），最后由上手清单
的「写进主程序」一次写进 robotd。出厂镜像跑标定模式：粗校从 busStatus.last_sample.imu 采静止和前倾，
算完直接交给主程序的 verify-imu（摆正 ≤5°，20 秒内往前低头 15–30°），主程序自己写标定文件。
总线板卡由主程序启动时自动识别；I²C 芯片检测仍用 microduck-firstboot。
"""
import asyncio
import json
import math
import os
import time

from . import helper, imu_calib
from .robotd import fresh_calib
from .rpc import RpcError, Timeout, Unreachable, call_once

MAX_SAMPLES = 6000          # 一次 solve 最多收这么多读数（5 步 × 每步 ≤ 600 还有富余），防页面发个巨包
ON_DUCK = ("버스 ID 200의 IMU는 메인 프로그램이 시작할 때 자동으로 인식해요. I²C IMU는 처음 켜기 전에 연결해야 해요. 나중에 연결했다면 SSH로 다음을 실행하세요: "
           "sudo microduck-firstboot --detect-imu-only --force")
# 「核对过」的门槛（总览重排审查 O4）：站着完整校一次，算出来的跟主程序现在用的方向差 < 2°、站姿倾斜 ≤ 5°
# （5° 是 imu_calib RULES 的 stand_confirm_deg：robotd 自己验方向时直立只放 5°）
CHECK_MAX_DIFF_DEG = 2.0


class Refused(Exception):
    """这个操作现在不能做，原因直接给页面看。"""


def bus_imu_of(bus):
    """实际探测到的总线协议和板卡；运动模式在 native，标定模式在顶层。"""
    bus = bus if isinstance(bus, dict) else {}
    native = bus.get("native") if isinstance(bus.get("native"), dict) else {}
    info = native.get("imu_bus") or bus.get("imu_bus")
    if not isinstance(info, dict) or info.get("protocol") not in ("feetech", "dxl2"):
        return None
    return {"protocol": info["protocol"], "board": info.get("board"),
            "identity": list(info["identity"]) if isinstance(info.get("identity"), list) else None}


def bus_protocol_mismatch(bus, calib, source="bus"):
    info = bus_imu_of(bus) if source == "bus" else None
    calib = calib if isinstance(calib, dict) else {}
    cal = calib.get("calibration") if isinstance(calib.get("calibration"), dict) else calib
    return bool(info and info["protocol"] != cal.get("imu_bus_protocol", "feetech"))


def calibration_context(bus, source, redo):
    info = bus_imu_of(bus) if source == "bus" else None
    transport = (info["protocol"], info["board"], tuple(info["identity"] or [])) if info else None
    return source, transport, bus.get("mode"), redo.get("session_id"), bool(redo.get("active"))


def mount_of(bus, calib):
    """(用的哪颗芯片, {"quat", "verified"} 或 None)。IMU 页和总览上手清单共用这一个挑法（审查 C3）：
    先看 calibration-status 顶上 robotd 挑好的 imu_mount，再看 imu_mounts[芯片]，最后才是总线小板那一份。
    别拿 calibration.imu_mount_verified 判模块 IMU（那是总线小板的）。"""
    bus = bus if isinstance(bus, dict) else {}
    native = bus.get("native") if isinstance(bus.get("native"), dict) else {}
    calib = calib if isinstance(calib, dict) else {}
    cal = calib.get("calibration") if isinstance(calib.get("calibration"), dict) else calib
    # 用的哪颗芯片：busStatus 的 native.imu_source；robotd 卡在等总线时 busStatus 里没有它，
    # 退到 calibration-status 顶上的 imu_source（模块芯片别被当成总线小板，IMU 子代理复核 #4）；
    # 两边都没有、但 busStatus 有 native → 总线小板（方案 6.5）
    last_sample = bus.get("last_sample") if isinstance(bus.get("last_sample"), dict) else {}
    sample = last_sample.get("imu") if isinstance(last_sample.get("imu"), dict) else {}
    source = (native.get("imu_source") or sample.get("source") or calib.get("imu_source")
              or ("bus" if native or bus_imu_of(bus) else None))
    top = calib.get("imu_mount") if isinstance(calib.get("imu_mount"), dict) else None
    mounts = cal.get("imu_mounts") if isinstance(cal.get("imu_mounts"), dict) else {}
    if top and top.get("quat") and calib.get("imu_source") in (None, source):
        mount = {"quat": top.get("quat"), "verified": top.get("verified")}     # robotd 自己挑好的那份
    elif source in mounts and isinstance(mounts[source], dict):
        mount = {"quat": mounts[source].get("quat"), "verified": mounts[source].get("verified")}
    elif cal.get("imu_mount_quat"):
        mount = {"quat": cal.get("imu_mount_quat"), "verified": cal.get("imu_mount_verified")}
    else:
        mount = None
    if mount and bus_protocol_mismatch(bus, calib, source):
        mount["verified"] = False
    return source, mount


class ImuBackend:
    def __init__(self, robotd, log, state_dir=".", root="/"):
        self.rd, self.log, self.state_dir = robotd, log, state_dir
        self.root = root
        self._seen_context = None
        self._redo_busy = False
        self.job = None              # 粗校采数 / 交给主程序验证的进度
        self.detected = None         # 最近一次识别芯片的结果（这一步还没有）
        self.last_result = None      # 最近一次 solve 的结果：写入只认这一份
        # 总览上手清单的「IMU 核对过」记录（审查 O4）：app 接上 Onboarding.note_imu_check。不是写入鸭子：写入照旧要上鸭子再接
        self.on_check = None
        self.commit = None           # 写进主程序的后端（app 接上）：标定模式「站姿使能」要跟它同一套方向

    # ---- 推给页面 ----

    def view(self):
        bus = self.rd.bus.value if isinstance(self.rd.bus.value, dict) else {}
        native = bus.get("native") if isinstance(bus.get("native"), dict) else {}
        # 标定状态只认这次 hello 之后读到的（总览重排审查 O5：robotd 重启后旧的「已确认」不能当真）
        calib = fresh_calib(self.rd)
        source, mount = mount_of(bus, calib)
        redo = self._redo_view(bus, source)
        context = calibration_context(bus, source, redo)
        if self._seen_context is not None and context != self._seen_context:
            self.last_result = None
            if context[1] != self._seen_context[1] and self.job and (self.job.get("done") or self.job.get("failed")):
                self.job = None
        self._seen_context = context
        ls = bus.get("last_sample") if isinstance(bus.get("last_sample"), dict) else {}
        s_imu = ls.get("imu") if isinstance(ls.get("imu"), dict) else {}
        reader = native.get("imu_reader")
        if reader is None and bus.get("mode") == "commissioning":
            reader = {"state": ("streaming" if s_imu.get("ready") else "missing"), "errors": 0}
        return {
            "t": "imu", "mode": bus.get("mode"), "source": source, "chip_setting": None, "mount": mount,
            "imu_bus": bus_imu_of(bus) if source == "bus" else None,
            "mount_protocol_mismatch": bus_protocol_mismatch(bus, calib, source),
            "reader": reader, "age_ms": native.get("imu_age_ms", s_imu.get("age_ms")),
            "ready": native.get("imu_ready", s_imu.get("ready")),
            "valid": s_imu.get("valid"), "gravity": s_imu.get("gravity"),
            "hold": bus.get("hold") if isinstance(bus.get("hold"), dict) else None,
            "detected": self.detected, "stand_calib_at": self._stand_calib_at(), "job": self.job,
            "redo": redo,
        }

    def _redo_view(self, bus, source):
        redo = helper.imu_redo_state(root=self.root)
        native = bus.get("native") if isinstance(bus.get("native"), dict) else {}
        hd = native.get("hd1910") if isinstance(native.get("hd1910"), dict) else {}
        reason = redo.get("reason")
        if redo.get("active"):
            reason = reason or "초기 IMU 보정 세션이 열려 있어요: 계속하거나 취소하세요"
        elif self._redo_busy:
            reason = "초기 IMU 보정 모드로 전환하는 중이에요"
        elif bus.get("mode") != "motion" or bus.get("phase") != "control":
            reason = "메인 프로그램이 동작 모드의 제어 단계일 때 다시 해야 해요. 출고 상태의 캘리브레이션 모드에서는 바로 대략 보정을 하세요"
        elif (bus.get("policy_enabled") is not False or bus.get("home_recovery")
              or native.get("torque_state_confirmed") is not False or bus.get("torque_off_pending") is True
              or hd.get("restore_pending") is not False or hd.get("temporary_gains_applied") is not False):
            reason = "먼저 덕을 잘 붙잡고 토크를 해제한 뒤, 메인 프로그램이 전체 토크 꺼짐과 임시 게인 복구를 확인할 때까지 기다리세요"
        elif source not in ("bus", "bno08x", "lsm6dsv16x"):
            reason = "현재 IMU 소스를 아직 읽어 오지 못했어요"
        elif helper.flag_present():
            reason = "서보 페이지가 버스를 쓰고 있어요: 먼저 메인 프로그램에 제어를 돌려주세요"
        return {**redo, "can_start": reason is None, "reason": reason}

    def _coarse_guard(self, bus):
        redo = helper.imu_redo_state(root=self.root)
        native = bus.get("native") if isinstance(bus.get("native"), dict) else {}
        hold = bus.get("hold") if isinstance(bus.get("hold"), dict) else {}
        transitioning = (bus.get("torque_off_pending") not in (None, False)
                         or bus.get("power_pending") or bus.get("motion") or bus.get("home_recovery")
                         or bus.get("policy_enabled") is True or bus.get("policy_motion_enabled") is True)
        error = hold.get("max_error_deg")
        settled_hold = (not redo.get("active") and bus.get("mode") == "commissioning"
                        and bus.get("phase") == "holding" and bus.get("torque_state") == "all_enabled"
                        and hold.get("stage") == "holding" and native.get("torque_state_confirmed") is not False
                        and isinstance(error, (int, float)) and not isinstance(error, bool)
                        and math.isfinite(error) and 0 <= error <= 5)
        relaxed = (bus.get("torque_state") == "off" and native.get("torque_state_confirmed") is not True
                   and not hold)
        if transitioning or not (relaxed or settled_hold):
            raise Refused("초기 IMU 대략 보정은 토크가 해제됐거나, 캘리브레이션 모드의 서기 자세 토크 켜기로 안정적으로 서 있어야 해요 (HOME 오차 ≤5°). "
                          "일어서는 중이거나 움직이는 중, 또는 토크 해제가 확인되지 않았을 때는 측정할 수 없어요. 두 손으로 덕을 잘 붙잡아 주세요")
        if redo.get("active"):
            if redo.get("phase") not in ("commissioning", "finish_failed"):
                raise Refused(redo.get("reason") or "초기 IMU 보정 다시 하기의 모드 전환이 끝나지 않았어요: 먼저 세션을 취소하거나 복구하세요")
            source, _ = mount_of(bus, fresh_calib(self.rd))
            if source != redo.get("source"):
                self.last_result = None
                raise Refused("다시 하기 세션의 IMU 소스가 바뀌었어요: 취소하고 처음부터 다시 시작하세요")
        return redo

    async def _redo_op(self, args, by=None):
        if args.get("confirmed") is not True:
            raise Refused("덕을 잘 붙잡았고 토크가 해제됐는지 먼저 확인한 뒤, 초기 IMU 보정을 다시 하거나 취소하세요")
        if self._redo_busy:
            raise Refused("초기 IMU 보정 전환 중이에요: 이 단계가 끝날 때까지 기다리세요")
        action = "enter" if args["op"] == "redo-start" else "cancel"
        redo = helper.imu_redo_state(root=self.root)
        if action == "enter":
            bus = await self._bus_once()
            if bus.get("mode") != "motion":
                raise Refused("출고 상태의 캘리브레이션 모드에서는 바로 대략 보정을 하세요. 다시 하기 세션은 동작 모드에서만 필요해요")
            if redo.get("active"):
                raise Refused("초기 IMU 보정 다시 하기 세션이 이미 열려 있어요: 계속하거나 취소하세요")
            if not helper.available():
                raise Refused("초기 IMU 보정을 다시 하려면 새 버전의 root 도우미와 sudoers를 설치해야 해요 (deploy/install.sh)")
        elif not redo.get("active") or not redo.get("session_id"):
            raise Refused("취소할 초기 IMU 보정 다시 하기 세션이 없어요")
        self._redo_busy = True
        self.last_result = None
        self.job = {"kind": "coarse", "title": "초기 IMU 보정 전환", "msg": "계속 붙잡고 토크를 끈 상태로 메인 프로그램이 전환할 때까지 기다리세요"}
        try:
            kw = {"confirmed": True}
            if action == "cancel":
                kw["session_id"] = redo["session_id"]
            ok, result, detail = await asyncio.to_thread(helper.imu_recalibrate, by or "Studio", action, **kw)
            if not ok:
                raise Refused(helper.friendly(result, detail, "imu-recalibrate"))
            self.job = None
            self.view()
            return {"ok": True, "result": result, "redo": detail}
        except Refused as err:
            self.job = {"kind": "coarse", "title": "초기 IMU 보정 전환을 끝내지 못했어요", "failed": True, "msg": str(err)}
            raise
        finally:
            self._redo_busy = False

    def _stand_calib_at(self):
        try:
            with open(os.path.join(self.state_dir, "imu-stand-calib.json"), encoding="utf-8") as f:
                return json.load(f).get("at")
        except (OSError, ValueError):
            return None

    # ---- 页面的指令 ----

    async def _bus_once(self):
        """标定模式采数走新连接直接读 busStatus；测试 / 台架没有地址时退到已缓存的那份。"""
        addr = getattr(self.rd, "addr", None)
        if addr and addr != "none":
            r = await call_once(addr, "robot.busStatus", {}, timeout=1.5, name="대략 보정 읽기값")
            return r if isinstance(r, dict) else {}
        v = getattr(getattr(self.rd, "bus", None), "value", None)
        return v if isinstance(v, dict) else {}

    async def _rpc_once(self, method, params, timeout, name):
        """新开一条连接问一次。台架 / 测试里的假 rd 没有地址时，退到它的 cmd 连接。"""
        addr = getattr(self.rd, "addr", None)
        if addr and addr != "none":
            return await call_once(addr, method, params, timeout=timeout, name=name)
        conn = getattr(self.rd, "cmd", None)
        call = getattr(conn, "call", None)
        if call is None:
            raise Unreachable("메인 프로그램과 연결되어 있지 않아요: 시작된 뒤에 다시 시도하세요")
        return await call(method, params, timeout)

    @staticmethod
    def _sample_g(bus):
        ls = bus.get("last_sample") if isinstance(bus.get("last_sample"), dict) else {}
        imu = ls.get("imu") if isinstance(ls.get("imu"), dict) else {}
        g = imu.get("gravity")
        if imu.get("valid") is not True or not isinstance(g, list) or len(g) != 3:
            return None, imu
        try:
            v = [float(x) for x in g]
        except (TypeError, ValueError):
            return None, imu
        if not all(math.isfinite(x) for x in v) or sum(x * x for x in v) < 1e-9:
            return None, imu
        return v, imu

    async def _capture(self, args, by=None):
        phase = args.get("phase")
        if phase not in ("still", "fwd", "back"):
            raise Refused("대략 보정 측정은 still / fwd / back만 받아요")
        seconds = args.get("seconds", 3.0 if phase != "back" else 2.0)
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or not 0.5 <= float(seconds) <= 8.0:
            raise Refused("측정 시간은 0.5–8초 사이여야 해요")
        out, t0, last_tilt = [], time.monotonic(), None
        capture_context = None
        label = {"still": "똑바로 두고 움직이지 마세요", "fwd": "앞으로 숙이기", "back": "뒤로 젖히기"}[phase]
        self.job = {"kind": "coarse", "title": "대략 보정 측정", "msg": f"{label}: {float(seconds):g}초",
                    "target_deg": 20 if phase == "fwd" else 0, "hold": 0.0}
        while time.monotonic() - t0 < float(seconds):
            bus = await self._bus_once()
            if bus.get("mode") != "commissioning":
                self.job = {"kind": "coarse", "title": "대략 보정 측정", "failed": True,
                            "msg": "메인 프로그램이 더 이상 캘리브레이션 모드가 아니에요"}
                if bus.get("mode") == "motion":
                    raise Refused("메인 프로그램이 이미 동작 모드예요: 일어선 뒤 서서 보정하기를 쓰세요")
                raise Refused("메인 프로그램이 캘리브레이션 모드가 아니에요: 캘리브레이션 모드로 돌아온 뒤 대략 보정을 하세요")
            self._coarse_guard(bus)
            source, _ = mount_of(bus, fresh_calib(self.rd))
            redo = helper.imu_redo_state(root=self.root)
            context = calibration_context(bus, source, redo)
            if capture_context is not None and context != capture_context:
                self.last_result = None
                raise Refused("대략 보정 측정 중에 IMU 소스 / 버스 보드 / 모드 / 세션이 바뀌었어요: 다시 측정하세요")
            capture_context = context
            g, imu = self._sample_g(bus)
            if g is not None:
                out.append({"step": phase, "t": time.monotonic() - t0, "g": g})
                tilt = imu.get("tilt_deg")
                if isinstance(tilt, (int, float)):
                    last_tilt = float(tilt)
            self.job.update({"hold": min(1.0, (time.monotonic() - t0) / float(seconds)),
                             "tilt_deg": last_tilt})
            await asyncio.sleep(0.1)
        if len(out) < 15:
            self.job = {"kind": "coarse", "title": "대략 보정 측정", "failed": True,
                        "msg": f"유효한 값을 {len(out)}개밖에 얻지 못했어요"}
            raise Refused(f"유효한 IMU 값을 {len(out)}개밖에 얻지 못했어요 (최소 15개): 모듈 배선을 확인하거나, 다시 연결한 뒤 전원을 켜세요")
        self.job = {"kind": "coarse", "title": "대략 보정 측정", "msg": f"{label} 측정 완료",
                    "done": True, "tilt_deg": last_tilt, "target_deg": 20 if phase == "fwd" else 0}
        self.log.info(f"IMU 대략 보정: ‘{label}’ 값 {len(out)}개 측정", cat="IMU",
                      ctx={"by": by, "phase": phase, "source": self.view().get("source")})
        return {"phase": phase, "n": len(out), "samples": out}

    @staticmethod
    def _translate_verify_error(err):
        text = getattr(err, "message", None) or str(err)
        low = text.lower()
        if "needs a live" in low or "last_sample" in low:
            msg = "메인 프로그램에 IMU 값이 없어요: 모듈 배선을 확인하고, 메인 프로그램이 캘리브레이션 모드이며 값이 갱신되고 있는지 확인하세요"
        elif "from upright" in low or "stand the robot upright" in low:
            msg = "똑바로 놓이지 않았어요: 두 손으로 덕을 받쳐 메인 프로그램이 보는 기울기가 ≤5°가 되게 하세요. 어떻게 놓아도 넘는다면 장착 방향이 잘못됐을 수 있어요"
        elif "from nose-down" in low or "about the vertical axis" in low:
            msg = "숙이는 방향이 맞지 않아요: 모듈이 반대로 장착됐거나 수직축을 기준으로 약 90° 돌아가 있을 수 있어요. 모듈의 실제 장착 방식과 대조해서 다시 하세요"
        elif "no nose-down tip" in low or "within 20 s" in low:
            msg = "시간 안에 앞으로 숙이는 동작이 보이지 않았어요: 똑바로 둔 뒤 20초 안에 앞으로 15–30° 숙이고 멈춰 주세요"
        elif "cancelled by relax" in low:
            msg = "토크 해제로 검증이 중단됐어요: 덕을 잘 붙잡고 다시 해 주세요"
        else:
            msg = f"메인 프로그램 검증을 통과하지 못했어요: {text}"
        return msg + ". 메인 프로그램은 아무것도 저장하지 않았어요 (Nothing saved)"

    async def _hold(self, by=None):
        """标定模式「站姿使能」（用户 10-21：「咱标定也能站姿不就好了吗？非要切到运动模式」）。
        fork 标定模式的 hold-home：15 颗一起 3 秒转到 HOME、锁住，IMU 照常读，站着校准就在标定模式里做。
        方向跟第 3 步「写进主程序」同一套，零位用主程序文件里的（出厂 2048）。失能 = 顶上的「卸力」（robot.relax）。"""
        if helper.imu_redo_state(root=self.root).get("active"):
            raise Refused("초기 IMU 보정을 다시 하는 동안에는 토크를 끈 상태로 두고, 서기 자세 토크 켜기는 하지 않아요")
        bus = await self._bus_once()
        if bus.get("mode") != "commissioning":
            raise Refused("메인 프로그램이 캘리브레이션 모드가 아니에요: 동작 모드에서는 원격 조종 카드의 ‘일어서기’를 쓰세요")
        if self.commit is None:
            raise Refused("이 덕은 ‘메인 프로그램에 저장’ 백엔드가 켜져 있지 않아서 서보 15개의 방향을 계산할 수 없어요")
        from .commit import Refused as CommitRefused
        try:
            dirs = self.commit.hold_directions()
        except CommitRefused as e:
            raise Refused(str(e)) from e
        try:
            # fork 的 command_timeout：3 秒爬升 + 2 秒稳住 + 10 秒；再加余量
            r = await self._rpc_once("robot.busCommand",
                                     {"action": "hold-home", "directions": dirs, "duration_ms": 3000},
                                     20.0, "서기 자세 토크 켜기")
        except (RpcError, Timeout, Unreachable) as e:
            text = getattr(e, "message", None) or str(e)
            low = text.lower()
            if "unknown variant" in low or "hold-home" in low and "unknown" in low:
                msg = "메인 프로그램 버전이 너무 오래돼서 캘리브레이션 모드에서 설 수 없어요: 메인 프로그램을 업데이트하세요"
            elif "still" in low and "from home" in low:
                msg = f"서기 자세까지 돌아가지 못한 관절이 있어요 ({text}): 대개 방향이 반대이거나 걸려 있는 경우예요. 토크는 이미 해제했어요. 서보 페이지에서 방향을 확인하세요"
            elif "relax" in low:
                msg = "일어서는 도중 토크 해제로 중단됐어요"
            else:
                msg = f"일어서지 못했어요: {text}"
            self.log.warn(f"캘리브레이션 모드 서기 자세 토크 켜기 실패: {msg}", cat="IMU", raw=text, ctx={"by": by, "directions": dirs})
            raise Refused(msg) from e
        self.log.info("캘리브레이션 모드 서기 자세 토크 켜기: 섰어요", cat="IMU", raw=json.dumps(r, ensure_ascii=False)[:400],
                      ctx={"by": by, "directions": dirs})
        return r

    async def _verify(self, args, by=None):
        bus = await self._bus_once()
        if bus.get("mode") != "commissioning":
            raise Refused("메인 프로그램이 이미 동작 모드예요: 일어선 뒤 서서 보정하기를 쓰세요")
        redo = self._coarse_guard(bus)
        self.view()  # invalidate a result from a different mode/source/session before consuming it
        source, _ = mount_of(bus, fresh_calib(self.rd))
        context = calibration_context(bus, source, redo)
        verified_bus = {"imu_bus": bus_imu_of(bus)}
        if self._seen_context != context:
            self.last_result = None
        mount = args.get("mount_wxyz") or args.get("mount")
        if args.get("confirmed") is not True or not isinstance(mount, list) or len(mount) != 4:
            raise Refused("먼저 모듈의 실제 장착 방식과 대조해 확인란을 체크한 뒤, 메인 프로그램에 검증을 맡기세요")
        last = self.last_result if isinstance(self.last_result, dict) else {}
        if not last.get("ok") or last.get("mode") != "coarse" or last.get("mount") != mount:
            raise Refused("이 방향은 방금 대략 보정으로 계산한 것이 아니에요: 다시 계산한 뒤 검증하세요")
        self.job = {"kind": "coarse", "title": "메인 프로그램에 검증 맡기기",
                    "msg": "똑바로 둔 다음 20초 안에 앞으로 15–30° 숙이세요", "target_deg": 20}
        try:
            # fork 的 command_timeout 是 20 秒窗口 + 10 秒；再加 5 秒余量
            r = await self._rpc_once("robot.busCommand",
                                     {"action": "verify-imu", "confirmed": True, "mount_wxyz": mount},
                                     35.0, "IMU 방향 검증")
        except (RpcError, Timeout, Unreachable) as e:
            msg = self._translate_verify_error(e)
            self.job = {"kind": "coarse", "title": "메인 프로그램 검증 실패", "failed": True, "msg": msg,
                        "raw": getattr(e, "message", None) or str(e)}
            self.log.warn(f"IMU 대략 보정 검증 실패: {msg}", cat="IMU", raw=str(e),
                          ctx={"by": by, "source": self.view().get("source")})
            raise Refused(msg) from e
        # A verifier reply alone is not success: read the exact active source and normalized mount back.
        try:
            status = await self._verified_readback(source, mount, transport=context[1])
            current_redo = helper.imu_redo_state(root=self.root)
            if redo.get("active"):
                if not current_redo.get("active") or current_redo.get("session_id") != redo.get("session_id"):
                    raise Refused("IMU 검증 후 다시 하기 세션이 바뀌었어요: 동작 모드로 돌아가지 못했어요")
                ok, result, detail = await asyncio.to_thread(
                    helper.imu_recalibrate, by or "Studio", "finish", session_id=redo["session_id"],
                    source=source, quat=self._normalized_quat(mount))
                if not ok:
                    raise Refused(helper.friendly(result, detail, "imu-recalibrate"))
                status = await self._verified_readback(source, mount, motion=True, transport=context[1])
            elif current_redo.get("active"):
                raise Refused("IMU 검증 중에 다른 다시 하기 세션이 생겼어요: 완료되지 않았어요")
            from .commit import clear_pending, load_pending, pending_matches
            pending = load_pending(self.state_dir)
            if pending and not pending_matches(pending, source, verified_bus):
                try:
                    clear_pending(self.state_dir)
                except OSError as err:
                    raise Refused("메인 프로그램이 장착 방향을 검증했지만, 이전 서기 자세 보정 결과를 지우지 못했어요: 서서 보정하기를 다시 한 뒤 메인 프로그램에 저장하세요") from err
        except (RpcError, Timeout, Unreachable, Refused) as err:
            msg = str(err) if isinstance(err, Refused) else f"메인 프로그램이 검증 응답을 보냈지만, 캘리브레이션을 다시 읽어 확인하지 못했어요: {err}"
            self.job = {"kind": "coarse", "title": "IMU 캘리브레이션을 아직 다시 읽어 확인하지 못했어요", "failed": True, "msg": msg}
            self.last_result = None
            raise Refused(msg) from err
        self.last_result = None
        self.job = {"kind": "coarse", "title": "메인 프로그램 검증 통과", "done": True,
                    "msg": "캘리브레이션 파일에 저장했어요. IMU 방향이 확인됐어요"}
        self.log.info("IMU 대략 보정 검증 통과: 메인 프로그램이 장착 방향을 캘리브레이션 파일에 저장했어요", cat="IMU",
                      ctx={"by": by, "source": self.view().get("source"), "mount": mount})
        return {"ok": True, "note": "메인 프로그램 검증을 통과했고, 장착 방향을 캘리브레이션 파일에 저장했어요", "reply": r, "calibration": status}

    @staticmethod
    def _normalized_quat(quat):
        if (not isinstance(quat, list) or len(quat) != 4
                or any(not isinstance(x, (int, float)) or isinstance(x, bool) or not math.isfinite(x) for x in quat)):
            raise Refused("다시 읽은 IMU 쿼터니언이 유효하지 않아요")
        norm = math.sqrt(sum(x*x for x in quat))
        if norm < 1e-9:
            raise Refused("다시 읽은 IMU 쿼터니언이 유효하지 않아요")
        return [x/norm for x in quat]

    async def _verified_readback(self, source, mount, motion=False, transport=None):
        status = await self._rpc_once("robot.busCommand", {"action": "calibration-status"}, 5.0, "캘리브레이션 상태 다시 읽기")
        bus = await self._bus_once()
        if calibration_context(bus, source, {})[1] != transport:
            raise Refused("IMU 검증 중에 버스 보드가 바뀌었어요: 다시 측정한 뒤 검증하세요")
        if not isinstance(status, dict) or status.get("imu_source") != source:
            raise Refused("메인 프로그램의 현재 IMU 소스를 정확히 다시 읽지 못했어요")
        got_source, got_mount = mount_of(bus, status)
        if got_source != source or not got_mount or got_mount.get("verified") is not True:
            raise Refused("메인 프로그램의 IMU 소스 / verified 값을 정확히 다시 읽지 못했어요")
        expected, got = self._normalized_quat(mount), self._normalized_quat(got_mount.get("quat"))
        if not all(math.isclose(a, b, rel_tol=0.0, abs_tol=1e-8) for a, b in zip(got_mount["quat"], got)):
            raise Refused("메인 프로그램에서 다시 읽은 IMU 쿼터니언이 정규화되지 않았어요")
        if not all(math.isclose(a, b, rel_tol=0.0, abs_tol=1e-8) for a, b in zip(expected, got)):
            raise Refused("메인 프로그램에서 다시 읽은 IMU 방향이 방금 검증한 방향과 달라요")
        cal = status.get("calibration") if isinstance(status.get("calibration"), dict) else {}
        stored = ({"quat": cal.get("imu_mount_quat"), "verified": cal.get("imu_mount_verified")}
                  if source == "bus" else (cal.get("imu_mounts") or {}).get(source) or {})
        raw = stored.get("quat")
        if (stored.get("verified") is not True or not isinstance(raw, list) or len(raw) != 4
                or not all(isinstance(a, (int, float)) and not isinstance(a, bool)
                           and math.isclose(a, b, rel_tol=0.0, abs_tol=1e-8) for a, b in zip(raw, expected))):
            raise Refused("메인 프로그램의 현재 IMU 원본 캘리브레이션 필드를 다시 읽은 값이 일치하지 않아요")
        if motion and (bus.get("mode") != "motion" or bus.get("phase") != "control"):
            raise Refused("IMU 방향은 검증됐지만, 동작 모드를 아직 다시 읽어 확인하지 못했어요")
        if hasattr(self.rd, "calib"):
            self.rd.calib.set(status)
        return status

    async def handle(self, args, by=None):
        op = args.get("op")
        if op in ("redo-start", "redo-cancel"):
            return await self._redo_op(args, by)
        if op == "solve":
            samples = args.get("samples")
            if not isinstance(samples, list) or not samples:
                raise Refused("받은 값이 없어요")
            if len(samples) > MAX_SAMPLES:
                raise Refused(f"값이 너무 많아요 ({len(samples)}개, 최대 {MAX_SAMPLES}개)")
            mode = args.get("mode", "full")
            if mode not in ("full", "coarse"):
                raise Refused(f"알 수 없는 보정 방식: {mode}")
            if mode == "coarse" and self.view().get("mode") == "motion":
                raise Refused("메인 프로그램이 이미 동작 모드예요: 일어선 뒤 서서 보정하기를 쓰세요")
            # 旧方向只认主程序那份（不收页面传的），页面传来的 rules / home_gravity 也不透传（审查 A3）
            view = self.view()
            context = self._seen_context
            redo = helper.imu_redo_state(root=self.root)
            if redo.get("active") and mode != "coarse":
                raise Refused("초기 IMU 보정을 다시 하는 동안에는 정지 / 앞으로 숙이기 대략 보정을 쓰고, 토크를 끈 상태로 두세요")
            if mode == "coarse":
                self._coarse_guard(await self._bus_once())
            old = (view["mount"] or {}).get("quat")
            old_verified = bool((view["mount"] or {}).get("verified"))
            res = await asyncio.to_thread(lambda: imu_calib.solve(
                samples, frame="body", old_mount=old, mode=mode, old_verified=old_verified))
            self.view()
            if self._seen_context != context:
                self.last_result = None
                raise Refused("측정 후 IMU 소스 / 버스 보드 / 모드 / 세션이 바뀌었어요: 다시 측정한 뒤 계산하세요")
            self.last_result = res
            detail = json.dumps({k: res.get(k) for k in ("mount", "quality", "confirm", "parts", "redo") if k in res},
                                ensure_ascii=False)[:1500]
            if res.get("ok"):
                self.log.info("IMU 장착 방향을 계산했어요 (아직 메인 프로그램에 저장하지 않음)", cat="IMU", raw=detail,
                              ctx={"by": by, "source": view["source"], "mode": mode, "old_verified": old_verified})
                if mode == "full":
                    try:
                        from .commit import save_pending
                        save_pending(self.state_dir, view["source"], res.get("mount"), res.get("quality"), by,
                                     imu_bus=view.get("imu_bus"))
                    except Exception as e:  # noqa: BLE001 —— 存不下不影响这一次的结果给页面看
                        self.log.error("이번 IMU 방향을 기록하지 못했어요", cat="IMU", raw=f"{type(e).__name__}: {e}", exc=True,
                                       hint="다시 보정할 때 한 번 더 기록해요. 계속 안 되면 진단 패키지를 내보내세요")
                    res["check"] = self._check(res, view, old, old_verified, by)
            else:
                redo = ", ".join(res.get("redo") or []) or "—"
                self.log.warn(f"IMU 보정 실패: {res.get('reason')} (다시 할 단계: {redo})", cat="IMU", raw=detail, step="장착 방향 계산",
                              ctx={"by": by, "source": view["source"], "mode": mode},
                              hint="페이지 안내에 따라 그 단계를 다시 하세요. 그래도 안 되면 진단 패키지를 내보내세요")
            return res
        if op == "hold":
            return await self._hold(by)
        if op == "coarse-capture":
            try:
                return await self._capture(args, by)
            except (Exception, asyncio.CancelledError) as err:
                self.job = {"kind": "coarse", "title": "대략 보정 측정을 끝내지 못했어요", "failed": True,
                            "msg": str(err) or "측정이 중단됐어요: 다시 측정하거나 다시 하기를 취소하세요"}
                raise
        if op == "verify":
            return await self._verify(args, by)
        if op in ("save", "coarse", "detect", "set_chip"):
            if op == "save":
                raise Refused("새 IMU 방향을 기록했어요: ‘시작 체크리스트’ 3단계에서 ‘메인 프로그램에 저장’을 누르세요")
            if op == "coarse":
                raise Refused("대략 보정은 페이지의 ‘대략 보정’ 3단계 버튼을 쓰세요: 정지 측정, 앞으로 숙이기 측정, 메인 프로그램에 검증 맡기기")
            raise Refused(ON_DUCK)
        raise Refused(f"알 수 없는 명령: {op}")

    def _check(self, res, view, old, old_verified, by):
        """完整站着校完（solve full、ok）：跟主程序现在用的方向比一比，够近就给上手清单记一笔「核对过」（审查 O4）。
        只记一笔核对，**不往鸭子写任何东西**（写入要上鸭子再接）。回给页面看的 {recorded, diff_deg, tilt_deg, why}。"""
        parts = res.get("parts") or {}
        diff, tilt = parts.get("total_deg"), parts.get("stand_tilt_deg")
        why = None
        if not old or not old_verified:
            why = "메인 프로그램에 저장된 방향이 아직 확인되지 않았어요 (verified가 true가 아님): 먼저 대략 보정하고 저장해야 대조할 수 있어요"
        elif not isinstance(diff, (int, float)) or not isinstance(tilt, (int, float)):
            why = "이번에는 몇 도 차이인지 계산하지 못했어요"
        elif tilt > imu_calib.RULES["stand_confirm_deg"]:
            why = (f"서기 자세 기울기 {tilt:.1f}° (≤ {imu_calib.RULES['stand_confirm_deg']:.0f}°여야 함): 대개 다리 영점 보정이 덜 됐거나, "
                   "책상이 평평하지 않거나, 정지 중에 손이 닿은 경우예요")
        elif diff >= CHECK_MAX_DIFF_DEG:
            why = f"메인 프로그램이 지금 쓰는 방향과 이번 계산 결과가 {diff:.1f}° 차이 나요 (< {CHECK_MAX_DIFF_DEG:g}°여야 함): 새 방향을 저장해야 해요 (저장 기능은 덕에서 연결 예정)"
        ok = why is None
        out = {"recorded": False, "ok": ok, "diff_deg": diff, "tilt_deg": tilt, "why": why}
        hook = self.on_check
        # 方向没确认过的不记（清单那一步本来就是「没做」）；差得多的也记：最近一次核对说「差 x°」，清单照实写「要重做」
        if hook is not None and old and old_verified and isinstance(diff, (int, float)):
            try:
                out["recorded"] = bool(hook({"source": view["source"], "quat": old, "verified": True,
                                             "diff_deg": diff, "tilt_deg": tilt, "ok": ok, "by": by}))
            except Exception as e:  # noqa: BLE001 —— 记不上不影响算方向
                self.log.error("‘IMU 대조 완료’를 기록하다가 오류가 났어요", cat="IMU", raw=f"{type(e).__name__}: {e}", exc=True,
                               hint="Studio 문제예요. 보정 결과는 그대로 볼 수 있어요")
        if ok:
            self.log.info(f"IMU 방향 대조 완료: 메인 프로그램이 지금 쓰는 방향과 {diff:.1f}° 차이, 서기 자세 기울기 {tilt:.1f}°", cat="IMU",
                          ctx={"by": by, "source": view["source"]})
        else:
            self.log.info(f"이번 IMU 방향은 ‘대조 완료’로 치지 않았어요: {why}", cat="IMU", ctx={"by": by, "source": view["source"]})
        return out
