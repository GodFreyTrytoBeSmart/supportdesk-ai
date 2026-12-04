"""Evaluate final support actions on a disposable database."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.auth import AuthContext  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.intelligence import Intelligence  # noqa: E402
from app.models import ChatRequest  # noqa: E402
from app.service import SupportService  # noqa: E402


def evaluate(intelligence, *, uk=False):
    filename = "route_cases_uk.json" if uk else "route_cases.json"
    cases = json.loads((ROOT / "data" / filename).read_text())
    rows = []
    with TemporaryDirectory() as directory:
        db = Database(str(Path(directory) / "support.db"))
        db.initialize()
        service = SupportService(db, intelligence)
        for case in cases:
            context = AuthContext(user_id=None if case["persona"] == "guest" else "usr_" + case["persona"])
            start = perf_counter()
            answer = service.handle(ChatRequest(message=case["message"], event_id=uuid4()), context)
            actual = (answer.intent.value, answer.debug.selected_tool, answer.debug.routing_decision)
            expected = (case["intent"], case["tool"], case["route"])
            rows.append(
                {
                    **case,
                    "actual": actual,
                    "action_correct": actual[1:] == expected[1:],
                    "intent_correct": actual[0] == expected[0],
                    "case_status": answer.case_status,
                    "execution_result": answer.debug.execution_result,
                    "source": answer.debug.classification_source,
                    "fallback": answer.debug.fallback_reason,
                    "ms": round(1000 * (perf_counter() - start)),
                }
            )
    return {
        "cases": len(rows),
        "correct_actions": sum(r["action_correct"] for r in rows),
        "correct_intents": sum(r["intent_correct"] for r in rows),
        "sources": dict(Counter(r["source"] for r in rows)),
        "fallbacks": sum(r["fallback"] is not None for r in rows),
        "results": rows,
    }


def passed(report, *, require_model=False):
    return (
        report["correct_actions"] == report["cases"]
        and report["correct_intents"] == report["cases"]
        and (not require_model or (bool(report["sources"].get("llm")) and not report["fallbacks"]))
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configured-provider", action="store_true")
    parser.add_argument(
        "--probe", action="store_true", help="Check one live classification without opening the demo"
    )
    parser.add_argument("--uk", action="store_true", help="Evaluate Ukrainian support requests")
    args = parser.parse_args()
    settings = Settings.from_env() if args.configured_provider else Settings()
    if args.probe and not args.configured_provider:
        parser.error("--probe requires --configured-provider")
    if args.configured_provider and settings.llm_provider == "mock":
        parser.error("Configure a live provider before using --configured-provider.")
    model = Intelligence(settings)
    if args.probe:
        result = model.classify("Застосунок вилітає під час входу.")
        print(
            json.dumps(
                {
                    "model": settings.llm_model,
                    "source": result.source,
                    "intent": result.classification.intent.value,
                    "reason": result.fallback_reason,
                },
                ensure_ascii=False,
            )
        )
        return int(result.source != "llm")
    report = evaluate(model, uk=args.uk)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(not passed(report, require_model=args.configured_provider))


if __name__ == "__main__":
    raise SystemExit(main())
