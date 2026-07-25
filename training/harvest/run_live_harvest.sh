#!/usr/bin/env bash
# Interactive one-run wrapper for a consent-scoped live harvest.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
PYTHON="$REPO_ROOT/.venv/bin/python"

DATABASE=""
SESSION_IDS=()
QUEUE="$REPO_ROOT/training/harvest/work/label_queue.jsonl"
LABELS="$REPO_ROOT/training/harvest/work/corrected_labels.jsonl"
OUTPUT="$REPO_ROOT/training/data/harvested.jsonl"
AUDIT="$REPO_ROOT/training/data/harvested.audit.jsonl"
CONSENTS="$REPO_ROOT/training/harvest/consents.jsonl"
EXCLUSIONS="$REPO_ROOT/training/harvest/exclusions.jsonl"
MODEL="Qwen3.6-27B-UD-Q4_K_XL.gguf"
NER_URL="http://127.0.0.1:11235"
PRODUCTION_URL="http://127.0.0.1:11235"
SKIP_EDITOR=0

usage() {
  echo "Usage: $0 --database PATH --session-id ID [--session-id ID ...] [options]"
  echo
  echo "Options:"
  echo "  --queue PATH             Abstracted labeling queue"
  echo "  --labels PATH            Corrected-label JSONL"
  echo "  --output PATH            Published corpus JSONL"
  echo "  --audit PATH             Content-free audit JSONL"
  echo "  --consents PATH          Consent ledger"
  echo "  --exclusions PATH        Exclusion ledger"
  echo "  --model NAME             NER and production model"
  echo "  --ner-url URL            Loopback NER endpoint"
  echo "  --production-url URL     Loopback scale-zero production endpoint"
  echo "  --skip-editor            Use an already prepared label file"
}

while (($#)); do
  case "$1" in
    --database)
      DATABASE="${2:?missing value for --database}"
      shift 2
      ;;
    --session-id)
      SESSION_IDS+=("${2:?missing value for --session-id}")
      shift 2
      ;;
    --queue)
      QUEUE="${2:?missing value for --queue}"
      shift 2
      ;;
    --labels)
      LABELS="${2:?missing value for --labels}"
      shift 2
      ;;
    --output)
      OUTPUT="${2:?missing value for --output}"
      shift 2
      ;;
    --audit)
      AUDIT="${2:?missing value for --audit}"
      shift 2
      ;;
    --consents)
      CONSENTS="${2:?missing value for --consents}"
      shift 2
      ;;
    --exclusions)
      EXCLUSIONS="${2:?missing value for --exclusions}"
      shift 2
      ;;
    --model)
      MODEL="${2:?missing value for --model}"
      shift 2
      ;;
    --ner-url)
      NER_URL="${2:?missing value for --ner-url}"
      shift 2
      ;;
    --production-url)
      PRODUCTION_URL="${2:?missing value for --production-url}"
      shift 2
      ;;
    --skip-editor)
      SKIP_EDITOR=1
      shift
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$DATABASE" || ${#SESSION_IDS[@]} -eq 0 ]]; then
  usage >&2
  exit 2
fi
if [[ ! -x "$PYTHON" ]]; then
  echo "Python environment not found: $PYTHON" >&2
  exit 1
fi

DATABASE="$(realpath -m -- "$DATABASE")"
QUEUE="$(realpath -m -- "$QUEUE")"
LABELS="$(realpath -m -- "$LABELS")"
OUTPUT="$(realpath -m -- "$OUTPUT")"
AUDIT="$(realpath -m -- "$AUDIT")"
CONSENTS="$(realpath -m -- "$CONSENTS")"
EXCLUSIONS="$(realpath -m -- "$EXCLUSIONS")"
cd -- "$REPO_ROOT"

umask 077
mkdir -p "$(dirname -- "$QUEUE")" "$(dirname -- "$LABELS")" \
  "$(dirname -- "$OUTPUT")" "$(dirname -- "$AUDIT")"

COMMON=(--consents "$CONSENTS" --exclusions "$EXCLUSIONS")
SESSION_ARGS=()
for session_id in "${SESSION_IDS[@]}"; do
  "$PYTHON" -m training.harvest.cli "${COMMON[@]}" consent \
    --database "$DATABASE" --session-id "$session_id" --grant
  SESSION_ARGS+=(--session-id "$session_id")
done

"$PYTHON" -m training.harvest.cli "${COMMON[@]}" build-queue \
  --database "$DATABASE" \
  --output "$QUEUE" \
  "${SESSION_ARGS[@]}" \
  --ner-url "$NER_URL" \
  --ner-model "$MODEL"

if [[ ! -s "$QUEUE" ]]; then
  echo "No eligible examples were queued; nothing to harvest."
  exit 0
fi

if [[ ! -e "$LABELS" ]]; then
  install -m 600 /dev/null "$LABELS"
fi

if [[ "$SKIP_EDITOR" -eq 0 ]]; then
  if [[ ! -t 0 || ! -t 1 ]]; then
    echo "Interactive labeling requires a terminal; use --skip-editor with prepared labels." >&2
    exit 2
  fi
  read -r -a EDITOR_PARTS <<<"${EDITOR:-vi}"
  echo "Review the abstracted queue and author corrected labels."
  echo "Queue:  $QUEUE"
  echo "Labels: $LABELS"
  "${EDITOR_PARTS[@]}" "$LABELS" "$QUEUE"
fi

if [[ ! -s "$LABELS" ]]; then
  echo "Corrected-label file is empty: $LABELS" >&2
  exit 2
fi

# The CLI requires scale-zero confirmation. Establish it from the live server
# immediately before production evaluation instead of trusting stale state.
"$PYTHON" -m training.harvest.preflight \
  --url "$PRODUCTION_URL" \
  --model "$MODEL"

"$PYTHON" -m training.harvest.cli "${COMMON[@]}" harvest \
  --database "$DATABASE" \
  --labels "$LABELS" \
  --output "$OUTPUT" \
  --audit "$AUDIT" \
  "${SESSION_ARGS[@]}" \
  --ner-url "$NER_URL" \
  --ner-model "$MODEL" \
  --production-url "$PRODUCTION_URL" \
  --production-model "$MODEL" \
  --production-scale-zero-confirmed

echo "Harvest complete."
echo "Corpus: $OUTPUT"
echo "Audit:  $AUDIT"
