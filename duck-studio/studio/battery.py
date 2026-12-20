"""电池电量估算（battery-plan.md v2 定稿）：只警告，不做任何自动动作。

鸭子上没有电量计、没有 ADC，唯一的测量是 15 颗舵机各自上报的供电电压（0.1 V 一格，舵机直接吃电池原压）。
所以电量只能「电压查表」：静置时准，带载时电压被拉低就偏低。这里的做法（审查 B-R1…B-R15 + 用户 10-18 拍板）：

    每秒一个读数   新鲜、3.0–9.5 V 的那几颗里去掉最高 3 颗、最低 3 颗再平均（不足 9 颗取中位，不足 5 颗这一秒不算）
    三类状态       rest 卸力 · light 扭矩开但没在动（保持、站着、坐着）· heavy 走路 / 做动作 / 摔了
    轻松段         rest、light 连续 ≥ 30 秒；每秒取它最近 30 秒的中位，记一个「轻松读数」
    估算           最近 5 分钟里最高的那个轻松读数（= 最轻松的那会儿）+ 读数校准 → 除以 2 查表；
                   5 分钟里一直没停下 → 最近 30 秒的中位直接查表，写明「走路中，按负载电压粗估，偏低」（粗估最多出黄条）
    起步           开机 / Studio 重启 / 读不到电压超过 10 秒以后，头 30 秒只显示「估算中」，不出黄红
    显示           整数，跟上一次差不到 2% 不动（死区）
    警告           条件连续 60 秒才亮，回到线上方 3% 并连续 60 秒才收；
                   负载线：最近 10 秒中位（校准后）低于 6.9 V 连续 30 秒 → 最醒目的一条，回到 7.0 V 以上 60 秒才收

纯计算：不碰网络、不碰总线、不起线程，时间从外面传进来（测试里能快进）。日志由调用方拿 feed() 返回的事件去记
（log_events），设置文件的读写也在这里（原子写；坏了改名 .bad、用默认值、记 warn）。
"""
import json
import math
import os
import tempfile
from collections import deque

LOG_CAT = "电池"

# 2S 锂离子 18650（NP-F550 等）静置开路电压 → 电量。几种常见 18650 曲线揉出来的折中，形状偏钴酸锂：
# 同样电压下三元电芯的电量更高，所以这张表偏保守（报得比实际低），误差约 ±15%（battery-plan.md §1.1、审查 B-R5）
OCV_TABLE = ((4.20, 100), (4.15, 95), (4.10, 89), (4.05, 83), (4.00, 77), (3.95, 70), (3.90, 63), (3.85, 55),
             (3.80, 46), (3.75, 37), (3.70, 28), (3.65, 19), (3.60, 12), (3.55, 8), (3.50, 5), (3.40, 2),
             (3.30, 1), (3.00, 0))
CELLS = 2                       # HD-1910 最高 8.4 V：只能用 2S
V_MIN, V_MAX = 3.0, 9.5         # 一颗舵机的读数在这之外就当没读到
RD_EMPTY_V, RD_FULL_V = 6.6, 8.2    # robotd 自己的直线（fork duck-control/src/model.rs:118-137），只拿来对照

ESTIMATING_S = 30       # 起步后头 30 秒只显示「估算中」（B-R2）
CALM_S = 30             # 轻松段至少这么长才算数（B-R4：60 → 30）
CALM_WINDOW_S = 300     # 「最近 5 分钟最轻松的那会儿」
LOAD_ROUGH_S = 30       # 没有轻松段时，粗估用最近 30 秒的中位
GAP_S = 10.0            # 15 颗都读不到电压超过 10 秒 → 重新起步（B-R4）
RUN_GAP_S = 10.0        # 轻松段里两个样本隔得超过这个就断开
KEEP_S = CALM_WINDOW_S + 60
WARN_HOLD_S = 60        # 黄 / 红：持续 60 秒才亮、才收
HYST_PCT = 3
LOW_MED_S = 10          # 负载线看最近 10 秒的中位
LOW_HOLD_S = 30         # 负载线：持续 30 秒才亮
LOW_CLEAR_HOLD_S = 60   # 回到线上方 0.1 V、持续 60 秒才收
LOW_CLEAR_V = 0.1
DEADBAND_PCT = 2
GLITCH_V = 1.0          # 这一秒比最近 60 秒中位低 1.0 V 以上：记一条（分清是真掉电还是读坏了，B-R4）。
                        # 不用审查说的 0.5 V：一号鸭走路时一秒的读数比中位低 0.5–0.8 V 很常见（10-12 15:32 那场 12 次），那是真负载
GLITCH_EVERY_S = 60     # 最多一分钟记一条
JUMP_PCT = 10           # 估算比上次高 10% 以上：记一条「换了电池或充过电」

# robot.state 里的 policy 标签：这些是「没在做动作」（fork robotd main.rs:3706-3720、control.rs:592）
CALM_LABELS = {"held", "walk", "stand", "homing", "sit"}
CLS_CN = {"rest": "토크 해제", "light": "서 있음 / 앉아 있음", "heavy": "걷기 / 동작 중"}

