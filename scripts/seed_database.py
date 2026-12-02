"""Load the configured research universe and benchmarks into the reference tables.

    python scripts/seed_database.py
    python scripts/seed_database.py --universe config/universe.yaml

Idempotent: re-running with an unchanged config makes no changes. Equities removed
from the config have their universe membership closed, not deleted.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from alphalens.config import get_settings, load_app_config, load_universe
from alphalens.database.engine import get_engine, session_scope
from alphalens.database.repositories.equities import sync_universe_config
from alphalens.logging_utils import configure_logging, get_logger


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--universe", type=Path, default=None, help="Path to universe YAML.")
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    log = get_logger("seed")

    universe = load_universe(args.universe)
    # Memberships start at the research start date. This is a static, today-selected
    # universe, so it is NOT a point-in-time membership history (survivorship bias).
    effective_start = load_app_config().ingestion.start_date

    with session_scope(get_engine()) as session:
        result = sync_universe_config(session, universe, effective_start)

    log.info(
        "universe seeded",
        extra={
            "universe": universe.name,
            "equities": len(universe.equities),
            "benchmarks": len(universe.benchmarks),
            "equities_upserted": result.equities_upserted,
            "members_added": result.members_added,
            "members_closed": result.members_closed,
        },
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
