#!/usr/bin/env bash
# Remove Docker resources that belong to this compose project, and nothing else.
#
#   scripts/clean_docker.sh            dry run (default): list what would be removed
#   scripts/clean_docker.sh --apply    remove it
#
# Only resources labelled com.docker.compose.project=amigo-migrate are touched:
# stopped containers, volumes no container uses, and unused networks. Running
# containers and volumes in use are listed and skipped. Never prunes.
set -euo pipefail
PROJECT=amigo-migrate
LABEL="label=com.docker.compose.project=$PROJECT"
APPLY=0
case "${1:-}" in
  --apply) APPLY=1 ;;
  ""|--dry-run) ;;
  *) echo "usage: $0 [--dry-run | --apply]"; exit 2 ;;
esac
(( APPLY )) && echo "== APPLY: removing resources of project $PROJECT" || echo "== DRY RUN (use --apply to remove): project $PROJECT"

act() {  # act <kind> <id> <description>
  if (( APPLY )); then docker "$1" rm "$2" >/dev/null && echo "removed  $1 $3"; else echo "would rm $1 $3"; fi
}

for id in $(docker ps -a -q --filter "$LABEL"); do
  name=$(docker inspect -f '{{.Name}} ({{.State.Status}})' "$id")
  if [ "$(docker inspect -f '{{.State.Running}}' "$id")" = "true" ]; then echo "skip     container $name: running"; continue; fi
  act container "$id" "$name"
done

for v in $(docker volume ls -q --filter "$LABEL"); do
  users=$(docker ps -a -q --filter volume="$v")
  if [ -n "$users" ]; then echo "skip     volume $v: used by container(s) $(echo "$users" | tr '\n' ' ')"; continue; fi
  act volume "$v" "$v"
done

for n in $(docker network ls -q --filter "$LABEL"); do
  name=$(docker network inspect -f '{{.Name}}' "$n")
  if [ "$(docker network inspect -f '{{len .Containers}}' "$n")" != "0" ]; then echo "skip     network $name: in use"; continue; fi
  act network "$n" "$name"
done
echo "== done"
