"""手柄页的「动作」和「组合动作」：数据、校验、存取、展开成时间表。这里全是纯函数，不碰 robotd。

一个组合动作 = 名字 + 几步，一步接一步做（下一步等上一步做完）。每一步是下面几种之一，参数都夹到安全范围：

| 步               | 发给 robotd 的                                    | 出处（官方仓库 microduck/） |
|------------------|---------------------------------------------------|-----------------------------|
| nod   点头       | robot.head 通知，head_pitch 来回，25 Hz            | duck-ipc-proto lib.rs:533、2058-2065；robotd main.rs:3637-3640 |
| shake 摇头       | robot.head 通知，head_yaw 来回                      | 同上 |
| tilt  歪头       | robot.head 通知，head_roll 停一会儿再回正           | 同上 |
| mouth 张嘴       | robot.mouth 通知 {open}，停一会儿再合上             | lib.rs:589、2269-2275；main.rs:3648-3651 |
| chatter 说话     | robot.mouth 一张一合                               | 同上 |
| sound 叫一声     | robot.sound 请求 {tag}（有回话：没声音会拒绝）       | lib.rs:590-600、2094-2140；main.rs:4300-4319 |
| skill 官方技能   | robot.do 请求 {skill}（有回话）                     | lib.rs:579-581、2212-2239；main.rs:4219-4255 |
| skill + mouth    | 同上；技能做的同时按 mouth 时间窗发 robot.mouth（例：捡东西时下去张嘴、到底合上） | 2026-12-16 |
| wait  停一下     | 什么都不发                                         | — |

不放「走路」：组合动作里不带 robot.move。「按住才走」只靠摇杆保证，组合动作再按住也只是原地动作。
不放 sit_toggle：它会改变姿势（坐下 / 站起），用专门的「坐下」按钮。

头和嘴的几个事实（决定了结束时一定要「回正、合嘴」）：
- robot.head 的目标没有过期：最后一次发的值一直留着（robotd intents.rs:569-588 只给 twist 算年龄）；
  默认是全 0（intents.rs:271-274），所以「回正」= 发一次全 0。
- robot.mouth 不带时间戳：客户端死了嘴就一直张着（intents.rs:144-146 原话「a mouth left open by a dead client
  is exactly what the prototype does」），所以中途打断也要发一次 open=0。
- 头的指令进的是策略的观测，不直接写舵机（lib.rs:2053-2057；padd main.rs:170-174「the network itself decides how
  far the head actually goes」），所以动头的步要求「策略在跑」。嘴在官方版只在策略在跑时才动（robotd main.rs:3093-3099），
  我们鸭子上的 fork（R17）只要站好了（含保持、坐着）就动（fork robotd main.rs:3897-3909、4779-4787），实体手柄也是每拍都发嘴、
  不看模式和策略（fork padd:1351-1363）。第三轮（pad-vpad-plan §8 V10）改成按 fork：只动嘴的步（张嘴、说话）不要求策略在跑，
  软着时 robotd 自己不动嘴；结束照样合嘴。
- 幅度、快慢是推测，没上机：点头 0.5 rad、摇头 0.6 rad、歪头 0.4 rad，要上鸭子看着调。
"""
import json
import math
import os
import re
import tempfile

TICK_S = 0.04                 # 头、嘴的通知 25 Hz（padd 是 50 Hz：padd main.rs:150-151）
NOD_AMP, SHAKE_AMP, TILT_AMP = 0.5, 0.6, 0.4     # rad，推测，要上机核
NOD_PERIOD_S, SHAKE_PERIOD_S = 0.7, 0.8
CHATTER_PERIOD_S = 0.32
MAX_STEPS = 12
MAX_TOTAL_S = 20.0
MAX_USER_COMBOS = 20
NAME_MAX = 16
COMBO_FILE = "pad-combos.json"

# robot.sound 的 tag（lib.rs:2094-2113）。wheee 要一直按着发（hold），不做成一次性的按钮
SOUNDS = {
    "chirp": "꽥 (한 번 울기)",
    "greet": "인사",
    "inquire": "궁금해요",
    "coo": "구구 (애교)",
    "alarm": "크게 외치기",
    "peck": "작별 인사",
}

