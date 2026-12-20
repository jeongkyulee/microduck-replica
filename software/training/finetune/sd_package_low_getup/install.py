"""Install the 12-13 low walk (active walk slot) and the side-roll get-up (library only) on the mounted SD card.
Run as root: sudo python3 install.py [/media/ation1/armbi_root]"""
import json, os, shutil, sys, uuid, pathlib
ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/media/ation1/armbi_root")
HERE = pathlib.Path(__file__).resolve().parent
LIB = ROOT / "var/lib/microduck-studio/models"
T = ROOT / "etc/robot/feetech-ft5/robotd.toml"
assert LIB.is_dir() and T.is_file(), "SD card not mounted?"
uid, gid = LIB.stat().st_uid, LIB.stat().st_gid
out = {}
for line in open(HERE / "packages.txt", encoding="utf-8"):
    key, nd, name = line.rstrip("\n").split("\t")
    src = HERE / "models" / nd
    man = json.loads((src / "deployment-runtime.json").read_text())
    sha = man["model_sha256"]
    ident = uuid.uuid4().hex
    stage = LIB / (".stage-" + ident); shutil.copytree(src, stage)
    files = sorted(p.name for p in src.iterdir())
    rec = {"id": ident, "name": name, "task": "Mjlab-VelStand-Rough-Backlash-MicroDuck", "slot": "walk", "sha256": sha, "files": files}
    (stage / ".studio-model.json").write_text(json.dumps(rec, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for p in [stage, *stage.iterdir()]:
        os.chown(p, uid, gid); os.chmod(p, 0o775 if p.is_dir() else 0o664)
    os.replace(stage, LIB / ident); out[key] = ident; print(key, "->", ident)
bk = T.with_name(T.name + ".before-low-walk")
if not bk.exists(): shutil.copy2(T, bk)
s = T.read_text()
import re
new, n = re.subn(r'^"walk" = "[^"]*"', f'"walk" = "/var/lib/microduck-studio/models/{out["walk_low"]}/policy.onnx"', s, count=1, flags=re.M)
assert n == 1, "walk line not found"
T.write_text(new); os.sync()
(HERE / "installed.json").write_text(json.dumps(out, indent=1))
print("walk slot ->", out["walk_low"], "| backup:", bk)
