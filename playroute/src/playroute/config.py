"""Configuration defaults for PlayRoute."""
from __future__ import annotations

from dataclasses import dataclass

VALID_VIEWS = ("overview", "detail", "transition")
DEFAULT_ROUTER_PATTERN = r"(?:^|\.)layers\.\d+\.mlp\.gate\.weight$"


@dataclass(frozen=True)
class PlayRouteConfig:
    """Hyperparameters and runtime settings for PlayRoute.

    All defaults match the paper specification:
    - Backbone: local Qwen3.6-35B-A3B with FP32 MoE router gates
    - Prescreening: M=24, 320x176 8x8 block-max diff, 32x18 RGB thumbnails (gamma=5.0)
    - Selection: pool-mean centered marginal-gain dynamic stopping
      (lambda=0.45, kappa=0.97, tau=0.55, k_min=1, k_max=6, agent cap 8)
    - Adaptation: warmup W=3, |Q|<=4, m=1.0, beta=2.0, omega=0.35, eta=0.50,
      lr=5e-5, grad clip=1.0, trust-region radius rho=0.010
    """

    # Model loading
    model_path: str = ""
    device: str = "cuda:0"
    layer_devices: tuple[str, str] | None = None
    layer_split: int | None = None
    layer_transfer: str = "host"
    dtype: str = "bfloat16"
    fp32_routers: bool = True
    fp32_routing_weights: bool = False
    experts_implementation: str | None = None
    fast_linear_attention: bool = False
    gradient_checkpointing: bool = True
    router_pattern: str = DEFAULT_ROUTER_PATTERN

    # Candidate prescreening & scoring
    candidate_limit: int = 24
    sim_decay: float = 5.0
    novelty_weight: float = 0.25
    single_pixels: int = 204_800
    pair_pixels: int = 131_072
    single_batch_size: int = 8
    pair_batch_size: int = 4

    # Redundancy suppression, dynamic stopping & delivery
    k_min: int = 1
    k_max: int = 6
    max_agent_frames: int = 8
    mmr_lambda: float = 0.45
    dup_sim_threshold: float = 0.97
    stop_threshold: float = 0.55
    overview_relevance_weight: float = 0.65
    overview_change_weight: float = 0.35
    companion_change_floor: float = 0.015

    # Within-task calibrated router adaptation
    warmup_min: int = 3
    max_batch_queries: int = 4
    max_pos_per_query: int = 2
    max_neg_per_query: int = 2
    max_merged_pos_per_query: int = 2
    margin: float = 1.0
    temperature: float = 2.0
    calibration_weight: float = 0.35
    tether_weight: float = 0.50
    learning_rate: float = 5e-5
    max_grad_norm: float = 1.0
    trust_region_radius: float = 0.010
    seed: int = 42

    # Video decoding
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    dense_fps: float = 4.0
    max_dense_frames: int = 240
    time_tolerance: float = 1e-4

    def validate(self) -> None:
        if self.candidate_limit < 2:
            raise ValueError("candidate_limit must be at least 2")
        if self.k_min < 1 or self.k_max < self.k_min or self.max_agent_frames < self.k_max:
            raise ValueError("invalid frame bounds: require 1 <= k_min <= k_max <= max_agent_frames")
        if not 0.0 <= self.calibration_weight <= 1.0:
            raise ValueError("calibration_weight must be in [0, 1]")
        if self.temperature <= 0.0:
            raise ValueError("temperature must be positive")
        if self.warmup_min < 1 or self.max_batch_queries < 1:
            raise ValueError("warmup_min and max_batch_queries must be >= 1")
        if self.max_pos_per_query < 1 or self.max_neg_per_query < 1:
            raise ValueError("max_pos_per_query and max_neg_per_query must be >= 1")
        if self.max_merged_pos_per_query < self.max_pos_per_query:
            raise ValueError("max_merged_pos_per_query must be >= max_pos_per_query")
        if self.dense_fps <= 0.0 or self.max_dense_frames < 2:
            raise ValueError("dense_fps must be positive and max_dense_frames must be >= 2")
        if self.learning_rate <= 0.0 or self.max_grad_norm <= 0.0 or self.trust_region_radius <= 0.0:
            raise ValueError("learning_rate, max_grad_norm, and trust_region_radius must be positive")
        if self.tether_weight < 0.0:
            raise ValueError("tether_weight must be non-negative")
