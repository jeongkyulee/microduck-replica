# -*- coding: utf-8 -*-
"""飞特 STS/SMS 总线的最小实现：包格式、读写、同步读写、重启。

对照 docs/飞特资料/SCS通信协议-v1.0-2026-06-09.md 和 磁编码STS内存表手册-v1.1-2026-08-27.md 写的，
不依赖飞特 SDK。字节序按磁编码系列：小端。

搬自同仓库 tools/servo-web/feetech.py（v0.15.4，我们自己的代码，在真机上用过）。Studio 里改了两处：
- 逐颗通信统计（per_id）：问了几次、回了几次、丢了几次、连着丢几次、状态位报警几次。
  servo-web 只有整条总线的累计数（用户 10-18 要「每颗回复有没有丢帧」）；口径照 robotd 的
  communication_stats（missing / timeout / consecutive）。
- serial 用到时才导入：用模拟器（sim_bus）时不需要 pyserial。
"""
import struct
import threading
import time

PING, READ, WRITE, REG_WRITE, ACTION = 0x01, 0x02, 0x03, 0x04, 0x05
RECOVERY, REBOOT, BACKUP, RESET_TURNS, CALIBRATE = 0x06, 0x08, 0x09, 0x0A, 0x0B
SYNC_READ, SYNC_WRITE = 0x82, 0x83
INSTR_NAMES = {0x01: "PING", 0x02: "READ", 0x03: "WRITE", 0x04: "REG_WRITE", 0x05: "ACTION",
               0x06: "파라미터 복원", 0x08: "REBOOT", 0x09: "파라미터 백업", 0x0A: "회전수 초기화", 0x0B: "위치 보정",
               0x82: "SYNC_READ", 0x83: "SYNC_WRITE"}
BROADCAST = 0xFE

# 内存表：地址 -> (名字, 字节数, 区)。给寄存器导出用。
REGISTERS = {
    0: ("펌웨어 주 버전", 1, "읽기 전용"), 1: ("펌웨어 부 버전", 1, "읽기 전용"), 2: ("END 바이트 순서(0=리틀 엔디언)", 1, "읽기 전용"),
    3: ("서보 주 버전", 1, "읽기 전용"), 4: ("서보 부 버전", 1, "읽기 전용"),
    5: ("ID", 1, "EEPROM"), 6: ("통신 속도(0=1M)", 1, "EEPROM"), 7: ("예약 주소(STS에는 응답 지연 레지스터 없음)", 1, "EEPROM"),
    8: ("응답 상태 레벨", 1, "EEPROM"), 9: ("최소 각도 제한", 2, "EEPROM"), 11: ("최대 각도 제한", 2, "EEPROM"),
    13: ("최고 온도 상한", 1, "EEPROM"), 14: ("최고 입력 전압", 1, "EEPROM"), 15: ("최저 입력 전압", 1, "EEPROM"),
    16: ("최대 토크", 2, "EEPROM"), 18: ("위상", 1, "EEPROM"), 19: ("언로드 조건", 1, "EEPROM"),
    20: ("LED 경보 조건", 1, "EEPROM"), 21: ("위치 루프 P", 1, "EEPROM"), 22: ("위치 루프 D", 1, "EEPROM"),
    23: ("위치 루프 I", 1, "EEPROM"), 24: ("최소 기동 토크", 1, "EEPROM"), 25: ("적분 제한값", 1, "EEPROM"),
    26: ("정방향 불감대", 1, "EEPROM"), 27: ("역방향 불감대", 1, "EEPROM"), 28: ("보호 전류", 2, "EEPROM"),
    30: ("각도 분해능", 1, "EEPROM"), 31: ("위치 오프셋", 2, "EEPROM"), 33: ("동작 모드", 1, "EEPROM"),
    34: ("유지 토크", 1, "EEPROM"), 35: ("보호 시간", 1, "EEPROM"), 36: ("과부하 토크", 1, "EEPROM"),
    37: ("속도 루프 P", 1, "EEPROM"), 38: ("과전류 보호 시간", 1, "EEPROM"), 39: ("속도 루프 I", 1, "EEPROM"),
    40: ("토크 스위치", 1, "SRAM"), 41: ("가속도", 1, "SRAM"), 42: ("목표 위치", 2, "SRAM"),
    44: ("PWM 개루프 속도", 2, "SRAM"), 46: ("동작 속도", 2, "SRAM"), 48: ("토크 제한", 2, "SRAM"),
    # 50–52：STS 手册写「无定义」；HD-1910 这里是运行中的 P / D / I（RAM，上电从 21–23 拷过来）。
    # 主程序上力就写这里（fork duck-control/src/hd1910.rs:77-79、149、257-267；hd1910_test.rs:44-47）
    50: ("위치 루프 P(실행 중)", 1, "SRAM"), 51: ("위치 루프 D(실행 중)", 1, "SRAM"), 52: ("위치 루프 I(실행 중)", 1, "SRAM"),
    55: ("잠금 플래그", 1, "SRAM"),
    56: ("현재 위치", 2, "피드백"), 58: ("현재 속도", 2, "피드백"), 60: ("현재 부하", 2, "피드백"),
    62: ("현재 전압(0.1V)", 1, "피드백"), 63: ("현재 온도(°C)", 1, "피드백"), 64: ("비동기 쓰기 플래그", 1, "피드백"),
    65: ("서보 상태 비트", 1, "피드백"), 66: ("이동 플래그", 1, "피드백"), 67: ("목표 위치(다시 읽기)", 2, "피드백"),
    69: ("현재 전류(6.5mA)", 2, "피드백"),
    80: ("이동 속도 임계값", 1, "공장 설정"), 81: ("DTs(ms)", 1, "공장 설정"), 82: ("속도 단위 계수", 1, "공장 설정"),
    83: ("최소 속도 제한", 1, "공장 설정"), 84: ("최대 속도 제한", 1, "공장 설정"), 85: ("가속도 제한", 1, "공장 설정"),
    86: ("가속도 배수", 1, "공장 설정"),
}
STATUS_BITS = {0: "전압", 1: "자기 엔코더", 2: "온도", 3: "전류", 5: "부하"}
DUMP_END = max(REGISTERS) + 1   # 87：寄存器表最后一个地址 86