# robot.do 的技能名 → 中文。robotd 实际有哪些看 robot.policies 的 skills（lib.rs:2338-2346）；
# ground_pick、sit_toggle 不在 skills 里，看 sitstand / ground_pick 两个槽装没装（robotd main.rs:4136-4156）
SKILL_CN = {
    "ground_pick": "숙여 줍기",
    "roulade": "앞구르기",
    "kick_left": "왼발 차기",
    "kick_right": "오른발 차기",
    "roller_stand": "롤러 일어서기",
    "sit_toggle": "앉기 ↔ 일어서기",
}
# 技能做完要多久（组合动作里下一步等它）：robotd-params lib.rs:1311-1341 的默认 duration（踢 0.5 秒、滚 1 秒），
# 低头捡是相位动作、窗口 2.8 秒（原版训练配方说明）；不知道的按 2 秒等
SKILL_HOLD_S = {"kick_left": 0.8, "kick_right": 0.8, "roulade": 1.3, "ground_pick": 3.0}
SKILL_HOLD_DEFAULT_S = 2.0
NO_COMBO_SKILLS = {"sit_toggle"}
SKILL_RE = re.compile(r"^[a-z0-9_]{1,32}$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")

STEP_CN = {"nod": "끄덕이기", "shake": "고개 젓기", "tilt": "고개 기울이기", "mouth": "부리 벌리기", "chatter": "말하기 (부리 여닫기)",
           "sound": "소리 내기", "skill": "스킬", "wait": "잠깐 멈춤"}
# 要「策略在跑」才有效的步（见文件头）。张嘴、说话（只动嘴）按 fork 的规矩不要（三 V10）
NEEDS_POLICY = {"nod", "shake", "tilt", "skill"}


class Refused(Exception):
    """这个操作现在不能做。原因直接给页面看（pad.py、pad_drive.py 共用这一个）。"""


# ---------------- 内置的 ----------------

# 单个动作（页面上按住就做一遍，松开就停）
ACTIONS = [
    {"id": "nod", "name": "끄덕이기", "steps": [{"do": "nod", "times": 2}]},
    {"id": "shake", "name": "고개 젓기", "steps": [{"do": "shake", "times": 2}]},
    {"id": "tilt", "name": "고개 기울이기", "steps": [{"do": "tilt", "side": "right", "ms": 1200}]},
    {"id": "mouth", "name": "부리 벌리기", "steps": [{"do": "mouth", "open": 0.9, "ms": 900}]},
]
# 组合动作（先内置这几个；自己编的存 state 目录的 pad-combos.json，编辑界面下一轮做）
BUILTIN_COMBOS = [
    {"id": "hello", "name": "인사하기", "steps": [{"do": "sound", "tag": "greet"}, {"do": "nod", "times": 2},
                                              {"do": "mouth", "open": 0.8, "ms": 500}]},
    {"id": "happy", "name": "신나요", "steps": [{"do": "sound", "tag": "chirp"}, {"do": "chatter", "times": 3},
                                            {"do": "nod", "times": 1}]},
    {"id": "ask", "name": "궁금해요", "steps": [{"do": "sound", "tag": "inquire"}, {"do": "tilt", "side": "right", "ms": 1000}]},
    {"id": "no", "name": "싫어요", "steps": [{"do": "shake", "times": 3}, {"do": "sound", "tag": "coo"}]},
    {"id": "kicks", "name": "양발 한 번씩 차기", "steps": [{"do": "skill", "name": "kick_left"}, {"do": "wait", "ms": 600},
                                                 {"do": "skill", "name": "kick_right"}]},
    # 2026-12-16：줍기 정책은 부리를 안 움직여요(부리는 정책 밖 15번째 서보)。시뮬(head120 ground_pick, 주기 4 s)에서
    # 부리 끝 높이：0-0.6 s 내려감, 0.6-1.7 s 바닥 근처(최저 1.4-1.6 s), 1.7-2.6 s 올라옴 → 0.2 s에 열고 1.5 s에 닫아 물기。
    # 실기에서는 지연이 있을 수 있어요：보고 아래 "mouth" 시간창만 조정하세요。
    {"id": "pick_bite", "name": "줍기 (부리로 물기)", "steps": [{"do": "skill", "name": "ground_pick",
                                                          "mouth": [[0.2, 1.5, 0.9]]}]},
]


# ---------------- 校验 ----------------

def _num(v, lo, hi, default, what):
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise Refused(f"{what}은(는) 숫자여야 해요")
    return max(lo, min(hi, v))


