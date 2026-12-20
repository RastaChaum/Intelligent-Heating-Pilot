#!/usr/bin/env bash
# test-release-issues.sh — Local test harness for the issue lookup used by
# promote-rc-to-release.yml (scripts/release-gates.sh).
#
# GitHub closes an issue from "Closes #N" only when the pull request targets
# the default branch. Fix and feature PRs target integration, so the promotion
# finds the PRs a release brings to main and closes the issues they name.
#
# Usage:
#   bash scripts/test-release-issues.sh
#
# Exit code: 0 if all scenarios pass, 1 if any scenario fails.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/release-gates.sh
source "$SCRIPT_DIR/release-gates.sh"

PASS=0
FAIL=0

assert_output() {
    local scenario="$1" expected="$2" actual="$3"
    if [ "$actual" = "$expected" ]; then
        echo "PASS [$scenario]"
        PASS=$((PASS + 1))
    else
        echo "FAIL [$scenario]: expected '$expected' but got '$actual'"
        FAIL=$((FAIL + 1))
    fi
}

lines() { printf '%s\n' "$@"; }

# ---------------------------------------------------------------------------
# merged_pr_numbers
# ---------------------------------------------------------------------------
SUBJECTS='Merge pull request #325 from RastaChaum/integration
Merge pull request #321 from RastaChaum/fix/issue-320-learning-sensors
Merge branch '"'"'integration'"'"' into fix/issue-320-learning-sensors
fix: build new learning managers at each device load (#320)
Merge pull request #314 from RastaChaum/fix/issue-155-chauffage
Merge pull request #321 from RastaChaum/fix/issue-320-learning-sensors'

assert_output "merge commits only, sorted and unique" \
    "$(lines 314 321 325)" "$(printf '%s\n' "$SUBJECTS" | merged_pr_numbers)"
assert_output "no merge commit" "" "$(printf 'feat: x (#12)\n' | merged_pr_numbers)"

# ---------------------------------------------------------------------------
# closing_issue_numbers
# ---------------------------------------------------------------------------
assert_output "Closes at line start" "155" "$(printf 'Closes #155\n' | closing_issue_numbers)"
assert_output "Fixes in a sentence" "320" "$(printf 'This PR fixes #320.\n' | closing_issue_numbers)"
assert_output "every keyword, any case, colon" "$(lines 1 2 3 4 5 6 7 8 9)" \
    "$(printf 'close #1, CLOSES #2, closed #3\nfix #4 Fixes: #5 fixed #6\nresolve #7 Resolves #8 RESOLVED #9\n' \
        | closing_issue_numbers)"
assert_output "keyword not followed by the number" "" \
    "$(printf 'Fixes the restart issue reported in #155\n' | closing_issue_numbers)"
assert_output "keyword inside a word" "" "$(printf 'prefix #12 hotfix #13 unclosed #14\n' | closing_issue_numbers)"
assert_output "plain reference" "" "$(printf 'See #42 and (#43)\n' | closing_issue_numbers)"
assert_output "duplicates" "7" "$(printf 'Closes #7\nFixes #7\n' | closing_issue_numbers)"
assert_output "empty body" "" "$(printf '' | closing_issue_numbers)"

echo ""
echo "Results: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