MAINTENANCE = "다 쓰면 빨리 충전하세요. 오래 안 쓸 때는 절반쯤 (약 7.4–7.6 V) 충전해서 보관하세요"
WARN_ONLY = "알림만 해요: 배터리가 다 돼도 덕이 스스로 멈추지 않아요. 다 쓰면 전원을 끄고 배터리를 빼세요 (토크 해제 상태로 둬도 전기를 써요)"


# ---------------- 查表 ----------------

def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def soc_from_cell(vc):
    """每芯电压 → 电量 %（0–100，浮点；格子之间线性插值，两头夹住）。"""
    if not _num(vc):
        return None
    if vc >= OCV_TABLE[0][0]:
        return 100.0
    for (hi_v, hi_p), (lo_v, lo_p) in zip(OCV_TABLE, OCV_TABLE[1:]):
        if lo_v <= vc <= hi_v:
            return lo_p + (vc - lo_v) / (hi_v - lo_v) * (hi_p - lo_p)
    return 0.0


def soc_from_pack(v, cells=CELLS):
    return soc_from_cell(v / cells) if _num(v) else None


def linear_pct(v):
    """robotd 的算法：6.6 V = 0%、8.2 V = 100%、中间直线（带载口径，低电量那头偏高）。"""
    if not _num(v) or v <= 0:
        return None
    return max(0.0, min(1.0, (v - RD_EMPTY_V) / (RD_FULL_V - RD_EMPTY_V))) * 100


# ---------------- 一秒一个读数 ----------------

def trimmed(volts, fresh=None):
    """15 颗电压 → 这一秒的读数：(值或 None, 用了几颗, [(下标, 电压)] 有效的)。
    有效 = 是有限的数、在 3.0–9.5 V 之间、fresh 给了的话那一颗是新鲜的。
    ≥ 9 颗去掉最高最低各 3 颗再平均；5–8 颗取中位；不足 5 颗回 None。"""
    valid = []
    for i, v in enumerate(volts or ()):
        if fresh is not None and (i >= len(fresh) or fresh[i] is not True):
            continue
        if _num(v) and V_MIN <= v <= V_MAX:
            valid.append((i, float(v)))
    n = len(valid)
    if n < 5:
        return None, n, valid
    xs = sorted(v for _, v in valid)
    if n >= 9:
        mid = xs[3:-3]
        return sum(mid) / len(mid), n, valid
    return _median(xs), n, valid


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return None
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def classify(torque_on, moving=False, fallen=False, label=None):
    """rest / light / heavy；扭矩读不到回 None（这一秒不算轻松，也不算负载线以外的任何东西）。"""
    if torque_on is False:
        return "rest"
    if torque_on is not True:
        return None
    if moving or fallen or (isinstance(label, str) and label not in CALM_LABELS):
        return "heavy"
    return "light"


def classify_robotd(bus, state):
    """robotd 的 busStatus + robot.state → 状态类别。扭矩看 native.torque_state_confirmed（回读确认的，不是命令的）；
    动没动看 move.applied 非 0、policy 标签是不是做动作（踢球、翻滚、limp_fall…）、safety.fallen。"""
    native = (bus or {}).get("native") if isinstance((bus or {}).get("native"), dict) else {}
    torque = native.get("torque_state_confirmed")
    st = state if isinstance(state, dict) else {}
    applied = (st.get("move") or {}).get("applied") if isinstance(st.get("move"), dict) else None
    moving = isinstance(applied, list) and any(_num(x) and abs(x) > 1e-3 for x in applied)
    fallen = (st.get("safety") or {}).get("fallen") is True if isinstance(st.get("safety"), dict) else False
    return classify(torque if isinstance(torque, bool) else None, moving, fallen, st.get("policy"))


def robotd_volts(bus):
    """busStatus → (15 颗电压, 15 颗 fresh)。读不到回 (None, None)。"""
    native = (bus or {}).get("native") if isinstance((bus or {}).get("native"), dict) else {}
    joints = native.get("joints")
    if not isinstance(joints, list) or not joints:
        return None, None
    js = [j if isinstance(j, dict) else {} for j in joints]
    return [j.get("volts") for j in js], [j.get("feedback_fresh") is True for j in js]


def classify_servo_session(rows):
    """调舵机时 Studio 自己占着总线：有一颗扭矩开着就算 light，全关算 rest，读不到回 None。"""
    flags = [r.get("torque") for r in rows or () if isinstance(r, dict)]
    known = [bool(f) for f in flags if f is not None and f in (0, 1)]   # servo.py 存的是 0 / 1（也认 True / False）
    if not known:
        return None
    return "light" if any(known) else "rest"


def servo_session_volts(rows):
    """servo.snapshot() 的 rows → (电压, fresh)。"""
    rs = [r if isinstance(r, dict) else {} for r in rows or ()]
    if not rs:
        return None, None
    return [r.get("volt") for r in rs], [r.get("fresh") is True for r in rs]


# ---------------- 设置 ----------------