def _clean_mouth_windows(raw, hold_s):
    """스킬 단계의 부리 시간창 [[시작 s, 끝 s, 크기], …] → 깨끗한 것（최대 4개, 시간은 그 기술의 대기 시간 안）。"""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 4:
        raise Refused("부리 시간창은 1~4개의 [시작초, 끝초, 크기] 목록이어야 해요")
    out = []
    for w in raw:
        if not isinstance(w, (list, tuple)) or len(w) != 3:
            raise Refused("부리 시간창은 [시작초, 끝초, 크기] 형태여야 해요")
        a = _num(w[0], 0.0, hold_s, 0.0, "부리 여는 시각")
        b = _num(w[1], 0.0, hold_s, hold_s, "부리 닫는 시각")
        if b - a < 0.1:
            raise Refused("부리를 여는 시간은 0.1초 이상이어야 해요")
        out.append([round(a, 2), round(b, 2), round(_num(w[2], 0.1, 1.0, 0.8, "부리 벌리는 크기"), 2)])
    return out


def clean_step(raw):
    """一步 → 干净的一步（不认识的字段丢掉、数夹到范围里）。不对就抛 Refused。"""
    if not isinstance(raw, dict):
        raise Refused("각 단계는 {\"do\": …} 형태의 객체여야 해요")
    do = raw.get("do")
    if do == "nod" or do == "shake":
        return {"do": do, "times": int(_num(raw.get("times"), 1, 4, 2, "횟수"))}
    if do == "tilt":
        side = raw.get("side", "right")
        if side not in ("left", "right"):
            raise Refused("고개 기울이기는 left / right만 가능해요")
        return {"do": "tilt", "side": side, "ms": int(_num(raw.get("ms"), 300, 2000, 1000, "고개 기울이기 시간"))}
    if do == "mouth":
        return {"do": "mouth", "open": round(_num(raw.get("open"), 0.1, 1.0, 0.8, "부리 벌리는 크기"), 2),
                "ms": int(_num(raw.get("ms"), 100, 2000, 600, "부리 벌리는 시간"))}
    if do == "chatter":
        return {"do": "chatter", "times": int(_num(raw.get("times"), 1, 6, 3, "횟수"))}
    if do == "sound":
        tag = raw.get("tag")
        if tag not in SOUNDS:
            raise Refused(f"알 수 없는 소리: {tag}(가능한 값: {', '.join(SOUNDS)})")
        return {"do": "sound", "tag": tag}
    if do == "skill":
        name = raw.get("name")
        if not isinstance(name, str) or not SKILL_RE.match(name):
            raise Refused("스킬 이름에는 영문 소문자, 숫자, 밑줄만 쓸 수 있어요")
        if name in NO_COMBO_SKILLS:
            raise Refused("앉기 / 일어서기는 자세를 바꾸므로 조합 동작에 넣을 수 없어요: ‘앉기’ 버튼을 쓰세요")
        out = {"do": "skill", "name": name}
        if raw.get("mouth") is not None:
            out["mouth"] = _clean_mouth_windows(raw["mouth"], SKILL_HOLD_S.get(name, SKILL_HOLD_DEFAULT_S))
        return out
    if do == "wait":
        return {"do": "wait", "ms": int(_num(raw.get("ms"), 0, 3000, 300, "멈춤 시간"))}
    raise Refused(f"알 수 없는 단계: {do}(가능한 값: {', '.join(STEP_CN)})")


def clean_combo(raw, builtin_ids=()):
    """页面要存的组合动作 → 干净的。名字、步数、总时长都有上限；id 不能跟内置的撞。"""
    if not isinstance(raw, dict):
        raise Refused("조합 동작은 객체여야 해요")
    cid = raw.get("id")
    if not isinstance(cid, str) or not ID_RE.match(cid):
        raise Refused("ID에는 영문 소문자, 숫자, - 와 _만 쓸 수 있어요(최대 24자)")
    if cid in builtin_ids:
        raise Refused(f"‘{cid}’은(는) 내장 동작이에요. 다른 ID를 쓰세요")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise Refused("이름을 입력하세요")
    name = name.strip()[:NAME_MAX]
    steps = raw.get("steps")
    if not isinstance(steps, list) or not steps:
        raise Refused("최소 한 단계가 있어야 해요")
    if len(steps) > MAX_STEPS:
        raise Refused(f"최대 {MAX_STEPS}단계까지 가능해요")
    clean = [clean_step(s) for s in steps]
    total = duration(clean)
    if total > MAX_TOTAL_S:
        raise Refused(f"너무 길어요: 약 {total:.0f}초, 최대 {MAX_TOTAL_S:.0f}초")
    return {"id": cid, "name": name, "steps": clean}


# ---------------- 展开成时间表 ----------------

