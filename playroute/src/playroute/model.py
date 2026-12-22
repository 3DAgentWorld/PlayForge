"""Local Qwen3.6-35B-A3B MoE model loader and router-only parameter utilities."""
from __future__ import annotations

import functools
import hashlib
import math
import re
import types
from pathlib import Path
from typing import Any

from .config import DEFAULT_ROUTER_PATTERN, PlayRouteConfig

MODEL_ID = "Qwen/Qwen3.6-35B-A3B"


def freeze_except_routers(model: Any, pattern: str = DEFAULT_ROUTER_PATTERN) -> list[str]:
    """Freeze all parameters except linear MoE router gate weights."""
    regex = re.compile(pattern)
    names: list[str] = []
    for name, param in model.named_parameters():
        trainable = bool(regex.search(name))
        param.requires_grad_(trainable)
        if trainable:
            if param.ndim != 2 or param.shape[0] < 2:
                raise ValueError(f"matched parameter is not a multi-expert router gate: {name}")
            names.append(name)
    if not names:
        raise ValueError(f"no MoE router parameters matched pattern {pattern!r}")
    return names


def router_snapshot(model: Any) -> dict[str, Any]:
    """Capture a CPU float-preserving copy of all trainable router weights."""
    return {
        name: param.detach().cpu().clone()
        for name, param in model.named_parameters()
        if param.requires_grad
    }


def restore_router_snapshot(model: Any, snapshot: dict[str, Any]) -> None:
    """Restore trainable router weights in-place from a snapshot and clear gradients."""
    import torch

    with torch.no_grad():
        for name, param in model.named_parameters():
            if param.requires_grad:
                param.copy_(snapshot[name].to(device=param.device, dtype=param.dtype))
                param.grad = None


def router_hash(model: Any) -> str:
    """Return a deterministic SHA-256 hash over all trainable router weights."""
    digest = hashlib.sha256()
    for name, param in model.named_parameters():
        if param.requires_grad:
            digest.update(name.encode())
            digest.update(str(tuple(param.shape)).encode())
            digest.update(param.detach().float().cpu().contiguous().numpy().tobytes())
    return digest.hexdigest()


def router_rel_l2(model: Any, ref_snapshot: dict[str, Any]) -> float:
    """Compute relative Euclidean drift ||phi - phi_0||_2 / ||phi_0||_2."""
    sq_diff = 0.0
    sq_ref = 0.0
    for name, param in model.named_parameters():
        if param.requires_grad:
            ref = ref_snapshot[name].float()
            diff = param.detach().float().cpu() - ref
            sq_diff += float((diff * diff).sum())
            sq_ref += float((ref * ref).sum())
    return math.sqrt(sq_diff) / max(math.sqrt(sq_ref), 1e-12)


def project_trust_region(model: Any, ref_snapshot: dict[str, Any], max_rel_l2: float) -> float:
    """Project router weights back onto the Euclidean trust region around phi_0."""
    import torch

    drift = router_rel_l2(model, ref_snapshot)
    if not math.isfinite(drift):
        raise ValueError("non-finite router drift before trust-region projection")
    if drift > max_rel_l2:
        alpha = max_rel_l2 / drift
        with torch.no_grad():
            for name, param in model.named_parameters():
                if param.requires_grad:
                    ref = ref_snapshot[name].to(param.device).float()
                    param.copy_((ref + alpha * (param.float() - ref)).to(param.dtype))
    actual = router_rel_l2(model, ref_snapshot)
    if not math.isfinite(actual):
        raise ValueError(f"non-finite router drift after trust-region projection: {actual}")
    return actual


def _fp32_router_forward(self: Any, hidden_states: Any) -> tuple[Any, Any, Any]:
    """Keep router linear gate weights in FP32 during forward and backward."""
    import torch.nn.functional as F

    original_dtype = hidden_states.dtype
    hidden_states = hidden_states.reshape(-1, self.hidden_dim)
    logits = F.linear(hidden_states.float(), self.weight)
    probabilities = logits.softmax(dim=-1)
    values, indices = probabilities.topk(self.top_k, dim=-1)
    values = values / values.sum(dim=-1, keepdim=True)
    if not getattr(self, "_playroute_fp32_routing_weights", False):
        values = values.to(original_dtype)
    return logits, values, indices


