"""Build card model dirs for the head120 models (2026-12-14).
Each new dir copies the card metadata of the model it replaces, swaps policy.onnx,
rewrites the onnx sha256 everywhere, and is named by sha256[:32] (card convention)."""
import hashlib, json, pathlib, shutil
import onnxruntime as ort, numpy as np

H = pathlib.Path(__file__).resolve().parent
F = H.parent
# skill -> (template dir with card metadata, Korean library name)
TEMPLATES = {
    "walk": (F / "sd_package_walk_getup3/models/0e38d18f69556a63b5bb9eaf3fe28f7f", "걷기 + 등에서 일어나기 (머리 120g, 12-14)"),
    "sitstand": (F / "sd_package/models/17cab8bf867bdee503a72cf0922bac4d", "앉기·서기 (머리 120g, 12-14)"),
    "ground_pick": (F / "sd_package/models/c16ef445453e1bad5977e82c8ce5c5ee", "줍기 (머리 120g, 12-14)"),
    "kick_left": (F / "sd_package/models/88ffaa501003990265f4e33fc7ac74f9", "왼발 차기 (머리 120g, 12-14)"),
    "kick_right": (F / "sd_package/models/4890443fbf7c91ed8ca0c0ce42457d09", "오른발 차기 (머리 120g, 12-14)"),
    "roulade": (F / "sd_package/models/5fe54e401526470c7109129a01c2c4ef", "앞구르기 (머리 120g, 12-14)"),
}
out = H / "sd_package/models"
if out.exists():
    shutil.rmtree(out)
out.mkdir(parents=True)
lines = []
for skill, (tpl, name) in TEMPLATES.items():
    onnx = H / "export" / f"{skill}.onnx"
    s = ort.InferenceSession(str(onnx))
    i, o = s.get_inputs()[0], s.get_outputs()[0]
    y = s.run(None, {i.name: np.zeros((1, 61), np.float32)})[0]
    assert i.shape[-1] == 61 and y.shape[-1] == 14 and np.isfinite(y).all(), skill
    old_sha = hashlib.sha256((tpl / "policy.onnx").read_bytes()).hexdigest()
    new_sha = hashlib.sha256(onnx.read_bytes()).hexdigest()
    d = out / new_sha[:32]
    shutil.copytree(tpl, d)
    shutil.copy2(onnx, d / "policy.onnx")
    for f in d.iterdir():
        if f.suffix in (".json", ".toml") and old_sha in f.read_text():
            f.write_text(f.read_text().replace(old_sha, new_sha))
    mi = d / "model-info.json"
    info = json.loads(mi.read_text()) if mi.exists() else {}
    info["name"] = name
    mi.write_text(json.dumps(info, ensure_ascii=False, indent=2))
    lines.append(f"{skill}\t{new_sha[:32]}\t{name}")
    print(skill, new_sha[:32], name)
(H / "sd_package/packages.txt").write_text("\n".join(lines) + "\n")
