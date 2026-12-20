"""模型归档边界与无硬件预检；不写 robotd 配置、不接触总线。

这里只识别导出合同的基础身份。观测映射、滤波、任务适配和 ONNX 图的
完整兼容性由安装在本机的 robotd validate-policy 决定，不能用解包成功代替。
"""
from __future__ import annotations

import hashlib
import gzip
import json
import math
import os
import stat
import subprocess
import tarfile
import tempfile
import unicodedata
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path, PurePosixPath


MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_EXPANDED_BYTES = 256 * 1024 * 1024
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FILES = 64
PREFLIGHT_TIMEOUT = 45

REQUIRED = frozenset(("policy.onnx", "manifest.json", "deployment-contract.json"))
OPTIONAL = frozenset(("deployment-execution.json", "deployment-runtime.json", "model-info.json"))
JOINT_NAMES = (
    "left_hip_yaw", "left_hip_roll", "left_hip_pitch", "left_knee", "left_ankle",
    "neck_pitch", "head_pitch", "head_yaw", "head_roll", "right_hip_yaw",
    "right_hip_roll", "right_hip_pitch", "right_knee", "right_ankle",
)
BAM_SHA256 = "ef2d51adfb1cc0831b9b02ca19aa9176fceecdf725148d084378d7d9a64afceb"


class PackageError(ValueError):
    """可直接显示给导入用户的中文错误。"""


def _safe_name(raw: str, directory: bool) -> PurePosixPath:
    if not raw or "\\" in raw or ":" in raw or raw.startswith("/") or "\x00" in raw:
        raise PackageError(f"압축 파일에 안전하지 않은 경로가 있어요: {raw!r}")
    name = raw[:-1] if directory and raw.endswith("/") else raw
    if any(part in ("", ".", "..") for part in name.split("/")):
        raise PackageError(f"압축 파일에 규격에 맞지 않는 경로가 있어요: {raw!r}")
    if any(ord(c) < 32 for c in name):
        raise PackageError("압축 파일 경로에 제어 문자가 있어요")
    return PurePosixPath(name)


def _zip_entries(archive):
    for info in archive.infolist():
        if info.orig_filename != info.filename:
            raise PackageError("압축 파일 경로에 널 문자가 있어요")
        kind = stat.S_IFMT(info.external_attr >> 16)
        directory = info.is_dir()
        allowed = (0, stat.S_IFDIR) if directory else (0, stat.S_IFREG)
        if kind not in allowed:
            raise PackageError("압축 파일에 링크나 특수 장치 파일이 있어요")
        if info.flag_bits & 1:
            raise PackageError("암호화된 모델 압축 파일은 지원하지 않아요")
        yield info.filename, directory, info.file_size, lambda i=info: archive.open(i, "r")


def _tar_entries(archive):
    for info in archive:
        if (not info.isdir() and not info.isfile()) or info.issparse():
            raise PackageError("압축 파일에 링크, 희소 파일 또는 특수 장치 파일이 있어요")
        yield info.name, info.isdir(), info.size, lambda i=info: archive.extractfile(i)


class _TarStream:
    """tarfile 在返回成员前会整块读取 PAX/长文件名，先限制这类分配。"""
    def __init__(self, stream):
        self.stream = stream

    def read(self, size=-1):
        if size < 0 or size > 1024 * 1024:
            raise PackageError("아카이브 메타데이터가 너무 커서 안전하게 읽을 수 없어요")
        return self.stream.read(size)

    def tell(self):
        return self.stream.tell()

    def seek(self, offset, whence=0):
        position = offset if whence == 0 else self.tell() + offset
        # tar 的文件头、末尾填充不属于展开文件体积，但仍然有界。
        if whence not in (0, 1) or not 0 <= position <= MAX_EXPANDED_BYTES + MAX_FILES * 1024 + 10240:
            raise PackageError("아카이브를 풀었을 때 크기가 제한을 넘어요")
        return self.stream.seek(offset, whence)


