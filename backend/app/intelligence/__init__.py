"""Shared route-assignment core (pure numpy): edge cost model and routing strategies A-F.

Used by the Phase 2B experiments (experiments/phase2b) and by the online routing service. No web framework, no file I/O.
"""

from .costs import BPR_ALPHA, BPR_BETA, EdgeCostModel
from .strategies import (AssignmentResult, ManyResult, Strategy, assign, assign_many, best_route_for_increment,
                         flatten_routes, route_cost)

__all__ = ["BPR_ALPHA", "BPR_BETA", "EdgeCostModel", "AssignmentResult", "ManyResult", "Strategy", "assign", "assign_many",
           "best_route_for_increment", "flatten_routes", "route_cost"]
