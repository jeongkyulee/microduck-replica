"""Strict, versioned intent recordings. This module never talks to the robot."""
import copy
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading

from .pad_combo import Refused, SOUNDS

MAX_SECONDS, MAX_EVENTS, MAX_BYTES, MAX_RECORDINGS = 60., 6000, 1024 * 1024, 20
ID = re.compile(r"[a-f0-9]{32}\Z")
HASH = re.compile(r"[a-f0-9]{64}\Z")
HEAD_ZERO = {"neck_pitch": 0., "head_pitch": 0., "head_yaw": 0., "head_roll": 0.}
CLEANUP = (("robot.move", {"vx": 0., "vy": 0., "vyaw": 0.}), ("robot.head", HEAD_ZERO),
           ("robot.pose", {"active": False}), ("robot.mouth", {"open": 0.}),
           ("robot.sound", {"tag": "wheee", "hold": False}))


def number(value, lo, hi):
    # Compare integer bounds before float conversion: hostile JSON integers can be enormous.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi or not math.isfinite(value):
        raise Refused("동작 기록에 범위를 벗어났거나 유한하지 않은 숫자가 있어요")
    return value


def name(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 32 or any(ord(c) < 32 for c in value):
        raise Refused("이름은 1~32자여야 해요")
    return value.strip()


def validate_event(raw):
    if not isinstance(raw, dict) or set(raw) != {"t", "method", "params"}:
        raise Refused("동작 이벤트 필드가 올바르지 않아요")
    number(raw["t"], 0, MAX_SECONDS)
    method, p = raw["method"], raw["params"]
    if not isinstance(p, dict):
        raise Refused("동작 매개변수는 객체여야 해요")
    if method == "studio.posture":
        if set(p) != {"target"} or p["target"] not in ("sit", "stand"):
            raise Refused("앉기/서기 이벤트의 목표는 sit / stand만 가능해요")
        return raw
    if method == "robot.move":
        bounds = {"vx": (-.6, .6), "vy": (-.6, .6), "vyaw": (-3., 3.)}
    elif method == "robot.head":
        bounds = {k: (-2.5, 2.5) for k in HEAD_ZERO}
    elif method == "robot.pose":
        if set(p) == {"active"} and p["active"] is False:
            return raw
        if p.get("active") is not True:
            raise Refused("몸 모드는 active를 명시해야 해요")
        bounds = {"z": (-.025, .010), "roll": (-.26, .26), "pitch": (-.26, .26)}
    elif method == "robot.mouth":
        bounds = {"open": (0, 1)}
    elif method == "robot.sound":
        if isinstance(p.get("tag"), str) and p["tag"] in SOUNDS and set(p) == {"tag"}:
            return raw
        if p.get("tag") == "wheee" and set(p) == {"tag", "hold"} and isinstance(p["hold"], bool):
            return raw
        raise Refused("알 수 없는 소리 이벤트")
    else:
        # Skills need a verified completion/cancellation API before they can be recorded.
        raise Refused("알 수 없는 동작 이벤트예요. 모델 스킬은 아직 완료 상태를 확인할 수 없어요")
    if set(p) != set(bounds) | ({"active"} if method == "robot.pose" else set()):
        raise Refused("동작 매개변수 필드가 올바르지 않아요")
    for key, (lo, hi) in bounds.items():
        number(p[key], lo, hi)
    return raw


def validate_clip(raw):
    keys = {"version", "id", "name", "created", "duration_s", "fingerprint", "events"}
    if not isinstance(raw, dict) or set(raw) != keys or type(raw["version"]) is not int or raw["version"] not in (1, 2):
        raise Refused("동작 기록의 버전 또는 필드가 올바르지 않아요")
    if not isinstance(raw["id"], str) or not ID.fullmatch(raw["id"]):
        raise Refused("동작 기록 ID가 올바르지 않아요")
    if not isinstance(raw["fingerprint"], str) or not HASH.fullmatch(raw["fingerprint"]):
        raise Refused("동작 기록에 모델 및 설정 지문이 없어요")
    name(raw["name"])
    if not isinstance(raw["created"], str) or not 1 <= len(raw["created"]) <= 40:
        raise Refused("생성 시각이 올바르지 않아요")
    duration = number(raw["duration_s"], 0, MAX_SECONDS)
    events = raw["events"]
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_EVENTS:
        raise Refused("동작 이벤트 수가 올바르지 않아요 (최대 6,000개)")
    previous = 0.
    for event in events:
        validate_event(event)
        if raw["version"] == 1 and event["method"] == "studio.posture":
            raise Refused("앉기/서기 이벤트에는 v2 동작 기록이 필요해요")
        if event["t"] < previous or event["t"] > duration:
            raise Refused("동작 이벤트의 시간 순서가 뒤바뀌었거나 길이를 넘어요")
        previous = event["t"]
    try:
        payload = json.dumps(raw, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        raise Refused("동작 기록을 인코딩할 수 없어요") from None
    if len(payload) > MAX_BYTES:
        raise Refused("동작 기록이 1 MiB를 넘어요")
    return copy.deepcopy(raw)


def _unique_pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate JSON key")
        out[k] = v
    return out


class MotionStore:
    def __init__(self, state_dir, log=None):
        self.folder = Path(state_dir) / "motion-recordings" if state_dir else None
        self._lk, self._clips = threading.Lock(), {}
        self.skipped = 0
        if self.folder is None or not self.folder.is_dir():
            return
        for path in sorted(self.folder.glob("*.json")):
            try:
                if not ID.fullmatch(path.stem) or path.stat().st_size > MAX_BYTES:
                    raise Refused("파일 이름 또는 크기가 올바르지 않아요")
                with path.open("r", encoding="utf-8") as f:
                    clip = validate_clip(json.load(f, object_pairs_hook=_unique_pairs))
                if path.stem != clip["id"]:
                    raise Refused("파일 이름과 기록 ID가 일치하지 않아요")
                if len(self._clips) < MAX_RECORDINGS:
                    self._clips[clip["id"]] = clip
            except (OSError, ValueError, Refused, RecursionError) as e:
                self.skipped += 1
                if log:
                    log.warn("손상된 웹 동작 기록을 건너뛰었어요", cat="手柄", step=str(path), raw=str(e)[:200])

    def summaries(self):
        with self._lk:
            return [{"id": c["id"], "name": c["name"], "duration_s": c["duration_s"], "events": len(c["events"])}
                    for c in self._clips.values()]

    def get(self, cid):
        with self._lk:
            if not isinstance(cid, str) or cid not in self._clips:
                raise Refused("이 동작 기록을 찾을 수 없어요")
            return copy.deepcopy(self._clips[cid])

    def _write(self, clip):
        if self.folder is None:
            raise Refused("이 덕에는 state 폴더가 설정되어 있지 않아 저장할 수 없어요")
        tmp = None
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".motion-", dir=self.folder)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(clip, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.folder / (clip["id"] + ".json"))
        except OSError as e:
            raise Refused(f"동작 기록을 저장하지 못했어요: {e}") from None
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)

    def save(self, raw):
        clip = validate_clip(raw)
        with self._lk:
            if clip["id"] not in self._clips and len(self._clips) >= MAX_RECORDINGS:
                raise Refused("동작 기록은 최대 20개까지 저장할 수 있어요: 먼저 하나를 삭제하세요")
            self._write(clip)
            self._clips[clip["id"]] = clip

    def rename(self, cid, new_name):
        clip = self.get(cid)
        clip["name"] = name(new_name)
        self.save(clip)

    def delete(self, cid):
        with self._lk:
            if not isinstance(cid, str) or cid not in self._clips:
                raise Refused("이 동작 기록을 찾을 수 없어요")
            try:
                (self.folder / (cid + ".json")).unlink(missing_ok=True)
            except OSError as e:
                raise Refused(f"동작 기록을 삭제하지 못했어요: {e}") from None
            del self._clips[cid]