@contextmanager
def _tar_archive(path):
    with gzip.open(path, "rb") as stream:
        with tarfile.open(fileobj=_TarStream(stream), mode="r:") as archive:
            yield archive


def _layout(entries):
    """先检查整个归档，再读取文件，避免忽略未知文件里的危险条目。"""
    files, directories, seen = [], [], set()
    total = 0
    for raw, directory, size, opener in entries:
        if len(seen) >= MAX_FILES:
            raise PackageError(f"압축 파일 안의 항목이 너무 많아요 (파일·디렉터리 항목 최대 {MAX_FILES}개)")
        path = _safe_name(raw, directory)
        key = unicodedata.normalize("NFC", str(path)).casefold()
        if key in seen:
            raise PackageError(f"압축 파일에 중복된 경로가 있어요: {path}")
        seen.add(key)
        if directory:
            directories.append(path)
            continue
        if size < 0 or size > MAX_FILE_BYTES:
            raise PackageError("모델 파일 하나가 128 MiB 제한을 넘어요")
        total += size
        if total > MAX_EXPANDED_BYTES:
            raise PackageError("압축을 풀었을 때 크기가 256 MiB 제한을 넘어요")
        files.append((path, size, opener))
    roots = [path.parent for path, _, _ in files if path.name == "policy.onnx"]
    if len(roots) > 1:
        raise PackageError("압축 파일에 모델이 여러 개 있어요. 한 번에 모델 디렉터리 하나만 가져오세요")
    if not roots:
        raise PackageError("모델 패키지에 policy.onnx가 없어요")
    root = roots[0]
    for path, _, _ in files:
        if path.parent != root or path.name not in REQUIRED | OPTIONAL:
            raise PackageError(f"모델 패키지에 지원하지 않는 파일이 있어요: {path}; 모델과 배포 계약만 묶고 학습 로그 같은 파일은 빼 주세요")
    if any(path != root and path not in root.parents for path in directories):
        raise PackageError("모델 패키지에 지원하지 않는 추가 디렉터리가 있어요")
    missing = REQUIRED - {path.name for path, _, _ in files}
    if missing:
        raise PackageError("모델 패키지에 없는 파일: " + ", ".join(sorted(missing)))
    return files


def _copy_file(opener, destination, size):
    if size == 0:
        raise PackageError(f"모델 파일이 비어 있어요: {destination.name}")
    count = 0
    with opener() as source, destination.open("xb") as target:
        while chunk := source.read(min(1024 * 1024, size - count + 1)):
            count += len(chunk)
            if count > size or count > MAX_FILE_BYTES:
                raise PackageError("아카이브 안 파일의 실제 크기가 선언된 크기와 다르거나 제한을 넘어요")
            target.write(chunk)
    if count != size:
        raise PackageError(f"아카이브 파일이 완전하지 않아요: {destination.name}")


