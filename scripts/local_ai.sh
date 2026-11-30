#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
if [[ -f .env ]]; then source ./.env; fi
key_file=.local/llm.key
ensure_key() {
  umask 077
  mkdir -p .local
  if [[ ! -e "$1" ]]; then
    temp_key=$(mktemp .local/key.XXXXXX)
    trap 'rm -f "$temp_key"' EXIT
    python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$temp_key"
    ln "$temp_key" "$1" || test -s "$1"
    rm "$temp_key"
    trap - EXIT
  fi
  test -s "$1" || { echo "Empty local key file" >&2; exit 1; }
}

case ${1:-} in
  model)
    : "${GGUF_MODEL:?Set GGUF_MODEL to the model file}"
    ensure_key "$key_file"
    exec "${LLAMA_SERVER:-llama-server}" -m "$GGUF_MODEL" --alias supportdesk-local --host 127.0.0.1 --port 8081 --api-key-file "$key_file" -c 2048 -t 4
    ;;
  demo|check)
    test -s "$key_file" || { echo "Start the model first" >&2; exit 1; }
    export LLM_PROVIDER=openai_compatible LLM_BASE_URL=http://127.0.0.1:8081/v1
    export LLM_MODEL=supportdesk-local LLM_TIMEOUT_SECONDS=30 LLM_MAX_ATTEMPTS=1
    LLM_API_KEY=$(<"$key_file")
    export LLM_API_KEY
    if [[ $1 == check ]]; then exec python scripts/check_routes.py --configured-provider; fi
    if [[ -z ${REVIEWER_API_KEY:-} ]]; then
      ensure_key .local/reviewer.key
      REVIEWER_API_KEY=$(<.local/reviewer.key)
    fi
    export REVIEWER_API_KEY
    exec python scripts/run_demo.py
    ;;
  *) echo "Usage: $0 {model|check|demo}" >&2; exit 2 ;;
esac
