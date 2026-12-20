"""调 root 小助手（/usr/local/sbin/microduck-helper）停、起主程序 robotd（舵机总线交接）。

Studio 不是 root。sudoers 只放行 microduck-helper 这一个全路径，所以这里用 `sudo -n`
调它、stdin 传一个 JSON，别的权限一点没有。小助手认 bus-take / bus-give-back /
bus-abort / pad-pair / pad-forget / wifi-hotspot-down / wifi-hotspot-up / calib-read / calib-commit /
ssh-status / ssh-password / imu-recalibrate 固定动词，参数逐个校验，
robotd 的状态它自己去读，不信网页传来的（deploy/INSTALL.md）。

- bus-take：停 robotd、立旗（robotd 起不来）、确认串口空出来 → Studio 打开总线。不卸力。
- bus-give-back {"soft": true}：Studio 已经在总线上全卸了 → 撤旗、起 robotd、等启动四步成功。
- bus-give-back {"marker": {...}}：不卸力交还（写交接标记，fork 的 robotd 读走并接手保持）。
  要 fork 的 robotd 装上、drop-in 打开 Environment 才认；旧版不认，会照老规矩全卸（result=limp）。
- pad-pair：以 root 跑官方 `robotctl pad pair --json`。weird-ble 板上 robotctl 会先停 btd、把适配器断电再开，
  所以这条主路能配上新 Switch Pro 类手柄。旧版小助手回 bad_verb，调用方据此退回 configd / bluetoothctl。
- pad-forget：以 root 跑官方 `robotctl pad forget MAC`。
- wifi-hotspot-down / wifi-hotspot-up：配网时关 / 开鸭子自己的热点（nmcli connection down / up
  Microduck-Hotspot）。热点本来就没开 / 本来就开着算成功；这两个不拿 bus 的 helper.lock，用 wifi.lock。
- calib-read：只读当前标定文件，回解析后的内容和现在的模式（标定 / 运动）；不拿锁、不写东西。
- calib-commit：把舵机零位 / 方向 / IMU 方向写进 robotd 的标定文件（hd1910-calibration.toml），
  出厂镜像跑标定模式时顺便删掉 commissioning drop-in，再重启主程序切运动模式。成功要
  mode=motion、phase=control，而且 calibration-status 读回来逐项一致。它跑在独立 systemd 单元里，
  Studio 被重启也只是暂时看不到输出；最终结果在 /run/microduck-helper/last-result.json。
  dry_run 只回要写的 TOML。旧版小助手回 bad_verb，调用方据此提示重装。

没装小助手（电脑上开发、台架、演示）就优雅回退：bus_take 当没做（交给 servo.open 自己的
robotd_active 检查去报错），bus_give_back 当没做（交还以后主程序由人手动起）。
"""
import json
import os
import queue
import re
import stat
import subprocess
import sys
import threading
import time

HELPER = "/usr/local/sbin/microduck-helper"
FLAG = "/run/microduck-helper/bus-held"       # 接管期间立着：robotd 的 drop-in 看到它就不肯起来
LAST_RESULT = "/run/microduck-helper/last-result.json"
IMU_REDO_MANIFEST = "/var/lib/microduck-helper/imu-recalibrate/manifest.json"

_avail = None


def flag_present():
    """接管旗在不在（只在 Linux 上查；电脑 / 测试里 patch 这个函数）。"""
    if not sys.platform.startswith("linux"):
        return False
    return os.path.exists(FLAG)


def available(refresh=False):
    """小助手在不在、sudoers 放行没（结果缓存：装不装在运行中不会变）。
    用 `sudo -n microduck-helper bus-nope` 探：能调就返回 2（动词不认识，说明文件在、sudoers 放行）；
    返回别的 = 没装 / 没放行 / 不在 Linux。refresh=True 时重新探一次（配网每次连接都要看）。"""
    global _avail
    if refresh:
        _avail = None
    if _avail is not None:
        return _avail
    if not sys.platform.startswith("linux") or not os.path.exists(HELPER):
        _avail = False
        return False
    try:
        r = subprocess.run(["sudo", "-n", HELPER, "bus-nope"], capture_output=True, text=True, timeout=5)
        _avail = r.returncode == 2
    except (OSError, subprocess.TimeoutExpired):
        _avail = False
    return _avail