SETTINGS_FILE = "battery-settings.json"
SETTINGS_VERSION = 1
PRESETS = {"2s_liion": "2S 리튬 배터리 (NP-F550 등)", "bench": "벤치 전원 (잔량 계산 안 함)"}
DEFAULTS = {"preset": "2s_liion", "warn_pct": 30, "red_pct": 15, "load_floor_v": 6.9, "cal_offset_v": 0.0}
RANGES = {"warn_pct": (15, 60), "red_pct": (5, 40), "load_floor_v": (6.6, 7.4), "cal_offset_v": (-0.5, 0.5)}
LABELS = {"preset": "배터리 종류", "warn_pct": "알림선", "red_pct": "빨간선", "load_floor_v": "부하 전압선", "cal_offset_v": "읽기값 보정"}
CAL_CONFIRM_V = 0.3     # 校准差超过 ±0.3 V 先问一句（多半是量错了，B-R11）


class SettingsError(ValueError):
    pass


def _check_item(k, v):
    """一项合不合法：回 (规整后的值, None) 或 (None, 原因)。"""
    if k == "preset":
        return (v, None) if v in PRESETS else (None, f"{', '.join(PRESETS)} 중 하나여야 해요")
    lo, hi = RANGES[k]
    if not _num(v):
        return None, "숫자여야 해요"
    if k in ("warn_pct", "red_pct"):
        if float(v) != int(v):
            return None, "정수여야 해요"
        v = int(v)
    else:
        v = round(float(v), 2)
    if not lo <= v <= hi:
        return None, f"{lo}–{hi} 사이여야 해요"
    return v, None


def validate_settings(values, base=None):
    """把 values（可以只给几项）合到 base（默认 DEFAULTS）上：回 (新设置, [错误……])。有错误时新设置不能用。
    不认识的项算错（页面发错了要知道）；红线至少比提醒线低 5%。"""
    out = dict(DEFAULTS if base is None else base)
    errors = []
    if not isinstance(values, dict):
        return out, ["설정은 객체여야 해요"]
    for k, v in values.items():
        if k not in DEFAULTS:
            errors.append(f"알 수 없는 설정 항목 ‘{k}’")
            continue
        good, why = _check_item(k, v)
        if why:
            errors.append(f"{LABELS[k]}: {why} (받은 값 {v!r})")
        else:
            out[k] = good
    if not errors and out["red_pct"] > out["warn_pct"] - 5:
        errors.append(f"빨간선 ({out['red_pct']}%)은 알림선 ({out['warn_pct']}%)보다 최소 5% 낮아야 해요")
    return out, errors


def settings_path(state_dir):
    return os.path.join(state_dir or ".", SETTINGS_FILE)


def load_settings(state_dir, log=None):
    """读设置。没有文件 = 默认值。文件坏了（不是 JSON、顶层不是对象）：改名成 .bad 留着、用默认值、记一行 warn；
    个别项不对：那几项用默认值、记一行 warn；不认识的项不管（以后的版本加的）。永远不抛异常。"""
    p = settings_path(state_dir)
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"최상위가 객체가 아니에요 ({type(data).__name__})")
    except FileNotFoundError:
        return dict(DEFAULTS)
    except (OSError, ValueError) as e:
        bad = p + ".bad"
        try:
            os.replace(p, bad)
        except OSError:
            bad = None
        if log is not None:
            log.warn("배터리 설정을 읽을 수 없어서 기본값을 써요", cat=LOG_CAT, step=p, raw=f"{type(e).__name__}: {e}",
                     hint=(f"손상된 파일은 {bad}에 남겨 뒀어요. 설정 페이지에서 한 번 다시 저장하면 돼요" if bad else "손상된 파일의 이름도 바꾸지 못했어요. state 디렉터리의 권한을 확인하세요"))
        return dict(DEFAULTS)
    out, wrong = dict(DEFAULTS), []
    for k in DEFAULTS:
        if k in data:
            good, why = _check_item(k, data[k])
            if why:
                wrong.append(f"{LABELS[k]}={data[k]!r} ({why})")
            else:
                out[k] = good
    if out["red_pct"] > out["warn_pct"] - 5:
        wrong.append(f"빨간선 {out['red_pct']}%가 알림선 {out['warn_pct']}%보다 5% 낮지 않아요")
        out["warn_pct"], out["red_pct"] = DEFAULTS["warn_pct"], DEFAULTS["red_pct"]
    if wrong and log is not None:
        log.warn("배터리 설정 중 몇 항목이 잘못돼서 그 항목은 기본값을 써요", cat=LOG_CAT, step=p, raw="; ".join(wrong),
                 hint="대개 직접 수정한 경우예요. 설정 페이지에서 한 번 다시 저장하면 돼요")
    return out


def save_settings(state_dir, settings):
    """整份写回（先写临时文件再改名，写一半断电不会把旧的弄坏）。先校验，不合法抛 SettingsError；写不进去也抛。"""
    good, errors = validate_settings(settings, DEFAULTS)
    if errors:
        raise SettingsError("; ".join(errors))
    if not state_dir:
        raise SettingsError("이 덕에는 state 디렉터리가 설정돼 있지 않아서 저장할 수 없어요")
    os.makedirs(state_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".battery-settings-", dir=state_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dict(good, v=SETTINGS_VERSION), f, ensure_ascii=False, indent=1)
        os.replace(tmp, settings_path(state_dir))
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise SettingsError(f"저장하지 못했어요: {type(e).__name__}: {e}") from None
    return good


