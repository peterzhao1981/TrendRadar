#!/usr/bin/env bash
set -euo pipefail

# Only consume snapshots from this workflow on the default branch (including
# failed runs, which may have saved a partial collection or a delivery receipt).
# Artifact IDs are not ordered by upload time, so pick the newest by created_at.
repo="repos/$GITHUB_REPOSITORY"
name=trendradar-digest-state
ids=$(gh api --paginate "$repo/actions/artifacts?name=$name&per_page=100" |
  jq -r --arg branch "$GITHUB_REF_NAME" --argjson repo "$GITHUB_REPOSITORY_ID" '
    .artifacts[] | select(.expired == false and .workflow_run.head_branch == $branch
      and .workflow_run.head_repository_id == $repo)
    | "\(.created_at) \(.workflow_run.id)"' | sort -r | cut -d' ' -f2)
for id in $ids; do
  run=$(gh api "$repo/actions/runs/$id")
  if jq -e '.path == ".github/workflows/crawler.yml" and
    (.event == "schedule" or .event == "workflow_dispatch")' <<< "$run" >/dev/null; then
    gh run download "$id" --repo "$GITHUB_REPOSITORY" --name "$name" --dir digest-state
    echo "Restored collection and delivery records from run $id"
    exit 0
  fi
done
echo "No previous digest snapshot is available"
