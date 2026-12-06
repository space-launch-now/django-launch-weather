"""Service functions. The host calls these from its own scheduler; no runner lives here.

Every function that writes takes `now` (UTC, aware) so tests need no clock. Each also takes an
optional `providers` list; by default the providers named in the PROVIDERS setting are built.

This module is the public facade. The code lives in `refresh`, `liftoff`, `tick`,
`backfill`, `reads`, `registry`, `results`, `queries` and `common`.
"""

from __future__ import annotations

from .backfill import backfill_launch, backfill_launches
from .liftoff import take_liftoff_snapshot
from .reads import best_snapshot, best_snapshots, cleanup_orphans
from .refresh import cadence_seconds, refresh_due_forecasts
from .registry import credit, load_providers
from .results import BackfillResult, RefreshResult, TickResult
from .spec import LaunchSpec, default_phase, spec_from_launch
from .tick import run_tick

__all__ = [
    "BackfillResult",
    "LaunchSpec",
    "RefreshResult",
    "TickResult",
    "backfill_launch",
    "backfill_launches",
    "best_snapshot",
    "best_snapshots",
    "cadence_seconds",
    "cleanup_orphans",
    "credit",
    "default_phase",
    "load_providers",
    "refresh_due_forecasts",
    "run_tick",
    "spec_from_launch",
    "take_liftoff_snapshot",
]