def settings_changes(old, new):
    """给日志看的一句：「红线 15% → 20%；读数校准 +0.00 → +0.12 V」。没变回空串。"""
    unit = {"warn_pct": "%", "red_pct": "%", "load_floor_v": " V", "cal_offset_v": " V"}
    parts = []
    for k in DEFAULTS:
        a, b = old.get(k), new.get(k)
        if a != b:
            fa = PRESETS.get(a, a) if k == "preset" else (f"{a:+.2f}" if k == "cal_offset_v" else a)
            fb = PRESETS.get(b, b) if k == "preset" else (f"{b:+.2f}" if k == "cal_offset_v" else b)
            parts.append(f"{LABELS[k]} {fa}{unit.get(k, '')} → {fb}{unit.get(k, '')}")
    return "; ".join(parts)


# ---------------- 估算器 ----------------

class _Latch:
    """持续 on_s 秒才亮、持续 off_s 秒才收的开关。"""

    def __init__(self, on_s, off_s):
        self.on_s, self.off_s = on_s, off_s
        self.on = False
        self._since = None

    def step(self, now, cond_on, cond_off):
        """回 "on" / "off"（这一拍刚变的）或 None。"""
        if not self.on:
            if cond_on:
                self._since = now if self._since is None else self._since
                if now - self._since >= self.on_s:
                    self.on, self._since = True, None
                    return "on"
            else:
                self._since = None
        else:
            if cond_off:
                self._since = now if self._since is None else self._since
                if now - self._since >= self.off_s:
                    self.on, self._since = False, None
                    return "off"
            else:
                self._since = None
        return None

    def reset(self):
        self.on, self._since = False, None


def _ev(level, msg, hint=None, raw=None, ctx=None, step=None):
    return {"level": level, "msg": msg, "hint": hint, "raw": raw, "ctx": ctx, "step": step}


