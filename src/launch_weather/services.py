"""Service functions. The host calls these from its own scheduler; no runner lives here.

Every function that writes takes `now` (UTC, aware) so tests need no clock. Each also takes an
optional `providers` list; by default the providers named in the PROVIDERS setting are built.

This module is the public facade. The code lives in `refresh`, `liftoff`, `backfill`, `reads`,
`registry`, `results` and `common`.
"""

from __future__ import annotations

from .backfill import backfill_launch, backfill_launches
from .liftoff import run_tick, take_liftoff_snapshot
from .reads import best_snapshot, best_snapshots, cleanup_orphans
from .refresh import cadence_seconds, refresh_due_forecasts  # noqa: F401
from .registry import PROVIDER_CLASSES, credit, load_providers  # noqa: F401
from .results import BackfillResult, RefreshResult, TickResult
from .spec import LaunchSpec, default_phase, spec_from_launch

__all__ = [
    "BackfillResult",
    "LaunchSpec",
    "RefreshResult",
    "TickResult",
    "backfill_launch",
    "backfill_launches",
    "best_snapshot",
    "best_snapshots",
    "cleanup_orphans",
    "credit",
    "default_phase",
    "load_providers",
    "refresh_due_forecasts",
    "run_tick",
    "spec_from_launch",
    "take_liftoff_snapshot",
]
