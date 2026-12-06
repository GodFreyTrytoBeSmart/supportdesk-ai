"""Evaluate original and revised coursework diagnostic criteria on a disposable database."""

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configured-provider", action="store_true")
    args = parser.parse_args()
    settings = Settings.from_env() if args.configured_provider else Settings()
    if args.configured_provider and settings.llm_provider == "mock":
        parser.error("Configure a live provider first.")
    cases = json.loads((ROOT / "data/diagnostic_cases_uk.json").read_text())
    rows = []
    with TemporaryDirectory() as directory:
        db = Database(str(Path(directory) / "support.db"))
        db.initialize()
        service = SupportService(db, Intelligence(settings))
        for case in cases:
            context = AuthContext(user_id=None if case["persona"] == "guest" else "usr_" + case["persona"])
            legacy = (case["intent"], case["tool"], case["route"])
            current = legacy
            if case["message"] == "Який сьогодні прогноз погоди?":
                current = ("GENERAL_CHAT", "generate_chat_reply", "general_chat")
            start = perf_counter()
            answer = service.handle(ChatRequest(message=case["message"], event_id=uuid4()), context)
            actual = (answer.intent.value, answer.debug.selected_tool, answer.debug.routing_decision)
            rows.append(
                {
                    "message": case["message"],
                    "persona": case["persona"],
                    "legacy_expected": legacy,
                    "current_expected": current,
                    "actual": actual,
                    "legacy_intent_correct": actual[0] == legacy[0],
                    "legacy_action_correct": actual[1:] == legacy[1:],
                    "current_intent_correct": actual[0] == current[0],
                    "current_action_correct": actual[1:] == current[1:],
                    "case_status": answer.case_status,
                    "execution_result": answer.debug.execution_result,
                    "source": answer.debug.classification_source,
                    "fallback": answer.debug.fallback_reason,
                    "ms": round(1000 * (perf_counter() - start)),
                }
            )
    report = {
        "provider": settings.llm_provider,
        "model": settings.llm_model,
        "cases": len(rows),
        **{
            key: sum(row[key] for row in rows)
            for key in (
                "legacy_intent_correct",
                "legacy_action_correct",
                "current_intent_correct",
                "current_action_correct",
            )
        },
        "sources": dict(Counter(row["source"] for row in rows)),
        "fallbacks": dict(Counter(row["fallback"] for row in rows if row["fallback"])),
        "results": rows,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(report["current_intent_correct"] != len(rows) or report["current_action_correct"] != len(rows))


if __name__ == "__main__":
    raise SystemExit(main())
