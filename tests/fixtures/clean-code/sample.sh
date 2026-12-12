#!/usr/bin/env bash
# shellcheck disable=SC2086
set -euo pipefail

clean() {
  echo "$1"
}

deploy() {
  local env=$1 region=${2:-eu} zone=$3
  if [[ -z "$env" && -n "$zone" ]]; then
    echo "no env" || exit 1
  elif [ "$env" = prod ]; then
    for r in a b; do
      if [ "$r" = a ]; then echo "$r"; fi
    done
  fi
  case "$region" in
    eu | us) echo ok ;;
    asia) echo far ;;
    *) echo bad ;;
  esac
  awk '{ print $4 }' "$4"
}

function wait_for {
  local n=0
  while ! curl -fs "$1"; do
    n=$(( n > 5 ? n : n + 1 ))
  done
}

outer() {
  inner() { echo "${10}"; }
  inner "$@"
}

if [ "${1:-}" = deploy ]; then
  deploy "$@"
fi
