#!/usr/bin/env bash
# (Re)start the team's Claude panes in Herdr workspace w3 with Code Mode on and no MCP servers.
# Default is a dry run: print the herdr commands. --apply runs them.
#   (no flag)  restart idle, unfocused roster agents; brand-critic keeps its current agent.
#   --missing  start only roster names absent from the workspace (brand-critic included), each in a new pane,
#              and ensure a "studio" pane running the local page. ./herd runs "--apply --missing" (plan WP6).
# Each pane gets STUDIO_ROLE=<role> (decision D4: role identity from the pane env; an agent could change it
# until per-pane tokens exist) and Claude deny rules for authority commands (decision D2: mode, budget,
# Codex backup and approvals change only from the owner's CLI or the local page).
# Code Mode first start asks "Yes, turn on Code Mode"; answer_code_mode answers it once, never in a loop.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE="${HERD_WORKSPACE:-w3}"
HERDR="${HERDR_BIN:-herdr}"
PY="${STUDIO_PYTHON:-$ROOT/.venv/bin/python}"
ROLES=(studio-lead asset-editor copywriter script-generator director brand)
KEEP_AGENT="brand-critic"
KEEP_AGENT_MODEL="claude-sonnet-5-5"  # roles/brand-critic.md names no claude model; used when started missing
MODEL_RE='^claude-[a-z]+-[0-9]+-[0-9]+$'
READY_TIMEOUT_MS=60000
PROMPT_TIMEOUT_MS=15000
CODE_MODE_PROMPT="turn on Code Mode"
# UNVERIFIED: the key that confirms the Code Mode prompt. The first run logs the prompt screen (pane read) so
# the owner can check it; change only this variable.
CODE_MODE_CONFIRM_KEYS=(enter)
STUDIO_PANE="studio"
# Per-pane Claude permission deny rules (plan section 6, decision D2), passed with --settings so the owner's
# global settings stay untouched: owner-only commands (settings incl. mode/budget/Codex backup, approvals), the
# settings and control files, and the local page token (runs/studio/page.json).
DENY_RULES=(
  'Edit(config/**)' 'Write(config/**)' 'Edit(runs/studio/**)' 'Write(runs/studio/**)'
  'Read(runs/studio/page.json)' 'Bash(*page.json*)'
  'Bash(*studio config set*)' 'Bash(*studio mode*)' 'Bash(*studio approve*)' 'Bash(*studio deny*)'
  # pkgs 2-6: owner-only seal/passport/memory/rules/calibrate; signing keys, rejection memory and eval labels
  'Bash(*studio reject*)' 'Bash(*studio passport*)' 'Bash(*studio memory*)' 'Bash(*studio rules*)'
  'Bash(*studio calibrate*)' 'Read(~/.brand-studio/**)' 'Read(~/.brand-studio-eval/**)' 'Bash(*.brand-studio*)'
  'Bash(*studio demo*)'  # pkg 8: the demo runner is owner-only
  # "studio --root X <cmd>" slips past the rules above; the --root form of each owner-only command
  'Bash(*studio*--root*demo*)' 'Bash(*studio*--root*approve*)' 'Bash(*studio*--root*reject*)'
  'Bash(*studio*--root*passport*)' 'Bash(*studio*--root*memory*)' 'Bash(*studio*--root*rules*)'
  'Bash(*studio*--root*calibrate*)' 'Bash(*studio*--root*mode*)'
)
PANE_SETTINGS="$(jq -cn '{permissions: {deny: $ARGS.positional}}' --args "${DENY_RULES[@]}")"

APPLY=0
MISSING=0
for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    --missing) MISSING=1 ;;
    *) echo "usage: $0 [--apply] [--missing]" >&2; exit 2 ;;
  esac
done

model_from_file() {  # "Runs on: `claude`, Opus 5.5" -> claude-opus-5-5
  local line
  line="$(grep -m1 '^Team: .*Runs on: `claude`' "$ROOT/roles/$1.md")" || return 1
  sed -E 's/.*Runs on: `claude`, ([A-Za-z]+) ([0-9]+)\.([0-9]+).*/claude-\L\1\E-\2-\3/' <<<"$line"
}

