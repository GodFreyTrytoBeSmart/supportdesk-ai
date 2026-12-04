#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
if [[ ! -s .local/gemini.key && -z ${GEMINI_API_KEY:-} ]]; then
  echo "Потрібен GEMINI_API_KEY або ключ у .local/gemini.key" >&2
  exit 1
fi
export LLM_API_KEY="${GEMINI_API_KEY:-$(<.local/gemini.key)}"
unset GEMINI_API_KEY
export LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
export LLM_MODEL="${GEMINI_MODEL:-gemini-3.1-flash-lite}"
export LLM_PROVIDER=openai_compatible LLM_TIMEOUT_SECONDS=30 LLM_MAX_ATTEMPTS=1
python_bin="${VIRTUAL_ENV:+$VIRTUAL_ENV/bin/}python"
[[ ! -x .venv/bin/python ]] || python_bin=.venv/bin/python
case ${1:-check} in
  probe) exec "$python_bin" scripts/check_routes.py --configured-provider --probe ;;
  check) exec "$python_bin" scripts/check_routes.py --configured-provider --uk ;;
  demo)
    if [[ -z ${REVIEWER_API_KEY:-} && -s .local/reviewer.key ]]; then
      export REVIEWER_API_KEY="$(<.local/reviewer.key)"
    fi
    exec "$python_bin" scripts/run_demo.py ;;

  *) echo "Використання: $0 {probe|check|demo}" >&2; exit 2 ;;
esac
