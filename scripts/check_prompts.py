"""Test the configured model on synthetic questions with rules and article retrieval held fixed."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.intelligence import ROUTER_PROMPT, Intelligence, ModelFailure  # noqa: E402
from app.knowledge import KnowledgeBase  # noqa: E402


def main():
    settings = Settings.from_env()
    if settings.llm_provider == "mock":
        print("Configure LLM_PROVIDER and LLM_MODEL to check actual model responses.", file=sys.stderr)
        return 2
    model = Intelligence(settings)
    cases = json.loads((ROOT / "data" / "prompt_cases.json").read_text(encoding="utf-8"))
    rows = []
    for case in cases["classification"]:
        # Bypass the router's deterministic overrides to measure the prompt itself.
        try:
            payload = model._json_completion(ROUTER_PROMPT, case["question"])
            actual = payload.get("intent") if isinstance(payload, dict) else None
            error = None
        except ModelFailure as exc:
            actual, error = None, str(exc)
        rows.append(
            {"check": "intent", **case, "actual": actual, "ok": actual == case["intent"], "error": error}
        )

    knowledge = {lang: KnowledgeBase(language=lang) for lang in ("en", "uk")}
    for case in cases["evidence"]:
        kb = knowledge[case["language"]]
        candidates = [kb.get(article_id) for article_id in case["candidates"]]
        if any(article is None for article in candidates):
            raise ValueError(f"Unknown candidate in fixture: {case['question']}")
        _, selected, error = model.public_answer(case["question"], candidates)
        actual = [article.id for article in selected]
        rows.append(
            {
                "check": "evidence",
                **case,
                "actual": actual,
                "ok": error is None and set(actual) == set(case["expected"]),
                "error": error,
            }
        )
    print(
        json.dumps(
            {
                "model": settings.llm_model,
                "passed": sum(r["ok"] for r in rows),
                "cases": len(rows),
                "results": rows,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return int(not all(r["ok"] for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