model_for() {  # settings roles.<role>.model, then the role file, then (brand-critic only) KEEP_AGENT_MODEL
  local m
  m="$("$PY" -m studio config get "roles.$1.model" 2>/dev/null | tr -d '"[:space:]')" || m=""
  if [[ "$m" =~ $MODEL_RE ]]; then echo "$m"; return 0; fi
  m="$(model_from_file "$1")" || m=""
  if [[ -z "$m" && "$1" == "$KEEP_AGENT" ]]; then m="$KEEP_AGENT_MODEL"; fi
  [[ "$m" =~ $MODEL_RE ]] || { echo "# $1: no valid model in settings or roles/$1.md" >&2; return 1; }
  echo "$m"
}

AGENTS=""
refresh() { AGENTS="$("$HERDR" agent list)"; }
field() {  # field <role> <key>: value for the agent named <role> in the workspace
  jq -r --arg n "$1" --arg w "$WORKSPACE" --arg k "$2" \
    '.result.agents[] | select(.name == $n and .workspace_id == $w) | .[$k] | select(. != null)' <<<"$AGENTS"
}

show() { printf ' %q' "$@"; echo; }
run() { show "$@"; if (( APPLY )); then "$@"; fi; }

anchor_pane() {  # any pane in the workspace to split from
  local p
  p="$(jq -r --arg w "$WORKSPACE" 'first(.result.agents[] | select(.workspace_id == $w) | .pane_id) // empty' <<<"$AGENTS")"
  [[ -n "$p" ]] || p="$("$HERDR" pane list --workspace "$WORKSPACE" | jq -r 'first(.result.panes[]?.pane_id) // empty')"
  [[ -n "$p" ]] || { echo "# no pane in $WORKSPACE to split from; open the workspace first" >&2; return 1; }
  echo "$p"
}

new_pane() {  # new_pane <anchor> [--env K=V]...: prints the new pane id (placeholder in a dry run)
  local anchor="$1"; shift
  local argv=("$HERDR" pane split --pane "$anchor" --direction right --cwd "$ROOT" --no-focus "$@")
  show "${argv[@]}" >&2
  if (( ! APPLY )); then echo "<new-pane>"; return 0; fi
  "${argv[@]}" | jq -re '.result.pane.pane_id'
}

answer_code_mode() {  # answer_code_mode <role> <pane>: 0 when no prompt or answered, 1 when it stays up
  local role="$1" pane="$2"
  if (( ! APPLY )); then echo "# $role: would answer the Code Mode prompt with: ${CODE_MODE_CONFIRM_KEYS[*]}"; return 0; fi
  if ! "$HERDR" pane wait-output "$pane" --match "$CODE_MODE_PROMPT" --source visible --timeout "$PROMPT_TIMEOUT_MS" >/dev/null 2>&1; then
    echo "# $role: no Code Mode prompt"; return 0
  fi
  echo "# $role: Code Mode prompt up; screen before keys ${CODE_MODE_CONFIRM_KEYS[*]}:"
  "$HERDR" pane read "$pane" --lines 20 || true
  run "$HERDR" pane send-keys "$pane" "${CODE_MODE_CONFIRM_KEYS[@]}" || return 1
  "$HERDR" agent wait "$pane" --until idle --timeout "$READY_TIMEOUT_MS" >/dev/null 2>&1 || true
  if "$HERDR" pane read "$pane" --source detection --lines 20 | grep -qF "$CODE_MODE_PROMPT"; then
    echo "# $role: FAILED, Code Mode prompt still up in pane $pane after ${CODE_MODE_CONFIRM_KEYS[*]}" >&2; return 1
  fi
}

