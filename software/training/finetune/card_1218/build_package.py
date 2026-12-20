"""Build card model dirs for the 12-18 batch (light kicks), templated on the dirs they replace.
Each new dir copies the card metadata of the model it replaces, swaps policy.onnx,
rewrites the onnx sha256 everywhere, and is named by sha256[:32] (card convention)."""
import hashlib, json, pathlib, shutil
import onnxruntime as ort, numpy as np

H = pathlib.Path(__file__).resolve().parent
F = H.parent
# skill -> (template dir with card metadata, Korean library name)
TEMPLATES = {
    "kick_left": (F / "card_1217/sd_package/models/b46ad8c5331c69253639c8e4bdd442f7", "왼발 살짝 차기 (12-18)"),
    "kick_right": (F / "card_1217/sd_package/models/e096d8c1f4b918af11386d2f644489c9", "오른발 살짝 차기 (12-18)"),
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
    ex = d / "deployment-execution.json"   # keep walk smoothing off (12-16)
    if ex.exists():
        e = json.loads(ex.read_text()); e.update(head_lowpass=1.0, legs_lowpass=1.0)
        ex.write_text(json.dumps(e, indent=2) + "\n")
    mi = d / "model-info.json"
    info = json.loads(mi.read_text()) if mi.exists() else {}
    info["name"] = name
    mi.write_text(json.dumps(info, ensure_ascii=False, indent=2))
    lines.append(f"{skill}\t{new_sha[:32]}\t{name}")
    print(skill, new_sha[:32], name)
(H / "sd_package/packages.txt").write_text("\n".join(lines) + "\n")
