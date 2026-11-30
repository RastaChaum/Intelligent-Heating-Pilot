#!/usr/bin/env bash
# release-gates.sh — Release checks shared by the release workflows, the
# maintainer helper and the local test harness.
#
# integration-pr.yml (before the integration -> main merge) and
# promote-rc-to-release.yml (after it) must agree on what "a validated RC"
# means. Keeping a single implementation here prevents the gate from letting
# through a merge that the promotion then refuses (#196).
#
# Usage (sourced):
#   source scripts/release-gates.sh
#   gh release list --limit 100 --json tagName,isPrerelease | latest_rc_for_version 0.7.1
#
# Usage (CLI):
#   gh release list ... | scripts/release-gates.sh latest-rc 0.7.1
#   scripts/release-gates.sh version-gt 0.7.1 0.7.0
#   git log --format=%s A..B | scripts/release-gates.sh merged-prs
#   gh pr view 42 --json body --jq .body | scripts/release-gates.sh closed-issues

# Returns 0 when $1 is strictly greater than $2 in version order.
version_gt() {
    local greatest
    greatest=$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)
    [ "$greatest" = "$1" ] && [ "$1" != "$2" ]
}

# Reads `gh release list --json tagName,isPrerelease` JSON on stdin and prints
# the highest vVERSION-rcN pre-release tag for exactly VERSION, or nothing.
# Only pre-releases count: a bare git tag without its GitHub release is not an
# RC anyone could have tested.
latest_rc_for_version() {
    local version="$1"
    jq -r --arg v "$version" '
        [
          .[]
          | select(
              .isPrerelease == true
              and (.tagName | test("^v" + ($v | gsub("\\."; "\\.")) + "-rc[0-9]+$"))
            )
        ]
        | sort_by(.tagName | capture("-rc(?<number>[0-9]+)$").number | tonumber)
        | last
        | .tagName // empty
    '
}

# Reads commit subjects (`git log --format=%s`) on stdin and prints the number
# of each pull request merged with a merge commit ("Merge pull request #N from
# ..."), sorted and unique. Other subjects are ignored: a "(#N)" suffix names
# an issue as often as a pull request.
merged_pr_numbers() {
    sed -nE 's/^Merge pull request #([0-9]+) from .*/\1/p' | sort -un
}

# Reads a pull request body on stdin and prints the issues it closes with a
# GitHub closing keyword (close, closes, closed, fix, fixes, fixed, resolve,
# resolves, resolved, any case, optional colon), sorted and unique.
# GitHub acts on these keywords only when the pull request targets the default
# branch, and fixes target integration: the promotion closes the issues itself.
# As on GitHub, "Fixes the bug reported in #12" closes nothing.
closing_issue_numbers() {
    grep -oiE '(^|[^[:alnum:]_])(close[sd]?|fix(e[sd])?|resolve[sd]?):?[[:space:]]+#[0-9]+' \
        | grep -oE '[0-9]+$' | sort -un || true
}

# Allow running the functions directly when the file is executed, not sourced.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    set -euo pipefail
    command="${1:-}"
    case "$command" in
        latest-rc)
            latest_rc_for_version "${2:?version required}"
            ;;
        version-gt)
            version_gt "${2:?version required}" "${3:?version required}"
            ;;
        merged-prs)
            merged_pr_numbers
            ;;
        closed-issues)
            closing_issue_numbers
            ;;
        *)
            echo "Usage: $0 {latest-rc VERSION | version-gt A B | merged-prs | closed-issues}" >&2
            exit 2
            ;;
    esac
fi