def promote_routers_to_fp32(
    model: Any,
    router_names: list[str],
    *,
    fp32_routing_weights: bool = False,
) -> None:
    """Promote Qwen3.5/3.6 MoE TopK router weights to FP32."""
    for name in router_names:
        module = model.get_submodule(name.removesuffix(".weight"))
        if module.__class__.__name__ != "Qwen3_5MoeTopKRouter":
            raise ValueError(
                f"FP32 router promotion expects Qwen3_5MoeTopKRouter, got {module.__class__.__name__}"
            )
        module.weight.data = module.weight.data.float()
        module._playroute_fp32_routing_weights = fp32_routing_weights
        module.forward = types.MethodType(_fp32_router_forward, module)


def enable_local_fla() -> None:
    """Enable installed flash-linear-attention kernels for Qwen3.5/3.6 MoE."""
    from fla.ops.gated_delta_rule import chunk_gated_delta_rule, fused_recurrent_gated_delta_rule
    from transformers.models.qwen3_5_moe import modeling_qwen3_5_moe as qwen_mod

    qwen_mod.torch_chunk_gated_delta_rule = chunk_gated_delta_rule
    qwen_mod.torch_recurrent_gated_delta_rule = fused_recurrent_gated_delta_rule


def _move_tensors(value: Any, device: Any, transfer: str) -> Any:
    import torch

    if isinstance(value, torch.Tensor):
        if transfer == "host" and value.device.type == "cuda" and value.device != device:
            return value.to("cpu", non_blocking=False).to(device, non_blocking=False)
        return value.to(device)
    if isinstance(value, tuple):
        return tuple(_move_tensors(x, device, transfer) for x in value)
    if isinstance(value, list):
        return [_move_tensors(x, device, transfer) for x in value]
    if isinstance(value, dict):
        return {k: _move_tensors(v, device, transfer) for k, v in value.items()}
    return value


def partition_qwen_layers(
    model: Any,
    devices: tuple[str, str],
    split: int | None = None,
    transfer: str = "host",
) -> dict[str, Any]:
    """Partition Qwen3.5/3.6 MoE layers across two CUDA devices while preserving autograd."""
    import torch

    cuda_devices = tuple(torch.device(d) for d in devices)
    if (
        len(cuda_devices) != 2
        or len(set(cuda_devices)) != 2
        or any(d.type != "cuda" or d.index is None for d in cuda_devices)
    ):
        raise ValueError("layer_devices must specify two distinct indexed CUDA devices, e.g. ('cuda:0', 'cuda:1')")
    if getattr(model.config, "model_type", "") != "qwen3_5_moe":
        raise ValueError("explicit two-GPU partitioning supports Qwen3.5/3.6 MoE models only")
    if transfer not in ("host", "peer"):
        raise ValueError("layer_transfer must be 'host' or 'peer'")

    language = model.model.language_model
    layers = language.layers
    split_idx = len(layers) // 2 if split is None else int(split)
    if not 0 < split_idx < len(layers):
        raise ValueError("layer_split must place decoder layers on both GPUs")

    first, last = cuda_devices
    model.model.visual.to(first)
    language.embed_tokens.to(first)
    language.rotary_emb.to(first)
    language.norm.to(first)
    model.lm_head.to(first)

    handles = []

    def attach(module: Any, target: Any) -> None:
        module.to(target)
        orig_forward = module.forward

        @functools.wraps(orig_forward)
        def forward_on_device(*args: Any, **kwargs: Any) -> Any:
            with torch.cuda.device(target):
                return orig_forward(*args, **kwargs)

        module.forward = forward_on_device

        def pre_hook(_module: Any, args: Any, kwargs: Any) -> tuple[Any, Any]:
            return _move_tensors(args, target, transfer), _move_tensors(kwargs, target, transfer)

        handles.append(module.register_forward_pre_hook(pre_hook, with_kwargs=True))

    for idx, layer in enumerate(layers):
        attach(layer, first if idx < split_idx else last)
    attach(language.norm, first)
    attach(model.lm_head, first)

    model._playroute_partition_handles = handles
    return {
        "devices": [str(d) for d in cuda_devices],
        "split": split_idx,
        "layers": len(layers),
        "transfer": transfer,
    }


