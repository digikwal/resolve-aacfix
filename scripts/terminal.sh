# shellcheck shell=bash
# Shared terminal messages. Keep redirected output and NO_COLOR output plain.
AAC_BOLD='' AAC_YELLOW='' AAC_RED='' AAC_RESET=''
if [ -t 2 ] && [ -z "${NO_COLOR+x}" ] && [ "${TERM:-dumb}" != dumb ]; then
    AAC_BOLD=$'\033[1m' AAC_YELLOW=$'\033[33m'
    AAC_RED=$'\033[31m' AAC_RESET=$'\033[0m'
fi
msg()  { printf '    %s\n' "$*" >&2; }
info() { printf '\n%s==> %s%s\n' "$AAC_BOLD" "$*" "$AAC_RESET" >&2; }
warn() { printf '%s[Attention] %s%s\n' "$AAC_YELLOW" "$*" "$AAC_RESET" >&2; }
die()  { printf '%s[Stopped] %s%s\n' "$AAC_RED" "$*" "$AAC_RESET" >&2; exit 1; }

wait_for_user() {
    local answer
    [ -t 0 ] || die "$*\nAction required: run this command in an interactive terminal, then retry."
    printf '\n[Action required] %s\n' "$*" >&2
    printf 'Press Enter when ready, or type q and Enter to stop: ' >&2
    IFS= read -r answer || die 'Input closed. Stopped without continuing.'
    case "$answer" in '') return 0 ;; *) die 'Stopped at your request.' ;; esac
}

wait_until_closed() {
    local pids
    command -v pgrep >/dev/null 2>&1 || die 'Install procps (pgrep) to check that Resolve is closed.'
    while pids="$(pgrep -x resolve 2>/dev/null)"; do
        warn "DaVinci Resolve is still running (PID: ${pids//$'\n'/, })."
        wait_for_user 'Close DaVinci Resolve. Nothing will be installed while it is running.'
    done
}