start_missing_role() {  # start_missing_role <role> <anchor> <model>
  local role="$1" anchor="$2" model="$3" pane
  pane="$(new_pane "$anchor" --env CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 --env "STUDIO_ROLE=$role")" || return 1
  # agent start returns agent_not_ready (non-zero) while the first-start prompt blocks; the prompt check decides.
  run "$HERDR" agent start "$role" --kind claude --pane "$pane" --timeout "$READY_TIMEOUT_MS" -- \
    --strict-mcp-config --model "$model" --settings "$PANE_SETTINGS" \
    --append-system-prompt-file "roles/$role.md" || echo "# $role: agent start not ready yet, checking the prompt"
  answer_code_mode "$role" "$pane" &&
  run "$HERDR" agent wait "$pane" --until idle --timeout "$READY_TIMEOUT_MS"
}

restart_role() {  # restart_role <role> <pane> <model>
  local role="$1" pane="$2" model="$3" cmd
  cmd="cd $(printf '%q' "$ROOT") && STUDIO_ROLE=$role CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude --strict-mcp-config"
  cmd+=" --model $model --settings $(printf '%q' "$PANE_SETTINGS") --append-system-prompt-file roles/$role.md"
  run "$HERDR" pane run "$pane" "/exit" &&
  run "$HERDR" agent wait "$pane" --until unknown --timeout 20000 &&
  run "$HERDR" pane run "$pane" "$cmd" &&
  answer_code_mode "$role" "$pane" &&
  run "$HERDR" agent wait "$pane" --until idle --timeout "$READY_TIMEOUT_MS" &&
  run "$HERDR" agent rename "$pane" "$role"
}

ensure_studio_pane() {  # a pane labelled "studio" running the local page (WP5) as the owner: STUDIO_ROLE unset,
  # since settings.set_value and the page refuse when it is set
  local anchor="$1" pane
  # UNVERIFIED: pane list field for the label; .label then .name are tried.
  if "$HERDR" pane list --workspace "$WORKSPACE" |
     jq -e --arg l "$STUDIO_PANE" 'any(.result.panes[]?; (.label // .name // "") == $l)' >/dev/null; then
    echo "# $STUDIO_PANE pane: present"; return 0
  fi
  pane="$(new_pane "$anchor")" || return 1
  run "$HERDR" pane rename "$pane" "$STUDIO_PANE" &&
  run "$HERDR" pane run "$pane" "cd $(printf '%q' "$ROOT") && env -u STUDIO_ROLE .venv/bin/python -m studio page"
}

start_missing() {
  local anchor role model
  anchor="$(anchor_pane)" || exit 1
  for role in "${ROLES[@]}" "$KEEP_AGENT"; do
    if [[ -n "$(field "$role" pane_id)" ]]; then echo "# $role: present, not touched"; continue; fi
    model="$(model_for "$role")" || { echo "# $role: FAILED, no model" >&2; continue; }
    echo "# $role: missing, starting with model $model"
    start_missing_role "$role" "$anchor" "$model" || echo "# $role: FAILED, check pane by hand" >&2
  done
  ensure_studio_pane "$anchor" || echo "# $STUDIO_PANE pane: FAILED to start" >&2
}

restart_present() {
  local role pane status focused model
  echo "# $KEEP_AGENT: kept on its current agent ($(field "$KEEP_AGENT" agent || true)), not restarted."
  for role in "${ROLES[@]}"; do
    refresh  # state may have changed while the previous role restarted
    pane="$(field "$role" pane_id)"
    if [[ -z "$pane" ]]; then echo "# $role: no agent named $role in $WORKSPACE, skipped (use --missing)"; continue; fi
    status="$(field "$role" agent_status)"
    focused="$(field "$role" focused)"
    model="$(model_for "$role")" || { echo "# $role: skipped"; continue; }
    echo "# $role: pane $pane, status $status, focused $focused, model $model"
    if [[ "$status" != "idle" ]]; then echo "# $role: $status, not touched"; continue; fi
    if [[ "$focused" == "true" ]]; then echo "# $role: focused pane (owner may be typing), not touched"; continue; fi
    restart_role "$role" "$pane" "$model" ||
      echo "# $role: FAILED, pane $pane left at shell or Code Mode confirm prompt; check it by hand" >&2
  done
}

refresh
(( APPLY )) || echo "# DRY RUN: commands only. Pass --apply to run them."
if (( MISSING )); then start_missing; else restart_present; fi