class PlayRouteModel:
    """Loaded Qwen3.6-35B-A3B selector with frozen backbone and trainable FP32 MoE routers."""

    def __init__(
        self,
        model: Any,
        processor: Any,
        router_names: list[str],
        initial_snapshot: dict[str, Any],
        *,
        partition_info: dict[str, Any] | None = None,
    ) -> None:
        self.model = model
        self.processor = processor
        self.router_names = list(router_names)
        self.initial_snapshot = initial_snapshot
        self.initial_policy_hash = router_hash(model)
        self.partition_info = partition_info

    @classmethod
    def from_pretrained(cls, config: PlayRouteConfig) -> "PlayRouteModel":
        """Load a local Qwen3.6-35B-A3B checkpoint and configure router-only adaptation."""
        config.validate()
        if not config.model_path or not Path(config.model_path).is_dir():
            raise ValueError(
                f"model_path must point to a local Qwen3.6-35B-A3B directory, got: {config.model_path!r}"
            )
        if config.dtype not in ("float32", "bfloat16", "float16"):
            raise ValueError(f"unsupported dtype: {config.dtype}")

        import torch
        import transformers

        factory = getattr(transformers, "AutoModelForMultimodalLM", None)
        if factory is None:
            factory = getattr(transformers, "AutoModelForImageTextToText", None)
        if factory is None:
            raise RuntimeError("install a transformers version supporting Qwen3.6 multimodal MoE")

        processor = transformers.AutoProcessor.from_pretrained(
            config.model_path,
            local_files_only=True,
            trust_remote_code=False,
        )
        load_kwargs: dict[str, Any] = {}
        if config.experts_implementation:
            load_kwargs["experts_implementation"] = config.experts_implementation

        model = factory.from_pretrained(
            config.model_path,
            local_files_only=True,
            trust_remote_code=False,
            dtype=getattr(torch, config.dtype),
            device_map={"": "cpu" if config.layer_devices else config.device},
            **load_kwargs,
        )
        if getattr(model.config, "model_type", "") != "qwen3_5_moe":
            raise ValueError(
                f"expected Qwen3.5/3.6 multimodal MoE architecture (qwen3_5_moe), got {getattr(model.config, 'model_type', None)!r}"
            )

        router_names = freeze_except_routers(model, pattern=config.router_pattern)
        if config.fp32_routers:
            promote_routers_to_fp32(
                model,
                router_names,
                fp32_routing_weights=config.fp32_routing_weights,
            )

        partition_info = None
        if config.layer_devices is not None:
            partition_info = partition_qwen_layers(
                model,
                config.layer_devices,
                split=config.layer_split,
                transfer=config.layer_transfer,
            )

        if config.fast_linear_attention:
            enable_local_fla()

        if config.gradient_checkpointing:
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})

        model.eval()
        initial_snapshot = router_snapshot(model)
        return cls(
            model=model,
            processor=processor,
            router_names=router_names,
            initial_snapshot=initial_snapshot,
            partition_info=partition_info,
        )

    def policy_hash(self) -> str:
        """Return the current SHA-256 hash of trainable router weights."""
        return router_hash(self.model)

    def trainable_parameter_summary(self) -> dict[str, Any]:
        """Return counts of trainable router parameters versus total parameters."""
        total = sum(p.numel() for p in self.model.parameters())
        trainable = sum(p.numel() for p in self.model.parameters() if p.requires_grad)
        return {
            "router_tensors": len(self.router_names),
            "trainable_parameters": trainable,
            "total_parameters": total,
            "trainable_ratio": trainable / max(total, 1),
        }

    def reset_routers(self) -> str:
        """Restore router weights to phi_0 and verify the exact initial policy hash."""
        restore_router_snapshot(self.model, self.initial_snapshot)
        current = self.policy_hash()
        if current != self.initial_policy_hash:
            raise RuntimeError(f"router reset hash mismatch: {current} != {self.initial_policy_hash}")
        return current
