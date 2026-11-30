"""Exercise real local GGUF inference without a listening HTTP server.

The transport swaps only the HTTP server for llama-cli. Prompts, model
generation, JSON validation, business rules and SQLite are used as in the app.
Use local_ai.sh check to verify the deployed endpoint and its authentication.
"""

import json
import os
import subprocess
from pathlib import Path

import httpx
from check_routes import evaluate

from app.config import Settings
from app.intelligence import Intelligence


def complete(request):
    payload = json.loads(request.content)
    system, user = payload["messages"]
    process = subprocess.run(
        [
            os.getenv("LLAMA_CLI", "llama-cli"),
            "-m",
            os.environ["GGUF_MODEL"],
            "-cnv",
            "-st",
            "--no-display-prompt",
            "--simple-io",
            "--no-warmup",
            "-c",
            "2048",
            "-t",
            "4",
            "-n",
            str(payload["max_tokens"]),
            "--temp",
            str(payload["temperature"]),
            "-j",
            "{}",
            "-sys",
            system["content"],
            "-p",
            user["content"],
        ],
        check=True,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=90,
    )
    content = process.stdout.strip().removesuffix("[end of text]").strip()
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def main():
    with httpx.Client(transport=httpx.MockTransport(complete)) as client:
        settings = Settings(llm_provider="openai_compatible", llm_model="supportdesk-local")
        result = evaluate(Intelligence(settings, client=client))
    print(
        json.dumps(
            {
                "transport": "in-process HTTP adapter with real llama-cli generation; no server or token validation",
                "weights": Path(os.environ["GGUF_MODEL"]).name,
                **result,
            },
            indent=2,
        )
    )
    return int(not result["sources"].get("llm") or bool(result["fallbacks"]))


if __name__ == "__main__":
    raise SystemExit(main())
