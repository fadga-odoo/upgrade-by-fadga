#!/usr/bin/env bash
# Bring every check-odoo source checkout up to date with its upstream branch.
#
# All worktrees of a repo share one .git, so each shared repo is fetched once (in parallel), then every worktree is
# fast-forwarded to its upstream. Equivalent to `git pull --ff-only` everywhere, without fetching the same repo 11
# times. Never merges, rebases or touches uncommitted changes: a checkout that can't fast-forward is reported and left
# as it is.

WORKTREES=~/odev/worktrees
UPGRADE_REPOS=(~/Dev/upgrade ~/Dev/upgrade-util)

fetch() {
    if out=$(git -C "$1" fetch --quiet --prune origin 2>&1); then
        echo "fetched  $1"
    else
        echo "FETCH FAILED  $1: $out"
    fi
}

# One fetch per shared repo: the first worktree found stands for the whole repo.
pids=()
for repo in odoo enterprise design-themes; do
    first=$(ls -d "$WORKTREES"/*/"$repo" 2>/dev/null | head -1)
    [ -n "$first" ] && { fetch "$first" & pids+=($!); }
done
for r in "${UPGRADE_REPOS[@]}"; do
    [ -d "$r/.git" ] && { fetch "$r" & pids+=($!); }
done
wait "${pids[@]}"

for dir in "$WORKTREES"/*/*/ "${UPGRADE_REPOS[@]}"; do
    dir=${dir%/}
    git -C "$dir" rev-parse --git-dir >/dev/null 2>&1 || continue
    if ! git -C "$dir" rev-parse --abbrev-ref '@{u}' >/dev/null 2>&1; then
        echo "SKIPPED  $dir: no upstream branch"
        continue
    fi
    before=$(git -C "$dir" rev-parse --short HEAD)
    if out=$(git -C "$dir" merge --ff-only --quiet '@{u}' 2>&1); then
        after=$(git -C "$dir" rev-parse --short HEAD)
        if [ "$before" = "$after" ]; then
            echo "up to date  $dir"
        else
            echo "updated  $dir: $before -> $after ($(git -C "$dir" rev-list --count "$before..$after") commits)"
        fi
    else
        echo "NOT UPDATED  $dir: $(echo "$out" | head -3 | tr '\n' ' ')"
    fi
done
