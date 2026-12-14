#!/usr/bin/env bash
# Deploy TalkIMS to one Google Compute Engine VM with Docker Compose.
# Run from the repo root; re-run to ship new code. Creates the VM on first run.
#
#   deploy/deploy.sh
#
# Settings (env vars): PROJECT, ZONE, VM, MACHINE. Secrets come from ./.env; the
# server-only values (access code, database password) live in ./.env.deploy.
set -euo pipefail

PROJECT=${PROJECT:-procurable-dev}
ZONE=${ZONE:-asia-south1-b} # Mumbai, next to LiveKit Cloud India South (c3 is in b and c)
REGION=${ZONE%-*}
VM=${VM:-talkims}
MACHINE=${MACHINE:-c3-standard-4} # 4 fast vCPU, 16 GB
GC=(gcloud --project "$PROJECT" --quiet)

cd "$(dirname "$0")/.."
[[ -f .env ]] || { echo "missing .env (copy .env.example and fill it in)"; exit 1; }

# 1. Static IP, firewall, VM (first run only).
if ! "${GC[@]}" compute addresses describe "$VM-ip" --region "$REGION" >/dev/null 2>&1; then
  "${GC[@]}" compute addresses create "$VM-ip" --region "$REGION"
fi
IP=$("${GC[@]}" compute addresses describe "$VM-ip" --region "$REGION" --format='value(address)')

if ! "${GC[@]}" compute firewall-rules describe "$VM-web" >/dev/null 2>&1; then
  "${GC[@]}" compute firewall-rules create "$VM-web" --allow tcp:80,tcp:443 --target-tags "$VM"
fi

if ! "${GC[@]}" compute instances describe "$VM" --zone "$ZONE" >/dev/null 2>&1; then
  "${GC[@]}" compute instances create "$VM" --zone "$ZONE" --machine-type "$MACHINE" \
    --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud \
    --boot-disk-size 50GB --boot-disk-type pd-balanced --address "$IP" --tags "$VM" \
    --metadata startup-script='#!/bin/sh
command -v docker >/dev/null || { apt-get update && apt-get install -y docker.io docker-compose-v2; }'
fi

ssh_vm() { "${GC[@]}" compute ssh "$VM" --zone "$ZONE" --command "$1"; }
echo "waiting for Docker on $VM..."
until ssh_vm 'docker compose version' >/dev/null 2>&1; do sleep 10; done

# 2. Server env: .env, minus the keys the server sets itself.
SITE_HOST="${IP//./-}.sslip.io"
if [[ ! -f .env.deploy ]]; then
  umask 077
  printf 'TALKIMS_ACCESS_CODE=%s\nPOSTGRES_PASSWORD=%s\n' \
    "$(openssl rand -hex 4)" "$(openssl rand -hex 16)" > .env.deploy
fi
grep -q '^INVENTREE_PASSWORD=' .env.deploy ||
  printf 'INVENTREE_PASSWORD=%s\n' "$(openssl rand -hex 8)" >> .env.deploy
grep -q '^HORILLA_PASSWORD=' .env.deploy || # every demo employee's Horilla login
  printf 'HORILLA_PASSWORD=%s\nHORILLA_MCP_TOKEN=%s\n' \
    "$(openssl rand -hex 8)" "$(openssl rand -hex 16)" >> .env.deploy
SERVER_ENV=$(mktemp)
trap 'rm -f "$SERVER_ENV"' EXIT
OVERRIDES='TALKIMS_ACCESS_CODE|POSTGRES_PASSWORD|INVENTREE_PASSWORD|INVENTREE_URL|HORILLA_PASSWORD|HORILLA_MCP_TOKEN|HORILLA_URL|HORILLA_MCP_URL|HORILLA_HOSTS|HORILLA_SITE_URL|TALKIMS_AGENT_NAME|TALKIMS_CORS_ORIGINS|SITE_HOST|TALKIMS_DATABASE_NAME'
{
  grep -vE "^($OVERRIDES)=" .env || true
  cat .env.deploy
  echo "TALKIMS_AGENT_NAME=talkims-agent-$VM" # never shares jobs with local dev workers
  echo "TALKIMS_CORS_ORIGINS=[\"https://$SITE_HOST\"]"
  echo "SITE_HOST=$SITE_HOST"
  echo "HORILLA_HOSTS=hr.$SITE_HOST,localhost" # localhost: its own health check
  echo "HORILLA_SITE_URL=https://hr.$SITE_HOST"
} > "$SERVER_ENV"

# 3. Ship the code (tracked and new files, never ignored ones) and the env, then start.
ssh_vm 'sudo mkdir -p /opt/talkims && sudo chown "$USER" /opt/talkims'
git ls-files -z -co --exclude-standard | COPYFILE_DISABLE=1 tar --null -T - -czf - |
  "${GC[@]}" compute ssh "$VM" --zone "$ZONE" --command 'tar -xzf - -C /opt/talkims'
"${GC[@]}" compute scp "$SERVER_ENV" "$VM:/opt/talkims/.env" --zone "$ZONE"
# Only services whose image changed restart (InvenTree takes ~20 s+ to come back). Build
# first, then up without --build, which would recreate every built service. No provenance
# attestation: it is new each build, so an unchanged image would get a new ID anyway.
ssh_vm 'chmod 600 /opt/talkims/.env && cd /opt/talkims &&
  C="sudo BUILDX_NO_DEFAULT_ATTESTATIONS=1 docker compose -f deploy/compose.server.yml --env-file .env" &&
  $C build && $C up -d --remove-orphans && $C restart horilla-accounts &&
  sudo docker image prune -f >/dev/null'

echo
echo "TalkIMS: https://$SITE_HOST  (access code in .env.deploy)"
echo "InvenTree: https://inventree.$SITE_HOST  (user talkims, INVENTREE_PASSWORD in .env.deploy)"
echo "Horilla HR: https://hr.$SITE_HOST  (user acm-001 = Priya, HORILLA_PASSWORD in .env.deploy)"
