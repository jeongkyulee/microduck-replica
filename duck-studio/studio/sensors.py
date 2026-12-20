"""Read-only camera service health/configuration and short-lived ToF subscriptions.

Neither configuration nor mediad's hello proves that a camera is present. The
browser verifies video separately. Neither read uses a robotd control connection.
"""
import asyncio
import json
from pathlib import Path
import time
import tomllib

from .rpc import encode, parse_addr

TOF_TIMEOUT_S = 1.0
TOF_LINE_LIMIT = 64 * 1024
CAMERA_TIMEOUT_S = 0.8
CAMERA_LINE_LIMIT = 64 * 1024


def _view(state, connected=False, sensor=None, reason=None, hz=None):
    return {"state": state, "connected": connected, "sensor": sensor, "reason": reason,
            "rows": 8, "cols": 8, "hz": hz, "seq": None, "age_ms": None,
            "distance_mm": [], "status": [], "valid_count": 0,
            "nearest_mm": None, "farthest_mm": None, "zones": [], "simulated": sensor in ("sim", "fake")}


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _geometry(data):
    return all(type(data.get(key)) is int and data[key] == 8 for key in ("rows", "cols"))


def _metadata(data):
    if not isinstance(data, dict) or data.get("accepted") is not True:
        raise ValueError("ToF 구독이 수락되지 않았어요")
    if not _geometry(data) or not _integer(data.get("hz"), 1, 255):
        raise ValueError("ToF 서비스가 반환한 크기 또는 주파수가 올바르지 않아요")
    for key, limit in (("sensor", 100), ("unavailable", 2048)):
        value = data.get(key)
        if value is not None and (not isinstance(value, str) or not value or len(value) > limit):
            raise ValueError(f"ToF 서비스가 반환한 {key} 값이 올바르지 않아요")
    return data


def _frame_view(data, metadata):
    if not isinstance(data, dict) or not _geometry(data):
        raise ValueError("ToF 프레임 크기는 8×8이어야 해요")
    if not _integer(data.get("seq"), 0, 2**64 - 1):
        raise ValueError("ToF 프레임 순번이 올바르지 않아요")
    for key in ("at_us", "t_ns"):
        if key in data and not _integer(data[key], 0, 2**64 - 1):
            raise ValueError("ToF 프레임 시간이 올바르지 않아요")
    distances, statuses = data.get("distance_mm"), data.get("status")
    for values, low, high in ((distances, -32768, 32767), (statuses, 0, 255)):
        if not isinstance(values, list) or len(values) != 64 or not all(_integer(v, low, high) for v in values):
            raise ValueError("ToF 프레임에는 범위 안의 정수 거리와 상태가 64개씩 있어야 해요")
    received = time.monotonic()
    zones, valid = [], []
    for mm, status in zip(distances, statuses):
        kind = "no_target" if status == 255 else "unusable"
        if status in (5, 9) and mm > 0:
            kind = "range"
            valid.append(mm)
        zones.append({"kind": kind, "mm": mm if kind == "range" else None, "status": status})
    result = _view("ready", True, metadata.get("sensor"), hz=metadata["hz"])
    # at_us belongs to the daemon's lifetime; t_ns may come from a different
    # computer in development. A new subscription only receives future frames.
    result.update(seq=data["seq"], age_ms=max(0, int((time.monotonic() - received) * 1000)),
                  distance_mm=distances, status=statuses, zones=zones, valid_count=len(valid),
                  nearest_mm=min(valid) if valid else None, farthest_mm=max(valid) if valid else None)
    return result


def _reject_constant(value):
    raise ValueError(f"ToF JSON에 유한하지 않은 숫자가 있어요: {value}")


async def _message(reader, service="ToF", line_limit=TOF_LINE_LIMIT):
    try:
        raw = await reader.readline()
    except (ValueError, asyncio.LimitOverrunError):
        raise ValueError(f"{service} 메시지가 64 KiB를 넘었어요") from None
    if not raw:
        raise ConnectionError(f"{service} 서비스 연결이 끊겼어요")
    if len(raw) > line_limit:
        raise ValueError(f"{service} 메시지가 64 KiB를 넘었어요")
    if not raw.endswith(b"\n"):
        raise ValueError(f"{service} 메시지가 완전히 끝나지 않았어요")
    try:
        message = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError(f"{service} 서비스가 잘못된 JSON을 반환했어요") from None
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise ValueError(f"{service} 서비스가 반환한 메시지 형식이 올바르지 않아요")
    return message