def _call(verb, payload, timeout, on_line=None):
    """跑 `sudo -n microduck-helper <verb>`，stdin 传 JSON。回 (ok, result, detail)。
    ok = 最后一行 done 的 exit 是 0；result / detail 是 done 那一行的 detail 字段。
    on_line 给了就边跑边把每一行进度交出去（写标定的进度）；不给还是等它跑完再解析。"""
    data = json.dumps(payload, ensure_ascii=False)
    if on_line is None:
        try:
            proc = subprocess.run(["sudo", "-n", HELPER, verb], input=data,
                                  capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"{type(e).__name__}", None
        result, detail = None, None
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("step") == "done":
                d = obj.get("detail") or {}
                result, detail = d.get("result"), d
        if result is None:
            err = (proc.stderr or "").strip() or (proc.stdout or "").strip()
            return False, err or f"exit {proc.returncode}", None
        return detail.get("exit") == 0, result, detail
    return _call_stream(verb, data, timeout, on_line)


def _call_stream(verb, data, timeout, on_line):
    """同一条命令，但把标准输出一行一行交出去（小助手每一步一行）。stderr 并进 stdout：
    这样 sudo 自己报的错也不会把管道堵住。"""
    try:
        proc = subprocess.Popen(["sudo", "-n", HELPER, verb], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
    except OSError as e:
        return False, f"{type(e).__name__}", None
    try:
        proc.stdin.write(data)
        proc.stdin.close()
    except OSError:
        pass
    lines = queue.Queue()

    def reader():
        try:
            for line in proc.stdout:
                lines.put(line)
        finally:
            lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    result, detail, noise = None, None, []
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            try:
                proc.kill()
            except OSError:
                pass
            return False, "TimeoutExpired", None
        try:
            line = lines.get(timeout=min(0.2, left))
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        if line is None:
            break
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            noise.append(line)
            continue
        if obj.get("step") == "done":
            d = obj.get("detail") or {}
            result, detail = d.get("result"), d
        elif on_line is not None:
            on_line(obj)
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
    if result is None:
        return False, "\n".join(noise[-5:]) or f"exit {proc.returncode}", None
    return detail.get("exit") == 0, result, detail


def bus_take(by, allow_seated=False, timeout=30):
    """停 robotd、把舵机总线交给 Studio（不卸力）。回 (ok, result, detail)。"""
    return _call("bus-take", {"by": by, "allow_seated": allow_seated}, timeout)


def bus_give_back(by, *, soft=True, marker=None, timeout=60):
    """交还总线、起 robotd。soft=True 是软交还（Studio 已全卸）；传 marker 是不卸力交还（fork 接手保持）。
    回 (ok, result, detail)。"""
    payload = {"by": by, "soft": True} if soft else {"by": by, "marker": marker}
    return _call("bus-give-back", payload, timeout)


def bus_abort(by, timeout=10):
    """中止交接（交接倒数期间页面按了卸力）：KILL robotd、删标记、把总线还给 Studio。回 (ok, result, detail)。"""
    return _call("bus-abort", {"by": by}, timeout)


def pad_pair(by, mac=None, timeout=60):
    """官方 robotctl pad pair（小助手以 root 跑）。回 (ok, result, detail)。
    detail["pair"] 是 PadPairResult；detail["stderr"] 是 robotctl 的几行提示（暂停 btd、警告等）。"""
    payload = {"by": by, "timeout": timeout}
    if mac:
        payload["mac"] = mac
    return _call("pad-pair", payload, timeout + 45)


def pad_forget(by, mac, timeout=60):
    """官方 robotctl pad forget（小助手以 root 跑）。回 (ok, result, detail)。"""
    return _call("pad-forget", {"by": by, "mac": mac}, timeout)


def wifi_hotspot_down(by, ssid=None, timeout=30):
    """关鸭子自己的热点（小助手最多等 10 秒）。热点本来就没开算成功。ssid 写进连接窗口文件，给 netcheck 看。"""
    payload = {"by": by}
    if ssid:
        payload["ssid"] = ssid
    return _call("wifi-hotspot-down", payload, timeout)


def wifi_hotspot_up(by, timeout=40):
    """开鸭子自己的热点（小助手最多等 30 秒）。本来就开着算成功。回 (ok, result, detail)。"""
    return _call("wifi-hotspot-up", {"by": by}, timeout)


def calib_read(by=None, timeout=10):
    """只读主程序的标定文件和现在的模式（calib-read）。回 (ok, result, detail)。"""
    payload = {"by": by} if by else {}
    return _call("calib-read", payload, timeout)


def imu_recalibrate(by, action, *, confirmed=None, session_id=None, source=None, quat=None, timeout=180):
    """Fixed root verb; commands, services and file paths are never accepted."""
    payload = {"by": by, "action": action}
    for name, value in (("confirmed", confirmed), ("session_id", session_id), ("source", source), ("quat", quat)):
        if value is not None:
            payload[name] = value
    return _call("imu-recalibrate", payload, timeout)


def imu_redo_state(*, root="/"):
    """Read the persistent root-owned public manifest. No sudo in the 10 Hz view loop."""
    empty = {"active": False, "phase": "idle", "session_id": None, "source": None}
    path = os.path.join(root, IMU_REDO_MANIFEST.lstrip("/"))
    try:
        for target in (os.path.dirname(os.path.dirname(os.path.dirname(path))), os.path.dirname(os.path.dirname(path)),
                       os.path.dirname(path), path):
            st = os.lstat(target)
            if stat.S_ISLNK(st.st_mode) or (root == "/" and (st.st_uid != 0 or st.st_mode & 0o022)):
                raise ValueError("세션 파일 또는 디렉터리의 소유자 / 권한이 안전하지 않아요")
        if not stat.S_ISREG(st.st_mode) or st.st_size > 65536:
            raise ValueError("세션 파일 형식이 올바르지 않아요")
        with open(path, encoding="utf-8") as stream:
            m = json.load(stream)
        if (m.get("schema") != "microduck-imu-recalibrate/1" or type(m.get("active")) is not bool
                or not re.fullmatch(r"[0-9a-f]{32}", m.get("session_id", ""))
                or m.get("source") not in ("bus", "bno08x", "lsm6dsv16x")):
            raise ValueError("세션 파일 내용이 올바르지 않아요")
        if not m["active"]:
            return empty
        return {key: m.get(key) for key in ("active", "phase", "session_id", "source", "reason", "expected_quat")}
    except FileNotFoundError:
        return empty
    except (OSError, ValueError, TypeError, AttributeError) as err:
        return {**empty, "active": True, "phase": "recovery_required", "reason": f"초기 IMU 보정 세션을 읽을 수 없어요: {err}"}


def ssh_status(timeout=10):
    """SSH 密码登录开没开、ssh 在不在跑、radxa 登记了几把钥匙（ssh-status，只读）。回 (ok, result, detail)。"""
    return _call("ssh-status", {}, timeout)


def ssh_password(by, on, password=None, timeout=40):
    """打开（用户自己定的密码设给 radxa）/ 关掉 SSH 密码登录（ssh-password）。密码只走小助手的 stdin，不进日志。"""
    payload = {"by": by, "on": bool(on)}
    if on:
        payload["password"] = password
    return _call("ssh-password", payload, timeout)


def last_result():
    """读小助手最后一次写下的完整结果（Studio 重启 / 调用超时以后用）。读不到回 None。"""
    try:
        with open(LAST_RESULT, encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else None
    except (OSError, ValueError):
        return None


def calib_commit(by, joints, imu, dry_run=False, timeout=180, on_line=None):
    """把舵机零位 / 方向 / IMU 方向写进主程序（小助手 calib-commit）。回 (ok, result, detail)。
    dry_run=True 只回要写的 TOML（detail["toml"]），不写文件、不重启。on_line 收每一步进度。"""
    payload = {"by": by, "joints": joints, "imu": imu, "dry_run": bool(dry_run)}
    return _call("calib-commit", payload, timeout, on_line=on_line)


_COMMIT_WHY = {
    "committed": "메인 프로그램에 저장했고, 메인 프로그램이 동작 모드로 들어갔어요",
    "preview": "미리보기를 만들었어요 (파일은 쓰지 않았어요)",
    "bus_held": "서보 페이지가 아직 버스를 잡고 있어요: 먼저 서보 페이지에서 ‘제어 돌려주기’를 누르세요",
    "no_calibration": "덕에서 메인 프로그램의 캘리브레이션 파일을 찾을 수 없어요",
    "bad_calibration": "메인 프로그램의 현재 캘리브레이션 파일을 읽을 수 없어요",
    "joint_mismatch": "이번 서보 15개가 메인 프로그램의 캘리브레이션 파일과 맞지 않아요",
    "invalid": "저장할 내용이 검증을 통과하지 못했어요",
    "bad_toml": "새로 쓴 캘리브레이션 파일을 다시 읽어 보니 내용이 맞지 않아요",
    "restart_failed": "저장은 했지만 메인 프로그램이 시작되지 않았어요: 원래 파일로 되돌렸어요",
    "not_motion": "저장은 했지만 메인 프로그램이 30초 안에 동작 모드로 들어가지 못했어요",
    "calib_rejected": "캘리브레이션이 메인 프로그램의 검사를 통과하지 못했어요",
    "bus_unavailable": "메인 프로그램이 서보 버스를 열지 못했어요",
    "readback_mismatch": "메인 프로그램이 동작 모드로 들어갔지만, 다시 읽은 캘리브레이션이 일치하지 않아요",
    "write_failed": "저장 도중 오류가 나서 원래 파일로 되돌렸어요",
    "foreign_commissioning": "메인 프로그램의 캘리브레이션 모드를 이미지가 설정한 것이 아니어서 자동으로 전환하지 않아요",
    "refused": "메인 프로그램이 지금은 저장을 허용하지 않아요 (덕이 걷고 있거나 서 있을 수 있어요)",
    "backup_failed": "원래 캘리브레이션을 백업하지 못했어요",
    "read_failed": "현재 캘리브레이션 파일을 읽을 수 없어요",
    "bad_verb": "헬퍼가 너무 오래됐어요. deploy/install.sh로 다시 설치하세요",
    "busy": "헬퍼가 사용 중이에요 (다른 작업이 아직 끝나지 않았어요)",
    "detach_failed": "헬퍼를 독립 유닛으로 실행하지 못했어요",
    "TimeoutExpired": "180초를 기다렸지만 헬퍼가 최종 결과를 보내지 않았어요",
}

_TAKE_WHY = {
    "taken": "메인 프로그램을 멈췄어요. 버스 제어를 넘겨받았어요",
    "refused": "메인 프로그램을 멈추지 않았어요 (정책이 실행 중이거나, 서기 자세로 돌아가는 중이거나, 앉은 자세에서 허용되지 않았어요)",
    "no_guard": "robotd 보호 설정(drop-in)이 설치되지 않아서 메인 프로그램을 멈추지 않아요",
    "busy": "헬퍼가 사용 중이에요 (보드 쪽 스크립트가 실행 중이거나, 다른 버스 작업이 아직 끝나지 않았어요)",
    "stop_failed": "메인 프로그램을 멈출 수 없어요 (KILL로도 멈추지 않았어요)",
    "port_busy": "시리얼 포트가 아직 사용 중이에요",
}

_GIVE_WHY = {
    "soft": "메인 프로그램이 시작됐어요",
    "soft_failed": "메인 프로그램이 시작되지 않아요",
    "adopted": "메인 프로그램이 유지 상태를 이어받았어요 (토크 해제 안 함)",
    "limp": "메인 프로그램이 인계 표시를 인식하지 못해서, 기존 방식대로 전부 토크 해제했어요",
    "retake": "메인 프로그램이 시작되지 않아서 버스 제어를 다시 가져왔어요 (Studio가 계속 유지 중이에요)",
    "retake_failed": "버스 제어를 다시 가져오지 못했어요",
    "aborted": "제어 돌려주기가 중단됐어요 (토크 해제를 눌렀어요)",
    "refused": "시리얼 포트가 아직 사용 중이에요",
    "no_session": "서보 조정 세션이 없어요 (플래그 파일 없음)",
    "detach_failed": "제어 돌려주기를 시작하지 못했어요 (systemd-run 실패)",
}

_PAD_WHY = {
    "paired": "페어링됐어요",
    "pair_failed": "페어링하지 못했어요 (robotctl이 실패했다고 해요)",
    "no_robotctl": "덕에 공식 robotctl이 없어요 (/usr/local/bin/robotctl)",
    "timeout": "robotctl 시간이 초과되어 중지했어요",
    "bad_output": "robotctl의 응답을 해석할 수 없어요",
    "forgotten": "삭제했어요",
    "forget_failed": "삭제하지 못했어요",
    "busy": "헬퍼가 사용 중이에요 (다른 페어링이나 삭제가 아직 끝나지 않았어요)",
}

_WIFI_WHY = {
    "hotspot_down": "핫스팟을 껐어요",
    "already_down": "핫스팟이 원래 꺼져 있었어요",
    "down_failed": "핫스팟을 끄지 못했어요",
    "hotspot_up": "핫스팟을 다시 켰어요",
    "already_up": "핫스팟이 원래 켜져 있었어요",
    "up_failed": "핫스팟을 켜지 못했어요",
    "timeout": "대기 시간이 초과됐어요",
    "nmcli_failed": "현재 네트워크 연결을 확인할 수 없어요 (nmcli 오류)",
    "busy": "헬퍼가 사용 중이에요 (다른 Wi-Fi 작업이 아직 끝나지 않았어요)",
    "bad_verb": "헬퍼가 너무 오래됐어요. deploy/install.sh로 다시 설치하세요",
}

_COMMON = {
    "bad_args": "인자가 올바르지 않아요",
    "bad_marker": "인계 표시가 올바르지 않아요",
    "bad_verb": "알 수 없는 명령이에요",
    "not_root": "권한이 없어요 (root 필요)",
    "error": "헬퍼 내부 오류",
}


def friendly(result, detail, verb):
    """把 result 换成人话（result 的值见 deploy/INSTALL.md §1）。detail 里的小助手原话一并带上。"""
    if verb == "imu-recalibrate":
        if result in ("bad_verb", "denied", "not_root") or "sudo" in str(result).lower():
            return "초기 IMU 보정을 다시 하려면 새 버전의 root 헬퍼(0.7.0 이상)와 sudoers가 필요해요: deploy/install.sh를 업데이트하세요"
        return ((detail or {}).get("reason") or (detail or {}).get("msg") or
                f"초기 IMU 보정 전환을 끝내지 못했어요: {result}. 세션은 계속하거나 취소할 수 있어요")
    if verb in ("pad-pair", "pad-forget"):
        table = _PAD_WHY
    elif verb in ("wifi-hotspot-down", "wifi-hotspot-up"):
        table = _WIFI_WHY
    elif verb == "calib-commit":
        table = _COMMIT_WHY
    else:
        table = _TAKE_WHY if verb == "bus-take" else _GIVE_WHY
    msg = detail.get("msg") if isinstance(detail, dict) else None
    if verb in ("ssh-status", "ssh-password"):
        # 小助手的原话就是完整的一句（「sshd 配置检查没过，已经退回去：…」）
        if msg and result not in ("ssh_status", "ssh_password_on", "ssh_password_off"):
            return msg
        if result == "bad_verb":
            return "헬퍼가 너무 오래돼서 SSH를 켤 수 없어요: deploy/install.sh로 다시 설치하세요 (0.6.0부터 지원)"
        return _COMMON.get(result) or (result or "실패")
    # calib-commit 的小助手原话已经是完整的一句话（带「已经换回原来的文件」这类收尾），直接用；
    # 其它动词保持「结果词：原话」的写法（test_helper 的 friendly 约定）。
    if msg and verb == "calib-commit" and result not in ("committed", "preview"):
        return msg
    # 交还以后主程序在回话、只是一直报启动阶段（旧 fork 的标定模式）：别说成「起不来」，小助手的原话就是完整的一句
    if msg and verb == "bus-give-back" and isinstance(detail, dict) and detail.get("still_starting"):
        return msg
    text = table.get(result) or _COMMON.get(result) or (result or "실패")
    if result == "pair_failed" and isinstance(detail, dict) and detail.get("reason"):
        text = f"{text} ({detail['reason']})"
    if msg and msg not in text:
        text = f"{text}: {msg}"
    return text