def sign15(v):
    """BIT15 是方向位的 16 位量（位置、速度、电流）。"""
    return -(v & 0x7FFF) if v & 0x8000 else v


def sign10(v):
    """BIT10 是方向位（负载）。"""
    return -(v & 0x3FF) if v & 0x400 else v


class BusError(Exception):
    pass


class BusTimeout(BusError):
    """没应答或应答不完整。应答级别 0 时写指令本来就不回包，调用方自己决定算不算错。"""


def hexs(b):
    return " ".join(f"{x:02x}" for x in b)


class FeetechBus:
    def __init__(self, port, baud=1_000_000, timeout=0.02, ser=None):
        # ser 给模拟器用（sim_bus.SimSerial），真机走串口
        if ser is None:
            import serial   # noqa: PLC0415 —— 只有真串口才要 pyserial
            ser = serial.Serial(port, baud, timeout=timeout, write_timeout=0.1)
        self.ser = ser
        # 串口互斥锁。别叫 self.lock：会盖住下面的 lock(sid)「加 EEPROM 锁」方法（2026-09-20 真机踩到）
        self._io = threading.Lock()
        # 原始收发记录：设一个 trace(文本) 回调就开始记。飞特不支持的操作照样回"成功"，
        # 只有对着十六进制才分得清「真做了」和「装作做了」。10 Hz 的状态轮询不记，不然日志全是它
        self.trace = None
        self.trace_skip = {SYNC_READ, SYNC_WRITE}
        self._last = (None, None)
        self.stats = {"tx": 0, "rx_ok": 0, "timeout": 0, "bad_checksum": 0, "bad_id": 0}
        # 逐颗：{id: {"asked", "ok", "missed", "alarm", "streak", "max_streak"}}。
        # 校验错的帧里 ID 不可信，只记在总线级 stats 里
        self.per_id = {}

    def _note(self, sid, ok, err=0):
        c = self.per_id.get(sid)
        if c is None:
            c = self.per_id[sid] = {"asked": 0, "ok": 0, "missed": 0, "alarm": 0, "streak": 0, "max_streak": 0}
        c["asked"] += 1
        if ok:
            c["ok"] += 1
            c["streak"] = 0
            if err:
                c["alarm"] += 1
        else:
            c["missed"] += 1
            c["streak"] += 1
            c["max_streak"] = max(c["max_streak"], c["streak"])

    def close(self):
        self.ser.close()

    # ---- 包 ----
    @staticmethod
    def _packet(sid, instr, params=b""):
        length = len(params) + 2
        chk = (~(sid + length + instr + sum(params))) & 0xFF
        return bytes([0xFF, 0xFF, sid, length, instr]) + bytes(params) + bytes([chk])

    def _send(self, sid, instr, params=b""):
        self.ser.reset_input_buffer()
        pkt = self._packet(sid, instr, params)
        self.ser.write(pkt)
        self.stats["tx"] += 1
        self._last = (sid, instr)
        if self.trace and instr not in self.trace_skip:
            note = ""
            if instr in (READ, WRITE) and params:
                reg = REGISTERS.get(params[0])
                note = f"  주소 {params[0]}" + (f" ‘{reg[0]}’" if reg else "") + (
                    f" 쓰기 {list(params[1:])}" if instr == WRITE else f" {params[1]}바이트 읽기")
            self.trace(f"→ #{sid} {INSTR_NAMES.get(instr, hex(instr))} {hexs(pkt)}{note}")

    def _read_status(self, expect_id=None):
        """读一个应答帧，返回 (id, error, params)。"""
        # 找 FF FF
        hdr = b""
        deadline = time.monotonic() + self.ser.timeout * 3
        while time.monotonic() < deadline:
            b = self.ser.read(1)
            if not b:
                break
            hdr = (hdr + b)[-2:]
            if hdr == b"\xff\xff":
                break
        who = f"id {expect_id}" if expect_id is not None else "서보"
        if hdr != b"\xff\xff":
            self.stats["timeout"] += 1
            raise BusTimeout(f"{who} 응답 없음({self.ser.timeout * 3 * 1000:.0f} ms 안에 프레임 헤더를 받지 못함)")
        rest = self.ser.read(2)
        if len(rest) < 2:
            self.stats["timeout"] += 1
            raise BusTimeout(f"{who} 응답이 ID/길이에서 끊김(받은 값 ff ff {hexs(rest)})")
        sid, length = rest[0], rest[1]
        body = self.ser.read(length)
        if len(body) < length:
            self.stats["timeout"] += 1
            raise BusTimeout(f"{who} 응답이 불완전함: 길이 {length} 중 {len(body)}만 받음(ff ff {hexs(rest + body)})")
        err, params, chk = body[0], body[1:-1], body[-1]
        if ((~(sid + length + err + sum(params))) & 0xFF) != chk:
            self.stats["bad_checksum"] += 1
            raise BusError(f"{who} 체크섬이 맞지 않음(ff ff {hexs(rest + body)})")
        if expect_id is not None and sid != expect_id:
            self.stats["bad_id"] += 1
            raise BusError(f"id {expect_id}의 응답을 기다렸는데 id {sid}의 응답이 옴(ff ff {hexs(rest + body)})")
        self.stats["rx_ok"] += 1
        if self.trace and self._last[1] not in self.trace_skip:
            self.trace(f"← #{sid} 상태 0x{err:02X} {hexs(b'\xff\xff' + rest + body)}"
                       + (f"  데이터 {list(params)}" if params else ""))
        return sid, err, bytes(params)

    # ---- 指令 ----
    def ping(self, sid):
        with self._io:
            self._send(sid, PING)
            try:
                _, err, _ = self._read_status(sid)
                return err
            except BusError:
                return None

    def read(self, sid, addr, n):
        with self._io:
            self._send(sid, READ, bytes([addr, n]))
            try:
                _, err, params = self._read_status(sid)
            except BusError:
                self._note(sid, False)
                raise
            self._note(sid, True, err)
            if len(params) != n:
                raise BusError(f"id {sid} 주소 {addr}부터 {n}바이트를 읽었는데 {len(params)}바이트만 돌아옴")
            return err, params

    def write(self, sid, addr, data, wait=True):
        with self._io:
            self._send(sid, WRITE, bytes([addr]) + bytes(data))
            if not wait or sid == BROADCAST:
                return None
            try:
                _, err, _ = self._read_status(sid)
                return err
            except BusTimeout:
                # 应答级别 0 时写指令不回包，不算错；调用方拿到 None 自己判断
                return None

    def write_u8(self, sid, addr, v):
        return self.write(sid, addr, [v & 0xFF])

    def write_u16(self, sid, addr, v):
        return self.write(sid, addr, struct.pack("<H", v & 0xFFFF))

    def read_u8(self, sid, addr):
        return self.read(sid, addr, 1)[1][0]

    def read_u16(self, sid, addr):
        return struct.unpack("<H", self.read(sid, addr, 2)[1])[0]

    def sync_write(self, addr, length, id_values):
        """id_values: [(id, bytes), ...]，每个 bytes 长度 = length。"""
        params = bytes([addr, length])
        for sid, data in id_values:
            assert len(data) == length
            params += bytes([sid]) + bytes(data)
        with self._io:
            self._send(BROADCAST, SYNC_WRITE, params)

    def sync_read(self, ids, addr, n):
        """返回 {id: (err, params) 或 None}；按应答里的 ID 归档，缺包不连带丢后续包。"""
        out = dict.fromkeys(ids)
        with self._io:
            self._send(BROADCAST, SYNC_READ, bytes([addr, n]) + bytes(ids))
            for _ in ids:
                try:
                    sid, err, params = self._read_status()
                except BusTimeout:
                    break
                except BusError:
                    continue
                if sid not in out:
                    self.stats["bad_id"] += 1
                elif len(params) == n and out[sid] is None:
                    out[sid] = (err, params)
            for sid, v in out.items():
                self._note(sid, v is not None, v[0] if v else 0)
        return out

    def reboot(self, sid):
        """0x08，无应答，约 800 ms 后回来。"""
        with self._io:
            self._send(sid, REBOOT)

    def calibrate_to(self, sid, value=None):
        """0x0B 位置校准：把舵机「现在这个位置」的读数改成 value（不给就是中位 2048），偏移舵机自己算、自己存。
        协议手册 4.9：STS ≥3.10、HLS ≥3.43 支持带参数。HD-1910（固件 3.46）不认扭矩开关写 128，只能走这个。
        返回应答里的状态字节；没应答返回 None。"""
        params = b"" if value is None else struct.pack("<H", value & 0xFFFF)
        with self._io:
            self._send(sid, CALIBRATE, params)
            try:
                return self._read_status(sid)[1]
            except BusTimeout:
                return None

    def unlock(self, sid):
        return self.write_u8(sid, 55, 0)

    def lock(self, sid):
        return self.write_u8(sid, 55, 1)

    # ---- 组合动作 ----
    def state(self, sid):
        """56..70：位置 速度 负载 电压 温度 异步写 状态 移动 目标 电流 = 15 字节。"""
        err, p = self.read(sid, 56, 15)
        return self._decode_state(err, p)

    @staticmethod
    def _decode_state(err, p):
        pos, spd, load = struct.unpack_from("<HHH", p, 0)
        goal, cur = struct.unpack_from("<HH", p, 11)
        return {
            "err": err, "pos": sign15(pos), "speed": sign15(spd), "load": sign10(load),
            "volt": p[6] / 10.0, "temp": p[7], "status": p[9], "moving": p[10],
            "goal": sign15(goal), "current_ma": sign15(cur) * 6.5,
            "status_text": "".join(n for b, n in STATUS_BITS.items() if p[9] >> b & 1) or "",
        }

    def states(self, ids):
        """一次 sync_read 拿全部，失败的 ID 值为 None。"""
        raw = self.sync_read(ids, 56, 15)
        return {sid: (self._decode_state(*v) if v else None) for sid, v in raw.items()}

    def dump(self, sid):
        """0–86 全读，按 REGISTERS 解码。"""
        raw = b""
        for start in range(0, DUMP_END, 10):          # HD-1910 的表到 86 为止，读过头舵机只回剩下的字节
            n = min(10, DUMP_END - start)
            for attempt in range(4):
                try:
                    raw += self.read(sid, start, n)[1]
                    break
                except BusError as e:
                    if attempt == 3:
                        raise BusError(f"주소 {start}까지 내보내다 실패: {e}")
                    time.sleep(0.01)
        rows = []
        for addr in sorted(REGISTERS):
            name, size, area = REGISTERS[addr]
            v = raw[addr] if size == 1 else struct.unpack_from("<H", raw, addr)[0]
            rows.append({"addr": addr, "name": name, "area": area, "size": size, "value": v})
        return {"rows": rows, "raw": list(raw)}

    def set_id(self, old, new):
        self.unlock(old)
        # 改 ID 这一包的应答可能用新 ID 回，也可能用旧 ID 回，不等它；下一包发之前会清接收缓冲
        self.write(old, 5, [new & 0xFF], wait=False)
        time.sleep(0.02)
        self.lock(new)
        return self.ping(new) is not None