class Sensors:
    def __init__(self, log=None, root="/", tof_addr="unix:/run/tofd/tof.sock", camera_signaling_port=8443,
                 camera_addr="unix:/run/mediad/media.sock"):
        self.log = log
        self.root = Path(root)
        if tof_addr != "none":
            parse_addr(tof_addr)
        self.tof_addr = tof_addr
        self.camera_signaling_port = camera_signaling_port
        if camera_addr != "none":
            parse_addr(camera_addr)
        self.camera_addr = camera_addr
        self._tof_task = None
        self._tof_waiters = {}

    async def camera(self):
        result = await asyncio.to_thread(self._camera_config)
        state, reason = await self._camera_service()
        result.update(service_state=state, service_reason=reason)
        return result

    async def _camera_service(self):
        if self.camera_addr == "none":
            return "unknown", "카메라 서비스 확인이 설정되지 않았어요"
        writer = None
        try:
            # One fresh read-only hello; do not request a capture or start video.
            async with asyncio.timeout(CAMERA_TIMEOUT_S):
                kind, *address = parse_addr(self.camera_addr)
                if kind == "unix":
                    open_unix = getattr(asyncio, "open_unix_connection", None)
                    if not callable(open_unix):
                        return "unknown", "이 기기는 Unix socket을 지원하지 않아요. 개발할 때는 tcp: 주소를 설정하세요"
                    reader, writer = await open_unix(address[0], limit=CAMERA_LINE_LIMIT)
                else:
                    reader, writer = await asyncio.open_connection(*address, limit=CAMERA_LINE_LIMIT)
                writer.write(encode(1, "hello", {}))
                await writer.drain()
                response = await _message(reader, "카메라", CAMERA_LINE_LIMIT)
                if type(response.get("id")) is not int or response["id"] != 1 or "method" in response:
                    raise ValueError("카메라 서비스의 hello 응답 형식이 올바르지 않아요")
                if "error" in response:
                    error = response["error"]
                    message = error.get("message") if isinstance(error, dict) else "hello 실패"
                    raise ValueError(f"카메라 서비스가 hello를 거부했어요: {str(message)[:2048]}")
                result = response.get("result")
                api_version = result.get("api_version") if isinstance(result, dict) else None
                if type(api_version) is not int or api_version <= 0:
                    raise ValueError("카메라 서비스의 hello에 유효한 API 버전이 없어요")
                return "online", None
        except NotImplementedError:
            return "unknown", "이 기기는 Unix socket을 지원하지 않아요. 개발할 때는 tcp: 주소를 설정하세요"
        except TimeoutError:
            return "offline", "카메라 서비스가 제때 응답하지 않았어요"
        except (ConnectionError, OSError):
            return "offline", "카메라 서비스가 오프라인이거나 연결이 끊겼어요"
        except ValueError as exc:
            return "offline", f"카메라 서비스 응답이 올바르지 않아요: {exc}"
        finally:
            if writer is not None:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), 0.1)
                except (TimeoutError, ConnectionError, OSError):
                    writer.transport.abort()

    def _camera_config(self):
        result = {"source": "unknown", "source_label": "소스 알 수 없음 (영상 확인 대기 중)",
                  "source_basis": "config", "source_verified": False,
                  "signaling_port": self.camera_signaling_port, "error": None}
        try:
            config = tomllib.loads((self.root / "etc/robot/robotd.toml").read_text(encoding="utf-8"))
        except FileNotFoundError:
            result["error"] = "카메라 소스 설정을 찾지 못했어요. 그래도 영상 연결은 시도할 수 있어요"
            return result
        except (OSError, UnicodeError, ValueError):
            result["error"] = "카메라 소스 설정을 읽을 수 없어요. 그래도 영상 연결은 시도할 수 있어요"
            return result
        media = config.get("media")
        if not isinstance(media, dict):
            result["error"] = "카메라 소스가 설정되지 않았어요. 영상 메타데이터 확인을 기다리는 중이에요"
            return result
        source = media.get("source")
        if source in ("camera", "test"):
            result["source"] = source
            result["source_label"] = ("카메라 (설정값, 아직 미검증)" if source == "camera"
                                      else "테스트 화면 (설정값)")
        elif "camera" in media:
            result["error"] = "설정에 구버전 media.camera만 있어서 현재 런타임이 무시해요. 영상 메타데이터 확인을 기다리는 중이에요"
        else:
            result["error"] = "카메라 소스 설정을 알 수 없어요. 영상 메타데이터 확인을 기다리는 중이에요"
        return result

    async def tof(self):
        if self.tof_addr == "none":
            return _view("unavailable", reason="ToF 서비스가 설정되지 않았어요")
        task = self._tof_task
        if task is None or task.done():
            task = self._tof_task = asyncio.create_task(self._read_tof())
        self._tof_waiters[task] = self._tof_waiters.get(task, 0) + 1
        try:
            return await asyncio.shield(task)
        finally:
            self._tof_waiters[task] -= 1
            if not self._tof_waiters[task]:
                del self._tof_waiters[task]
                if not task.done():
                    # A new viewer must start its own read while this canceled
                    # connection is still finishing wait_closed().
                    if self._tof_task is task:
                        self._tof_task = None
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def _read_tof(self):
        writer = None
        connected = False
        metadata = None
        try:
            async with asyncio.timeout(TOF_TIMEOUT_S):
                kind, *address = parse_addr(self.tof_addr)
                if kind == "unix":
                    open_unix = getattr(asyncio, "open_unix_connection", None)
                    if not callable(open_unix):
                        return _view("unavailable", reason="이 기기는 Unix socket을 지원하지 않아요. 개발할 때는 tcp: 주소를 설정하세요")
                    reader, writer = await open_unix(address[0], limit=TOF_LINE_LIMIT)
                else:
                    reader, writer = await asyncio.open_connection(*address, limit=TOF_LINE_LIMIT)
                connected = True
                # tofd has no hello handler: its only depth request is tof.stream.
                writer.write(encode(1, "tof.stream", {}))
                await writer.drain()
                response = await _message(reader)
                if type(response.get("id")) is not int or response["id"] != 1:
                    raise ValueError("ToF 구독 응답 순번이 올바르지 않아요")
                if "error" in response:
                    error = response["error"]
                    message = error.get("message") if isinstance(error, dict) else "구독 실패"
                    raise ValueError(f"ToF 서비스가 구독을 거부했어요: {str(message)[:2048]}")
                metadata = _metadata(response.get("result"))
                notification = await _message(reader)
                if notification.get("method") != "tof.frame" or "id" in notification:
                    raise ValueError("ToF 구독은 tof.frame 알림을 반환해야 해요")
                return _frame_view(notification.get("params"), metadata)
        except TimeoutError:
            if metadata is not None:
                reason = metadata.get("unavailable")
                return _view("unavailable" if reason else "waiting", True, metadata.get("sensor"),
                             reason or "ToF 첫 프레임을 기다리는 중이에요", metadata["hz"])
            return _view("error" if connected else "unavailable", connected,
                         reason="ToF 서비스가 제때 응답하지 않았어요" if connected else "ToF 서비스 연결 시간이 초과됐어요")
        except (ConnectionError, OSError) as exc:
            return _view("error" if connected else "unavailable", False,
                         sensor=metadata.get("sensor") if metadata else None,
                         reason="ToF 서비스 연결이 끊겼어요" if connected else f"ToF 서비스가 오프라인이에요: {exc}",
                         hz=metadata.get("hz") if metadata else None)
        except ValueError as exc:
            return _view("error", connected, sensor=metadata.get("sensor") if metadata else None,
                         reason=f"ToF 데이터가 올바르지 않아요: {exc}", hz=metadata.get("hz") if metadata else None)
        finally:
            if writer is not None:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), 0.1)
                except (TimeoutError, ConnectionError, OSError):
                    writer.transport.abort()