def _json_object(path):
    # JSON 解析会为字符串、数组与字典再分配内存；不能沿用 ONNX 的单文件额度。
    if path.stat().st_size > MAX_JSON_BYTES:
        raise PackageError(f"{path.name} JSON 메타데이터가 8 MiB 제한을 넘어요")

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise PackageError(f"{path.name} JSON에 중복된 필드가 있어요: {key}")
            result[key] = value
        return result

    def finite_number(value):
        number = float(value)
        if not math.isfinite(number):
            raise PackageError(f"{path.name} JSON의 숫자는 유한한 값이어야 해요")
        return number

    def invalid_constant(value):
        raise PackageError(f"{path.name} JSON에 잘못된 숫자가 있어요: {value}")

    try:
        value = json.loads(path.read_bytes(), object_pairs_hook=pairs,
                           parse_float=finite_number, parse_constant=invalid_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise PackageError(f"{path.name} JSON이 올바르지 않아요: {exc}") from exc
    if not isinstance(value, dict):
        raise PackageError(f"{path.name} JSON은 객체여야 해요")
    return value


def _finite(value):
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def _contract_basics(contract):
    if (contract.get("schema") != "microduck-deployment-contract/v1"
            or contract.get("task_adapter") not in ("hd1910-v1", "hd1910-v2", "hd1910-official0151")
            or type(contract.get("input_dim")) is not int or contract["input_dim"] != 61
            or type(contract.get("output_dim")) is not int or contract["output_dim"] != 14
            or contract.get("obs_normalizer") != "baked_in_onnx"
            or not isinstance(contract.get("task"), str) or not contract["task"].strip()):
        raise PackageError("배포 계약은 HD1910용 v1 계약이어야 하고, 정규화된 61차원 관측과 14차원 동작을 포함해야 해요")
    model = contract.get("model")
    if not isinstance(model, dict) or not isinstance(model.get("joints"), list):
        raise PackageError("배포 계약에 model.joints 관절 Home이 없어요")
    joints = model["joints"]
    for name in JOINT_NAMES:
        rows = [row for row in joints if isinstance(row, dict) and row.get("name") == name]
        if len(rows) != 1 or not _finite(rows[0].get("home_rad")):
            raise PackageError(f"배포 계약의 관절 Home이 없거나 중복됐거나 올바르지 않아요: {name}")
    metadata = contract.get("onnx_metadata")
    if not isinstance(metadata, dict) or metadata.get("joint_names") != ",".join(JOINT_NAMES):
        raise PackageError("배포 계약의 ONNX 관절 순서가 메인 프로그램과 달라요")
    actuators = model.get("actuators")
    if not isinstance(actuators, list) or len(actuators) != 1 or not isinstance(actuators[0], dict):
        raise PackageError("배포 계약에 HD1910 BAM 구동 파라미터가 정확히 하나 있어야 하는데 없어요")
    actuator = actuators[0]
    parameter = actuator.get("parameter_file")
    p = actuator.get("kp_fw")
    if (not isinstance(parameter, dict) or parameter.get("sha256") != BAM_SHA256
            or not _finite(p) or not 1 <= p <= 32 or int(p) != p):
        raise PackageError("배포 계약의 HD1910 BAM 파라미터 검증값 또는 펌웨어 P 값이 올바르지 않아요")
    actions = contract.get("actions")
    if not isinstance(actions, dict) or not isinstance(actions.get("joint_pos"), dict):
        raise PackageError("배포 계약에 actions.joint_pos 동작 매핑이 없어요")
    observations = contract.get("observations")
    if not isinstance(observations, dict) or not isinstance(observations.get("terms"), dict):
        raise PackageError("배포 계약에 observations.terms 관측 매핑이 없어요")


def _recommended_slot(contract):
    task = contract["task"]
    if task in ("Mjlab-BallKick-Flat-MicroDuck", "Mjlab-BallKickLeft-Flat-Backlash-MicroDuck"):
        return contract.get("slot") if contract.get("slot") in ("kick_left", "kick_right") else None
    if task.startswith("Mjlab-Velocity-") or task in ("Mjlab-VelStand-Flat-MicroDuck", "Mjlab-VelStand-Rough-Backlash-MicroDuck"):
        return "walk"
    for prefix, slot in (("Mjlab-SitStand-", "sitstand"), ("Mjlab-StandUp-", "stand"),
                         ("Mjlab-GroundPick-", "ground_pick"), ("Mjlab-Roulade-", "roulade")):
        if task.startswith(prefix):
            return slot
    if task in ("Mjlab-RollerCrouch-Flat-Backlash-MicroDuck", "Mjlab-Spin-Flat-MicroDuck"):
        return "ground_pick"
    return None


def _metadata(directory, names):
    manifest = _json_object(directory / "manifest.json")
    contract = _json_object(directory / "deployment-contract.json")
    with (directory / "policy.onnx").open("rb") as policy:
        digest = hashlib.file_digest(policy, "sha256").hexdigest()
    if manifest.get("onnx_sha256") != digest:
        raise PackageError("ONNX SHA256이 manifest.json의 검증값과 달라요")
    if manifest.get("task") != contract.get("task"):
        raise PackageError("manifest.json과 배포 계약의 task가 서로 달라요")
    _contract_basics(contract)
    for name, schema in (("deployment-runtime.json", "microduck-runtime-commands/v1"),
                         ("deployment-execution.json", "microduck-runtime-execution/v1")):
        if name in names:
            value = _json_object(directory / name)
            if value.get("schema") != schema or value.get("model_sha256") != digest:
                raise PackageError(f"{name}의 형식 또는 모델 SHA256 검증값이 맞지 않아요")
    info = _json_object(directory / "model-info.json") if "model-info.json" in names else {}
    name = info.get("name") or manifest.get("name")
    return {"onnx": "policy.onnx", "sha256": digest, "task": contract["task"],
            "slot": _recommended_slot(contract), "name": name.strip() if isinstance(name, str) else None,
            "files": sorted(names)}


def extract_package(archive: Path, destination: Path) -> dict:
    """导入单个 ZIP/tar.gz/tgz 模型；成功才交付目录，拒绝覆盖已有内容。"""
    archive, destination = Path(archive), Path(destination)
    if destination.is_symlink() or (destination.exists() and
            (not destination.is_dir() or any(destination.iterdir()))):
        raise PackageError("가져올 대상은 새 디렉터리이거나 이미 있는 빈 디렉터리여야 해요")
    try:
        if archive.stat().st_size > MAX_ARCHIVE_BYTES:
            raise PackageError("모델 압축 파일이 64 MiB 제한을 넘어요")
        if archive.name.lower().endswith(".zip"):
            container = zipfile.ZipFile(archive, "r")
            reader = _zip_entries
        elif archive.name.lower().endswith((".tar.gz", ".tgz")):
            container = _tar_archive(archive)
            reader = _tar_entries
        else:
            raise PackageError("모델 압축 파일은 .zip, .tar.gz, .tgz만 지원해요")
        with container as contents:
            files = _layout(reader(contents))
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".model-import-", dir=destination.parent) as temporary:
                stage = Path(temporary) / "model"
                stage.mkdir()
                for path, size, opener in files:
                    _copy_file(opener, stage / path.name, size)
                metadata = _metadata(stage, {path.name for path, _, _ in files})
                if destination.exists():
                    destination.rmdir()
                os.replace(stage, destination)
                return metadata
    except PackageError:
        raise
    except (OSError, EOFError, ValueError, RuntimeError, NotImplementedError,
            zipfile.BadZipFile, tarfile.TarError, zlib.error) as exc:
        raise PackageError(f"모델 압축 파일을 읽거나 풀 수 없어요: {exc}") from exc


