"""PlayRoute: Within-Task Router Adaptation for Visual Evidence Selection in Coding Agents."""

from .adaptation import RouterAdaptationController, compute_calibrated_ranking_gradients
from .config import PlayRouteConfig, VALID_VIEWS
from .model import PlayRouteModel
from .prescreen import compute_visual_arrays, prescreen_candidates
from .scorer import PlayRouteScorer
from .selection import deliver_frames, select_candidate_indices
from .session import PlayRouteSession

__all__ = [
    "PlayRouteConfig",
    "PlayRouteModel",
    "PlayRouteScorer",
    "PlayRouteSession",
    "RouterAdaptationController",
    "VALID_VIEWS",
    "compute_calibrated_ranking_gradients",
    "compute_visual_arrays",
    "deliver_frames",
    "prescreen_candidates",
    "select_candidate_indices",
]