class Estimator:
    """一只鸭子一个。由一个单独的 1 Hz 循环喂（不在 summarize 里喂：那里每个页面每秒跑 10 次，审查 B-R7），
    summarize 只调 view()。feed() 按样本的 key（busStatus 的采样时间）去重，同一份数据喂几遍都只算一次。"""

    def __init__(self, settings=None):
        self.settings = dict(DEFAULTS)
        if settings:
            self.set_settings(settings)
        self._ref_pct = None        # 重新起步前最后显示的电量（只在内存里）：判「换了电池或充过电」
        self._reset(None)

    # ---- 状态 ----

    def _reset(self, now):
        self.samples = deque()      # (t, 原始读数 V, cls)；原始 = 没加校准，校准在用的时候加，改设置马上生效
        self.calm = deque()         # (t, 最近 30 秒中位, 主要的 cls)
        self.started_at = None
        self.last_valid_t = None
        self.last_feed_t = None
        self.last_key = None
        self.run_start = None
        self.run_last_t = None
        self.shown = None
        self.mode = "no_data"
        self.est = None             # (pct 浮点, 依据的 V（已校准）, 依据：calm / load, cls, 依据的时间)
        self.spread = None
        self.started_logged = False
        self.warn = _Latch(WARN_HOLD_S, WARN_HOLD_S)
        self.red = _Latch(WARN_HOLD_S, WARN_HOLD_S)
        self.low = _Latch(LOW_HOLD_S, LOW_CLEAR_HOLD_S)
        self.low_min = None
        self.glitch_at = None
        self.n_used = 0
        self.source = None

    def set_settings(self, settings):
        good, errors = validate_settings(settings, DEFAULTS)
        if errors:
            raise SettingsError("; ".join(errors))
        self.settings = good

    @property
    def off(self):
        return self.settings["cal_offset_v"]

    # ---- 喂数据 ----

    def feed(self, now, volts=None, fresh=None, cls=None, key=None, source="robotd"):
        """每秒调一次。volts=None 或 key 跟上次一样 = 这一秒没有新数据（照样走计时：读不到 10 秒要重新起步）。
        回这一拍要记的日志事件（log_events 去记）。"""
        events = []
        new = volts is not None and (key is None or key != self.last_key)
        if new and key is None and self.last_feed_t is not None and now - self.last_feed_t < 0.5:
            new = False             # 没给 key 时按时间去重：同一秒喂两次只算一次
        if new:
            self.last_key, self.last_feed_t = key, now
            v, n, valid = trimmed(volts, fresh)
            self.n_used = n
            if v is not None:
                events += self._add(now, v, cls, valid, volts, source)
        if self.last_valid_t is not None and now - self.last_valid_t > GAP_S:
            if self.started_at is not None:
                events.append(_ev("warn", f"서보 15개 모두 전압을 {GAP_S:.0f}초 넘게 읽지 못했어요: 잔량을 다시 추정해요",
                                  hint="서보 전원이 끊겼거나 (배터리 분리, 교체) 버스가 끊겼어요. 읽기값이 돌아오면 먼저 30초 동안 ‘추정 중’으로 표시돼요",
                                  ctx={"last_pct": self.shown}))
                if self.shown is not None:
                    self._ref_pct = self.shown
            self._reset(now)
        events += self._evaluate(now)
        return events

    def _add(self, now, v, cls, valid, volts, source):
        events = []
        if self.started_at is None:
            self.started_at = now
        # 毛刺：这一秒比最近 60 秒中位低 0.5 V 以上（中位本身挡得住，这里只是记下来，带 15 颗原值）
        recent = [x for t, x, _ in self.samples if now - t <= 60]
        if len(recent) >= 10:
            med = _median(recent)
            if v < med - GLITCH_V and (self.glitch_at is None or now - self.glitch_at >= GLITCH_EVERY_S):
                self.glitch_at = now
                raw = [round(x, 2) if _num(x) else x for x in (volts or [])]
                # 文字固定、数放在原文里：Studio 日志 1 分钟内同一句只记一次
                events.append(_ev("warn", "전압 읽기값이 갑자기 1 V 넘게 떨어졌어요",
                                  hint="1~2초라면 잔량 추정에 영향이 없어요. 자주 생기면 배터리 커넥터와 버스를 확인하세요 (서보 15개의 원래 값을 보면 실제 전압 강하인지 잘못 읽은 것인지 구분할 수 있어요)",
                                  raw=f"이번 1초 {v:.2f} V, 최근 1분 중앙값 {med:.2f} V; 15개: {raw}",
                                  ctx={"cls": cls, "source": source}))
        self.samples.append((now, v, cls))
        self.last_valid_t = now
        self.source = source
        lo = min(valid, key=lambda x: x[1])
        hi = max(valid, key=lambda x: x[1])
        self.spread = {"min": lo[1], "min_i": lo[0], "max": hi[1], "max_i": hi[0], "n": len(valid)}
        # 轻松段：rest / light 连续；中间隔太久或者来了别的状态就断
        if cls in ("rest", "light"):
            if self.run_start is None or self.run_last_t is None or now - self.run_last_t > RUN_GAP_S:
                self.run_start = now
            self.run_last_t = now
            if now - self.run_start >= CALM_S:
                win = [(x, c) for t, x, c in self.samples if t >= now - CALM_S and t >= self.run_start]
                if len(win) >= CALM_S // 2:
                    nrest = sum(1 for _, c in win if c == "rest")
                    self.calm.append((now, _median([x for x, _ in win]), "rest" if nrest * 2 >= len(win) else "light"))
        else:
            self.run_start = self.run_last_t = None
        while self.samples and now - self.samples[0][0] > KEEP_S:
            self.samples.popleft()
        while self.calm and now - self.calm[0][0] > CALM_WINDOW_S:
            self.calm.popleft()
        return events

    # ---- 算 ----

    def _evaluate(self, now):
        events = []
        s = self.settings
        if self.started_at is None:
            self.mode, self.shown, self.est = "no_data", None, None
            return events
        bench = s["preset"] == "bench"
        warming = now - self.started_at < ESTIMATING_S
        while self.calm and now - self.calm[0][0] > CALM_WINDOW_S:
            self.calm.popleft()
        prev_mode = self.mode
        if bench:
            self.mode, self.shown, self.est = "bench", None, None
        elif warming:
            self.mode, self.shown, self.est = "estimating", None, None
        else:
            if self.calm:
                t, v, c = max(self.calm, key=lambda x: x[1])
                vv = v + self.off
                self.mode, self.est = "calm", (soc_from_pack(vv), vv, "calm", c, t)
            else:
                win = [x for t, x, _ in self.samples if now - t <= LOAD_ROUGH_S]
                if win:
                    vv = _median(win) + self.off
                    self.mode, self.est = "load_rough", (soc_from_pack(vv), vv, "load", None, now)
            if self.est is not None:
                pct = self.est[0]
                if self.shown is None or prev_mode != self.mode or abs(pct - self.shown) >= DEADBAND_PCT:
                    self.shown = int(round(pct))
                events += self._log_estimate(now)

        # 警告：起步的 30 秒里不判（B-R2）；台架电源不判百分比
        if warming:
            return events
        pct = self.shown
        w, r = s["warn_pct"], s["red_pct"]
        have = pct is not None and self.mode in ("calm", "load_rough")
        ch = self.warn.step(now, have and pct <= w, (not have) or pct >= w + HYST_PCT)
        if ch == "on":
            events.append(_ev("warn", f"잔량이 알림선 {w}%에 닿았어요: 지금 약 {pct}%",
                              hint="충전을 준비하세요. " + self._basis_short(), ctx=self._ctx()))
        elif ch == "off":
            events.append(_ev("info", f"잔량이 약 {pct}%로 돌아와서 알림을 내렸어요" if pct is not None else "잔량 알림을 내렸어요", ctx=self._ctx()))
        # 粗估（一直在走、没停下过）最多出黄条：负载电压查表偏低，红条只认轻松段的估算或负载线（避免狼来了）
        ch = self.red.step(now, have and self.mode == "calm" and pct <= r, (not have) or pct >= r + HYST_PCT)
        if ch == "on":
            events.append(_ev("error", f"잔량이 빨간선 {r}%에 닿았어요: 지금 약 {pct}%",
                              hint="충전할 때예요. " + WARN_ONLY, ctx=self._ctx()))
        elif ch == "off":
            events.append(_ev("info", f"잔량이 약 {pct}%로 돌아와서 빨간선 알림을 내렸어요" if pct is not None else "잔량 빨간선 알림을 내렸어요", ctx=self._ctx()))
        # 负载线：最近 10 秒中位（校准后）低于设定值，持续 30 秒
        m10 = self.volts_now(now)
        floor = s["load_floor_v"]
        if m10 is not None and m10 < floor:
            self.low_min = m10 if self.low_min is None else min(self.low_min, m10)
        ch = self.low.step(now, m10 is not None and m10 < floor, m10 is not None and m10 >= floor + LOW_CLEAR_V)
        if ch == "on":
            events.append(_ev("error", f"전압이 매우 낮아요: 최근 {LOW_HOLD_S}초 동안 계속 {floor:.1f} V 아래였어요 (최저 {self.low_min:.2f} V)",
                              hint="먼저 멈추고 앉힌 뒤 충전을 준비하세요. " + WARN_ONLY, ctx=self._ctx()))
        elif ch == "off":
            events.append(_ev("info", f"전압이 {m10:.2f} V로 돌아와서 부하 전압선 알림을 내렸어요", ctx=self._ctx()))
            self.low_min = None
        if not self.low.on and not (m10 is not None and m10 < floor):
            self.low_min = None
        return events

    def _log_estimate(self, now):
        """起步第一次出数记一条；重新起步（读不到电压 10 秒以上）以后第一次轻松段的估算比断之前高 10% 以上，
        记一条「换了电池或充过电」。连续读着的时候不判：从保持换到卸力，同一块电池也能高 20%（10-12 15:32 那场）。"""
        events = []
        pct, vv, kind, c, _ = self.est
        if not self.started_logged:
            self.started_logged = True
            events.append(_ev("info", f"잔량 추정 시작: {self._basis_short()} → 약 {int(round(pct))}%",
                              hint=f"조회표로 추정한 값이라 오차가 약 ±15%예요. 읽기값 보정 {self.off:+.2f} V", ctx=self._ctx()))
        ref = self._ref_pct
        if ref is not None and kind == "calm":
            if pct - ref >= JUMP_PCT:
                events.append(_ev("info", f"잔량 추정값이 전원이 끊기기 전보다 {pct - ref:.0f}% 높아졌어요: 배터리를 바꿨거나 충전했어요",
                                  hint=f"약 {ref:.0f}% → {pct:.0f}% ({self._basis_short()})", ctx=self._ctx()))
            self._ref_pct = None
        return events

    # ---- 读结果 ----

    def volts_now(self, now):
        """最近 10 秒中位（加了校准），给小字和负载线用。不足 5 个样本回 None。"""
        win = [x for t, x, _ in self.samples if now - t <= LOW_MED_S]
        return _median(win) + self.off if len(win) >= 5 else None

    def level(self):
        if self.red.on or self.low.on:
            return "error"
        return "warn" if self.warn.on else None

    def current_cls(self):
        return self.samples[-1][2] if self.samples else None

    def _basis_short(self):
        if self.est is None:
            return "아직 읽기값이 없어요"
        _, vv, kind, c, _ = self.est
        if kind == "calm":
            return f"{'토크 해제' if c == 'rest' else '서 있음 / 앉아 있음'} 상태 {vv:.2f} V"
        return f"걷는 중 {vv:.2f} V (부하 전압이라 낮게 나옴)"

    def _ctx(self):
        return {"mode": self.mode, "pct": self.shown, "cls": self.current_cls(), "source": self.source,
                "basis_v": round(self.est[1], 3) if self.est else None, "cal": self.off,
                "calm_points": len(self.calm), "samples": len(self.samples)}

    def view(self, now, rd=None, names=None, shutdown=None):
        """给页面的：电池格、详情弹窗、待办都从这里拿。rd：robotd health 的 battery（{volts, percent}）；
        names：15 颗的中文名（按 volts 的顺序）；shutdown：robotd 配置的 battery_empty_shutdown（onboard.read_battery_shutdown）。"""
        s = self.settings
        v10 = self.volts_now(now)
        cls = self.current_cls()
        rd = rd if isinstance(rd, dict) else {}
        rd_v = rd.get("volts") if _num(rd.get("volts")) else None
        rd_pct = rd.get("percent") if _num(rd.get("percent")) else (linear_pct(v10 - self.off) if v10 is not None else None)
        basis = None
        if self.est is not None:
            pct, vv, kind, c, t = self.est
            basis = {"kind": kind, "cls": c, "volts": round(vv, 2), "cell": round(vv / CELLS, 3),
                     "age_s": round(max(0.0, now - t)), "pct": round(pct, 1)}
        why = {
            "no_data": "전압을 읽을 수 없음",
            "estimating": "추정 중, 방금 읽기 시작함",
            "bench": "벤치 전원, 잔량 계산 안 함",
            "load_rough": "걷는 중, 부하 전압으로 대략 추정해서 낮게 나옴",
        }.get(self.mode)
        if self.mode == "calm":
            why = ("정지 상태" if cls == "rest" else "서 있음 / 앉아 있음" if cls == "light"
                   else "걷는 중, 멈췄을 때의 전압으로 추정" if cls == "heavy" else "멈췄을 때의 전압으로 추정")
        detail = self._detail(now, v10, cls, rd_v, rd_pct, names, shutdown)
        return {
            "pct": self.shown,
            "mode": self.mode,
            "level": self.level(),
            "warn": self.warn.on,
            "red": self.red.on,
            "low_volt": self.low.on,
            "volts": round(v10, 2) if v10 is not None else None,
            "cls": cls,
            "why": why,
            "basis": basis,
            "rd_volts": round(rd_v, 2) if rd_v is not None else None,
            "rd_pct": round(rd_pct) if rd_pct is not None else None,
            "spread": self._spread(names),
            "warn_pct": s["warn_pct"], "red_pct": s["red_pct"], "load_floor_v": s["load_floor_v"],
            "cal_offset_v": self.off, "preset": s["preset"], "source": self.source, "shutdown": shutdown,
            "estimating_left_s": (max(0, int(math.ceil(ESTIMATING_S - (now - self.started_at))))
                                  if self.mode == "estimating" else None),
            "detail": detail,
        }

    def _spread(self, names):
        sp = self.spread
        if not sp:
            return None
        nm = lambda i: names[i] if names and i < len(names) else f"{i + 1}번째"
        return {"min": round(sp["min"], 2), "min_name": nm(sp["min_i"]), "max": round(sp["max"], 2),
                "max_name": nm(sp["max_i"]), "n": sp["n"]}

    def _detail(self, now, v10, cls, rd_v, rd_pct, names, shutdown):
        """详情弹窗的几行字：这个数怎么来的（用户要能查）。"""
        s = self.settings
        lines = []
        cal = f"보정 {self.off:+.2f} V"
        if self.mode == "no_data":
            lines.append("서보 전압을 읽을 수 없어요: 서보에 전원이 없거나 (배터리 미연결?) 메인 프로그램이 실행 중이 아니에요")
        elif self.mode == "estimating":
            left = max(0, int(math.ceil(ESTIMATING_S - (now - self.started_at))))
            lines.append(f"방금 전압을 읽기 시작했어요. {left}초 뒤에 값이 나와요 (처음 {ESTIMATING_S}초의 읽기값은 걸음을 디딜 때 떨어진 값일 수 있어서 빼요)")
        elif self.mode == "bench":
            lines.append("설정에서 벤치 전원을 골랐어요: 전압만 표시하고 잔량 계산과 잔량 알림은 하지 않아요")
        elif self.est is not None:
            pct, vv, kind, c, t = self.est
            if kind == "calm":
                ago = int(now - t)
                when = "지금" if ago < 5 else f"{ago // 60}분 전" if ago >= 60 else f"{ago}초 전"
                lines.append(f"최근 5분 중 부하가 가장 적었던 때 ({CLS_CN.get(c, c)}, {when}): {vv:.2f} V"
                             f" (서보 15개 중 가장 높은 값과 낮은 값 3개씩 뺀 평균, {cal}) → 셀당 {vv / CELLS:.2f} V → 약 {pct:.0f}%")
                if c == "light":
                    lines.append("서 있거나 앉아 있을 때는 서보가 전기를 써서 토크 해제 때보다 전압이 조금 낮아요. 그래서 이 값은 조금 낮게 나와요. 토크 해제하고 30초 이상 가만히 두면 가장 정확해요")
            else:
                lines.append(f"최근 5분 동안 한 번도 멈추지 않았어요: 걸을 때의 전압 {vv:.2f} V ({cal})로 대략 약 {pct:.0f}%로 추정했어요. "
                             "걸으면 전압이 내려가서 낮게 나와요. 멈춰서 잠시 (30초) 서 있으면 서 있을 때의 전압으로 다시 추정해요")
            lines.append("2S 리튬 배터리 범용 조회표라 오차가 약 ±15%이고, 보정하지 않으면 보수적으로 (실제보다 낮게) 표시돼요")
        if v10 is not None and self.mode != "no_data":
            lines.append(f"현재: {v10:.2f} V ({CLS_CN.get(cls, '상태 알 수 없음')})")
        if self.mode in ("calm", "load_rough"):
            lines.append(f"알림선 {s['warn_pct']}% · 빨간선 {s['red_pct']}% · 전압이 {LOW_HOLD_S}초 연속으로 {s['load_floor_v']:.1f} V보다 낮아도 알려요"
                         " (모두 알림만 해요. 조회표의 30%는 예전 메인 프로그램 직선 계산의 30%보다 전압이 높아서 노란 막대가 예전보다 일찍 켜져요)")
        elif self.mode == "bench":
            lines.append(f"전압이 {LOW_HOLD_S}초 연속으로 {s['load_floor_v']:.1f} V보다 낮으면 알려요 (가변 전원이 전류 제한에 걸리거나 선이 너무 가늘면 떨어져요)")
        if rd_pct is not None and self.mode != "bench":
            src = f"{rd_v:.2f} V, " if rd_v is not None else ""
            lines.append(f"메인 프로그램 자체 계산: {rd_pct:.0f}% ({src}6.6–8.2 V 직선, 잔량이 적을 때 높게 나옴)")
        sp = self._spread(names)
        if sp and self.mode != "no_data":
            lines.append(f"서보 {sp['n']}개 전압: 최저 {sp['min']:.1f} V ({sp['min_name']}) · 최고 {sp['max']:.1f} V ({sp['max_name']})")
        if self.mode == "bench":
            return lines                # 台架电源：没有电池，不说充电、保养
        lines.append(stop_words({"source": self.source, "shutdown": shutdown}))
        lines.append(MAINTENANCE)
        return lines

    # ---- 校准 ----

    def calibrate(self, now, measured_v):
        """「我量了电池电压」：只在卸力静置满 30 秒时收（B-R11）。回 {ok, offset, confirm, reason}；
        offset 是新的读数校准（电池端 − 舵机读数），调用方确认后再存进设置。差超过 ±0.3 V 要用户再确认一次。"""
        if not _num(measured_v) or not 6.0 <= measured_v <= 9.0:
            return {"ok": False, "offset": None, "confirm": False, "reason": "측정한 전압은 6.0–9.0 V 사이여야 해요: 잘못 측정했거나 프로브를 반대로 댔는지 확인하세요"}
        win = [(x, c) for t, x, c in self.samples if now - t <= CALM_S]
        rest_long = (self.run_start is not None and now - self.run_start >= CALM_S
                     and len(win) >= CALM_S // 2 and all(c == "rest" for _, c in win))
        if not rest_long:
            return {"ok": False, "offset": None, "confirm": False,
                    "reason": f"먼저 토크 해제하고 {CALM_S}초 이상 가만히 둔 뒤 측정하세요 (가만히 있을 때 전압이 가장 안정적이에요)"}
        raw = _median([x for x, _ in win])
        off = round(measured_v - raw, 2)
        lo, hi = RANGES["cal_offset_v"]
        if not lo <= off <= hi:
            return {"ok": False, "offset": off, "confirm": False,
                    "reason": f"측정한 {measured_v:.2f} V와 서보 읽기값 {raw:.2f} V의 차이가 {off:+.2f} V로 ±{hi} V를 넘어요: 대개 잘못 측정한 경우예요 (HAT의 배터리 입력단에서 측정하세요)"}
        confirm = abs(off) > CAL_CONFIRM_V
        why = (f"서보 읽기값 {raw:.2f} V, 측정값 {measured_v:.2f} V, 차이 {off:+.2f} V"
               + (". 차이가 조금 커요. HAT의 배터리 입력단에서 측정한 게 맞나요?" if confirm else ""))
        return {"ok": True, "offset": off, "confirm": confirm, "reason": why, "servo_v": round(raw, 3)}


# ---------------- 给待办和日志 ----------------

def stop_words(view):
    """没电时会不会有人让它停：只警告（用户 10-18）。调舵机时主程序停着，就算配置里开了自动关机也不会管。"""
    if view.get("source") == "servo":
        return "서보를 조정하는 동안에는 메인 프로그램이 멈춰 있어서 배터리가 다 돼도 스스로 앉지 않아요. 다 쓰면 전원을 끄고 배터리를 빼세요"
    if view.get("shutdown") is True:
        return "메인 프로그램 설정에서 ‘배터리가 다 되면 자동으로 앉고 종료’가 켜져 있어요: 10초 평균이 6.6 V까지 떨어지면 앉고 종료해요"
    return WARN_ONLY


def todo_items(view):
    """估算结果 → 待办（最要紧的在前）。只警告：文案只给建议。"""
    if not isinstance(view, dict):
        return []
    items = []
    pct, floor = view.get("pct"), view.get("load_floor_v")
    if view.get("low_volt"):
        v = view.get("volts")
        vtxt = f": {v:.2f} V" if _num(v) else ""
        if view.get("preset") == "bench":
            items.append({"key": "battery_low_volt", "level": "error", "msg": f"전원 전압이 매우 낮아요{vtxt}",
                          "hint": f"{LOW_HOLD_S}초 연속으로 {floor:.1f} V보다 낮았어요. 가변 전원이 전류 제한에 걸렸는지, 선이 너무 가늘거나 길지 않은지 확인하세요"})
        else:
            items.append({"key": "battery_low_volt", "level": "error", "msg": f"전압이 매우 낮아요{vtxt}",
                          "hint": f"{LOW_HOLD_S}초 연속으로 {floor:.1f} V보다 낮았어요. 먼저 멈추고 앉힌 뒤 충전을 준비하세요. {stop_words(view)}"})
    rough = view.get("mode") == "load_rough"
    tail = " (걷는 중이라 부하 전압으로 대략 추정해서 낮게 나옴)" if rough else ""
    if view.get("red") and _num(pct):
        items.append({"key": "battery", "level": "error", "msg": f"잔량이 약 {pct}%밖에 안 남았어요",
                      "hint": f"충전할 때예요. {stop_words(view)}"})
    elif view.get("warn") and _num(pct):
        items.append({"key": "battery", "level": "warn", "msg": f"잔량 약 {pct}%{tail}",
                      "hint": "충전을 준비하세요. 전압을 조회표로 추정한 값이라 오차가 약 ±15%이고, 보정하지 않으면 낮게 나와요"})
    return items


def log_events(log, events):
    """feed() 回的事件写进 Studio 日志（分类「电池」）。log 为 None 时什么都不做。"""
    if log is None:
        return
    for e in events or ():
        log.write(e["msg"], cat=LOG_CAT, level=e["level"], step=e.get("step"), raw=e.get("raw"),
                  hint=e.get("hint"), ctx=e.get("ctx"))
