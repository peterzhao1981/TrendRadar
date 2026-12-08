#!/usr/bin/env bash
set -euo pipefail

# Only consume snapshots from this workflow on the default branch (including
# failed runs, which may have saved a partial collection or a delivery receipt).
repo="repos/$GITHUB_REPOSITORY"
name=trendradar-digest-state
page=1
while true; do
  response=$(gh api "$repo/actions/artifacts?name=$name&per_page=100&page=$page")
  ids=$(jq -r --arg branch "$GITHUB_REF_NAME" --argjson repo "$GITHUB_REPOSITORY_ID" '
    .artifacts[] | select(.expired == false and .workflow_run.head_branch == $branch
      and .workflow_run.head_repository_id == $repo) | .workflow_run.id' <<< "$response")
  for id in $ids; do
    run=$(gh api "$repo/actions/runs/$id")
    if jq -e '.path == ".github/workflows/crawler.yml" and
      (.event == "schedule" or .event == "workflow_dispatch")' <<< "$run" >/dev/null; then
      gh run download "$id" --repo "$GITHUB_REPOSITORY" --name "$name" --dir digest-state
      echo "Restored collection and delivery records from run $id"
      exit 0
    fi
  done
  if [[ $(jq '.artifacts | length' <<< "$response") -lt 100 ]]; then
    echo "No previous digest snapshot is available"
    exit 0
  fi
  ((page+=1))
done
