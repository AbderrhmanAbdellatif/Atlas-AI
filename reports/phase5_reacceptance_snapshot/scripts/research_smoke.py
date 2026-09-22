"""Phase 4 smoke test: hypothesis → specification → validation → backtest → evaluation.

Runnable inside the container, against whatever ``DATABASE_URL`` points at.
What it proves:

1. the research tables exist and accept a complete cycle;
2. a deterministic research model needs no network, no key and no provider -
   Phase 4 works with no external LLM;
3. the proposed specification passes the validator and compiles to a Phase 3
   strategy, and the experiment's identity covers the rules;
4. malformed model output is **rejected** and recorded, not executed;
5. a stored specification replays to the same hash and the same signals;
6. every hypothesis transition is a new immutable version;
7. nothing in the research path can place an order.

The candles it uses are the synthetic ``smoketest`` series
``scripts/backtest_smoke.py`` seeds - clearly labelled, and never confused
with collected market data. This is a deployment check, not a research
result, and it is meant for a disposable stack.

    python scripts/research_smoke.py            # exit 0 on success
    python scripts/research_smoke.py --json     # machine-readable summary
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.backtest.config import BacktestConfig
from app.backtest.dataset import load_dataset
from app.backtest.engine import run_backtest
from app.config import get_settings
from app.database.models import OhlcvCandle
from app.database.session import session_scope
from app.research import repository
from app.research.hypothesis import ResearchPeriod
from app.research.model import DeterministicResearchModel, context_from_periods
from app.research.service import run_research_cycle, submit_specification
from app.strategies.compiler import compile_specification
from app.strategies.spec import StrategySpecification

EXCHANGE = "smoketest"
SYMBOL = "BTC/USDT"
TIMEFRAME = "1h"
START = datetime(2026, 1, 1, tzinfo=UTC)
NOW = START + timedelta(hours=21)

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)

PERIODS = (
    ResearchPeriod(role="development", start=START, end=START + timedelta(hours=12)),
    ResearchPeriod(
        role="validation", start=START + timedelta(hours=12), end=START + timedelta(hours=16)
    ),
    ResearchPeriod(
        role="test", start=START + timedelta(hours=16), end=START + timedelta(hours=20)
    ),
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print a JSON summary")
    arguments = parser.parse_args()

    settings = get_settings()
    checks: list[dict[str, object]] = []
    model = DeterministicResearchModel(fast=2, slow=4)
    context = context_from_periods(
        [SYMBOL], TIMEFRAME, PERIODS, observations={"bars": 20},
        question="Does a fast/slow mean crossing carry information?",
    )

    with session_scope(settings) as session:
        stored_candles = session.execute(
            select(OhlcvCandle).where(OhlcvCandle.exchange == EXCHANGE)
        ).scalars().all()
        checks.append(
            {
                "name": "candles-available",
                "passed": len(stored_candles) >= 20,
                "candles": len(stored_candles),
            }
        )

        run = run_research_cycle(
            session,
            model,
            context,
            exchange=EXCHANGE,
            config=CONFIG,
            split_role="development",
            now=NOW,
        )

        checks.append(
            {
                "name": "specification-accepted",
                "passed": run.proposal.accepted,
                "specification_hash": run.proposal.stored.specification_hash,
            }
        )
        checks.append(
            {
                "name": "cycle-evaluated",
                "passed": run.evaluation is not None,
                "verdict": run.evaluation.verdict.value if run.evaluation else None,
            }
        )

        versions = repository.hypothesis_versions(session, run.hypothesis.hypothesis_id)
        checks.append(
            {
                "name": "lifecycle-versioned",
                "passed": [version.status for version in versions]
                == ["draft", "validated", "tested"],
                "versions": [version.status for version in versions],
            }
        )

        # Malformed model output is refused and recorded, never executed.
        rejected = submit_specification(
            session,
            {"schema_version": "1.0", "name": "hostile", "entry": {"kind": "eval",
                                                                   "code": "1+1"}},
            run.hypothesis,
        )
        checks.append(
            {
                "name": "malformed-output-rejected",
                "passed": (not rejected.accepted) and rejected.stored.specification_hash == "",
                "issues": [issue.code.value for issue in rejected.report.issues][:3],
            }
        )

        # A stored specification replays to the same hash and the same signals.
        record = repository.latest_specification(
            session, run.proposal.stored.specification_id
        )
        replayed_ok = False
        if record is not None:
            rebuilt = StrategySpecification.from_canonical(dict(record.document))
            data = load_dataset(
                session, EXCHANGE, SYMBOL, TIMEFRAME,
                start=PERIODS[0].start, end=PERIODS[0].end, now=NOW,
            )
            first = run_backtest(data, compile_specification(rebuilt), CONFIG)
            second = run_backtest(data, compile_specification(rebuilt), CONFIG)
            replayed_ok = (
                rebuilt.specification_hash == record.specification_hash
                and first.decisions == second.decisions
                and first.orders == second.orders
            )
        checks.append({"name": "stored-specification-replays", "passed": replayed_ok})

        evaluation = repository.evaluations_of(session, run.hypothesis.hypothesis_id)[0]
        checks.append(
            {
                "name": "evaluation-reproducible",
                "passed": bool(
                    evaluation.experiment_id
                    and evaluation.config_hash
                    and evaluation.dataset_fingerprint
                    and evaluation.validator_version
                    and evaluation.compiler_version
                ),
                "experiment_id": evaluation.experiment_id,
            }
        )
        checks.append(
            {
                "name": "provenance-preserved",
                "passed": bool(
                    versions[0].provenance
                    and versions[0].provenance.get("provider") == model.provider
                    and versions[0].provenance.get("output_sha256")
                ),
            }
        )
        checks.append(
            {
                "name": "simulation-only",
                "passed": bool(evaluation.simulated) and settings.dry_run_only is True,
            }
        )

        summary = {
            "database": settings.safe_dump()["database_url"],
            "hypothesis_id": run.hypothesis.hypothesis_id,
            "specification_hash": run.proposal.stored.specification_hash,
            "verdict": run.evaluation.verdict.value if run.evaluation else None,
            "experiment_id": evaluation.experiment_id,
            "checks": checks,
            "passed": all(bool(check["passed"]) for check in checks),
        }

    if arguments.json:
        print(json.dumps(summary, indent=2))
    else:
        for check in checks:
            print(f"{'PASS' if check['passed'] else 'FAIL'}  {check['name']}")
        print(
            f"hypothesis {summary['hypothesis_id']} spec "
            f"{str(summary['specification_hash'])[:12]} verdict {summary['verdict']}"
        )
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
