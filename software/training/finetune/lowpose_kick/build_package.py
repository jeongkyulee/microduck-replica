"""Build card model dirs for the low-pose kicks (2026-12-16), templated on the head120 kick dirs.
Each new dir copies the card metadata of the model it replaces, swaps policy.onnx,
rewrites the onnx sha256 everywhere, and is named by sha256[:32] (card convention)."""
import hashlib, json, pathlib, shutil
import onnxruntime as ort, numpy as np

H = pathlib.Path(__file__).resolve().parent
F = H.parent
# skill -> (template dir with card metadata, Korean library name)
TEMPLATES = {
    "kick_left": (F / "head120/sd_package/models/229284544324241864a66ff2f0626f46", "왼발 차기 (낮은 자세, 약하게, 12-16)"),
    "kick_right": (F / "head120/sd_package/models/8cfe4857566f357eac164510c48e8a6b", "오른발 차기 (낮은 자세, 약하게, 12-16)"),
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