def validate_policy(path: Path, executable: str, *, env=None) -> dict:
    """运行 robotd 的离线图预检；继承进程环境或使用调用方提供的运行库环境。"""
    try:
        result = subprocess.run([executable, "validate-policy", str(path)],
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=PREFLIGHT_TIMEOUT, shell=False, env=env)
    except subprocess.TimeoutExpired as exc:
        raise PackageError("모델 실행기 사전 검사 시간이 초과됐어요. 모델 크기와 ONNX Runtime을 확인하세요") from exc
    except OSError as exc:
        raise PackageError(f"모델 실행기 사전 검사를 시작할 수 없어요: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or "실행기가 원인을 알려 주지 않았어요").strip()[:2000]
        raise PackageError(f"모델 실행기 사전 검사에 실패했어요: {detail}")
    try:
        def invalid_constant(value):
            raise ValueError(f"잘못된 JSON 숫자: {value}")
        data = json.loads(result.stdout, parse_constant=invalid_constant)
    except (ValueError, RecursionError) as exc:
        raise PackageError("모델 실행기 사전 검사가 올바르지 않은 JSON을 돌려줬어요") from exc
    if not isinstance(data, dict) or data.get("valid") is not True:
        raise PackageError("모델 실행기가 사전 검사 통과를 확인해 주지 않았어요 (valid가 true여야 해요)")
    return data
