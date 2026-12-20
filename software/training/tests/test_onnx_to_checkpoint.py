"""scripts/onnx_to_checkpoint.py recovers an rsl_rl actor exactly from an export.py-style ONNX."""

import importlib.util
from pathlib import Path

import numpy as np
import onnx
import pytest
import torch
from onnx import TensorProto, helper, numpy_helper

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "onnx_to_checkpoint.py"
_spec = importlib.util.spec_from_file_location("onnx_to_checkpoint", _SCRIPT)
conv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(conv)

OBS, ACT, DIMS = 61, 14, (512, 256, 128)


def _export_like_onnx(path: Path, rng: np.random.Generator) -> dict[str, np.ndarray]:
    """Build the graph scripts/export.py produces: Sub(mean) -> Div(std+eps) -> MLP(ELU)."""
    w = {"obs_normalizer._mean": rng.normal(size=(1, OBS)).astype(np.float32)}
    std = rng.uniform(0.1, 2.0, size=(1, OBS)).astype(np.float32)
    w["div"] = std + np.float32(conv.NORMALIZER_EPS)
    sizes = (OBS, *DIMS, ACT)
    for k, (i, o) in enumerate(zip(sizes[:-1], sizes[1:])):
        w[f"mlp.{2 * k}.weight"] = rng.normal(size=(o, i)).astype(np.float32)
        w[f"mlp.{2 * k}.bias"] = rng.normal(size=(o,)).astype(np.float32)
    nodes = [helper.make_node("Sub", ["obs", "obs_normalizer._mean"], ["x0"]),
             helper.make_node("Div", ["x0", "div"], ["h0"])]
    for k in range(4):
        out = "actions" if k == 3 else f"g{k}"
        nodes.append(helper.make_node("Gemm", [f"h{k}", f"mlp.{2 * k}.weight", f"mlp.{2 * k}.bias"], [out], transB=1))
        if k < 3:
            nodes.append(helper.make_node("Elu", [out], [f"h{k + 1}"]))
    graph = helper.make_graph(
        nodes, "policy",
        [helper.make_tensor_value_info("obs", TensorProto.FLOAT, [1, OBS])],
        [helper.make_tensor_value_info("actions", TensorProto.FLOAT, [1, ACT])],
        [numpy_helper.from_array(v, name=k) for k, v in w.items()],
    )
    onnx.save(helper.make_model(graph), str(path))
    w["std"] = std
    return w


def test_actor_recovered_exactly(tmp_path):
    w = _export_like_onnx(tmp_path / "p.onnx", np.random.default_rng(0))
    sd = conv.actor_from_onnx(tmp_path / "p.onnx", init_std=0.25)
    np.testing.assert_allclose(sd["obs_normalizer._mean"].numpy(), w["obs_normalizer._mean"])
    np.testing.assert_allclose(sd["obs_normalizer._std"].numpy(), w["std"], atol=1e-6)
    np.testing.assert_allclose(sd["obs_normalizer._var"].numpy(), w["std"] ** 2, rtol=1e-5)
    for k in range(4):
        np.testing.assert_array_equal(sd[f"mlp.{2 * k}.weight"].numpy(), w[f"mlp.{2 * k}.weight"])
    assert sd["distribution.std_param"].shape == (ACT,)
    assert torch.allclose(sd["distribution.std_param"], torch.tensor(0.25))


def test_rejects_unexpected_graph(tmp_path):
    graph = helper.make_graph(
        [helper.make_node("Relu", ["obs"], ["actions"])], "g",
        [helper.make_tensor_value_info("obs", TensorProto.FLOAT, [1, OBS])],
        [helper.make_tensor_value_info("actions", TensorProto.FLOAT, [1, OBS])],
    )
    onnx.save(helper.make_model(graph), str(tmp_path / "bad.onnx"))
    with pytest.raises(ValueError, match="unexpected graph"):
        conv.actor_from_onnx(tmp_path / "bad.onnx", init_std=0.25)
