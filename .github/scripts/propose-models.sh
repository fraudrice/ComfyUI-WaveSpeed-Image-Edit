#!/usr/bin/env bash
# Run on the default branch after checking the generated catalog in ComfyUI.
set -euo pipefail

catalog=wavespeed_api/models.json
branch=automation/wavespeed-models
bot='41898282+github-actions[bot]@users.noreply.github.com'
previous=$(git rev-parse --verify --quiet "refs/remotes/origin/$branch" || true)

# Keep one review branch. Never replace a maintainer's commit or a concurrent push.
if [[ -n "$previous" && "$(git show -s --format=%ae "$previous")" != "$bot" ]]; then
    echo "::error::The tip of $branch was edited manually. Review it before refreshing."
    exit 1
fi
if [[ -z "$previous" ]] || ! git merge-base --is-ancestor HEAD "$previous" || ! git diff --quiet "$previous" -- "$catalog"; then
    git config user.name 'github-actions[bot]'
    git config user.email "$bot"
    git commit -m "Refresh WaveSpeed image editing models" -- "$catalog" pyproject.toml
    gh auth setup-git --hostname github.com
    git push --force-with-lease="refs/heads/$branch:$previous" origin "HEAD:refs/heads/$branch"
fi

pulls="repos/$GITHUB_REPOSITORY/pulls"
url=$(gh api -X GET "$pulls" -f head="$GITHUB_REPOSITORY_OWNER:$branch" -f base=main -f state=open --jq '.[0].html_url // empty')
if [[ -z "$url" ]]; then
    # GitHub disables creating PRs by default on new personal repositories.
    url="$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/compare/main...$branch?expand=1"
    if result=$(gh api "$pulls" -f base=main -f head="$branch" --jq '.html_url' \
        -f title="Refresh WaveSpeed image editing models" \
        -f body="The bundled editor schemas changed. Both ComfyUI nodes passed offline payload tests. Review model limits and widget order. Merging publishes this patch version to Comfy Registry." 2>&1); then
        url="$result"
    elif [[ "$result" == *"not permitted to create or approve pull requests"* ]]; then
        echo "::warning::GitHub blocked automatic PR creation. Review the catalog at $url"
    else
        echo "$result" >&2
        exit 1
    fi
fi
printf '\n[Review the catalog update](%s)\n' "$url" >> "$GITHUB_STEP_SUMMARY"