def step_seconds(step):
    do = step["do"]
    if do == "nod":
        return step["times"] * NOD_PERIOD_S
    if do == "shake":
        return step["times"] * SHAKE_PERIOD_S
    if do in ("tilt", "mouth", "wait"):
        return step["ms"] / 1000
    if do == "chatter":
        return step["times"] * CHATTER_PERIOD_S
    if do == "sound":
        return 0.25            # 声音自己播；稍停一下再做下一步，听起来像是先叫后动
    if do == "skill":
        return SKILL_HOLD_S.get(step["name"], SKILL_HOLD_DEFAULT_S)
    return 0.0


def duration(steps):
    return sum(step_seconds(s) for s in steps)


def head_at(step, t):
    """这一步在第 t 秒头应该在哪：(neck_pitch, head_pitch, head_yaw, head_roll)；不管头的步返回 None。"""
    do = step["do"]
    if do == "nod":
        return (0.0, NOD_AMP * math.sin(2 * math.pi * t / NOD_PERIOD_S), 0.0, 0.0)
    if do == "shake":
        return (0.0, 0.0, SHAKE_AMP * math.sin(2 * math.pi * t / SHAKE_PERIOD_S), 0.0)
    if do == "tilt":
        total = step["ms"] / 1000
        ramp = min(0.25, total / 3)
        k = min(1.0, t / ramp) if t < total - ramp else max(0.0, (total - t) / ramp)
        return (0.0, 0.0, 0.0, (TILT_AMP if step["side"] == "right" else -TILT_AMP) * k)
    return None


def mouth_at(step, t):
    """这一步在第 t 秒嘴张多大（0..1）；不管嘴的步返回 None。"""
    do = step["do"]
    if do == "mouth":
        return step["open"] if t < step["ms"] / 1000 - TICK_S else 0.0
    if do == "chatter":
        return 0.85 if (t % CHATTER_PERIOD_S) < CHATTER_PERIOD_S / 2 else 0.05
    if do == "skill" and step.get("mouth"):
        return next((w[2] for w in step["mouth"] if w[0] <= t < w[1]), 0.0)
    return None


def needs_policy(steps):
    return any(s["do"] in NEEDS_POLICY for s in steps)


def describe(steps):
    """给页面看的一句话：点头 2 次 → 张嘴 → 叫一声（打招呼）"""
    out = []
    for s in steps:
        do = s["do"]
        if do in ("nod", "shake", "chatter"):
            out.append(f"{STEP_CN[do]} {s['times']}회")
        elif do == "tilt":
            out.append("고개 기울이기" + (" (오른쪽)" if s["side"] == "right" else " (왼쪽)"))
        elif do == "mouth":
            out.append("부리 벌리기")
        elif do == "sound":
            out.append(f"소리 내기 ({SOUNDS.get(s['tag'], s['tag'])})")
        elif do == "skill":
            out.append(SKILL_CN.get(s["name"], s["name"]) + (" (부리 열고 물기)" if s.get("mouth") else ""))
        elif do == "wait":
            out.append(f"{s['ms'] / 1000:g}초 멈춤")
    return " → ".join(out)


# ---------------- 存取（state 目录的 pad-combos.json） ----------------

def load_user_combos(state_dir, log=None):
    """读用户自己编的组合动作。文件坏了、某一条不对：跳过那条、记日志，不挡别的。"""
    if not state_dir:
        return []
    path = os.path.join(state_dir, COMBO_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        if log:
            log.warn("직접 만든 조합 동작을 읽을 수 없어 일단 쓰지 않아요", cat="手柄", step=path, raw=f"{type(e).__name__}: {e}",
                     hint="파일이 손상됐다면 삭제하고 다시 만드세요")
        return []
    builtin = {c["id"] for c in BUILTIN_COMBOS + ACTIONS}
    out = []
    for raw in (data.get("combos") if isinstance(data, dict) else None) or []:
        try:
            out.append(clean_combo(raw, builtin))
        except Refused as e:
            if log:
                log.warn("잘못된 조합 동작 하나를 건너뜀", cat="手柄", step=path, raw=f"{raw!r:.200}: {e}")
    return out[:MAX_USER_COMBOS]


def save_user_combos(state_dir, combos):
    """整份写回（先写临时文件再改名，写一半断电不会把旧的弄坏）。"""
    if not state_dir:
        raise Refused("이 덕에는 state 폴더가 설정되어 있지 않아 저장할 수 없어요")
    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(state_dir, COMBO_FILE)
    fd, tmp = tempfile.mkstemp(prefix=".pad-combos-", dir=state_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "combos": combos}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise Refused(f"저장하지 못했어요: {type(e).__name__}: {e}") from None
    return path
