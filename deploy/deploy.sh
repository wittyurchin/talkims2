#!/usr/bin/env bash
# Deploy TalkIMS to one Google Compute Engine VM with Docker Compose.
# Run from the repo root; re-run to ship new code. Creates the VM on first run.
#
#   deploy/deploy.sh
#
# Settings (env vars): PROJECT, ZONE, VM, MACHINE. Secrets come from ./.env; the
# server-only values (access code, database password) live in .env.deploy in the main
# checkout, shared by every worktree.
set -euo pipefail

PROJECT=${PROJECT:-procurable-dev}
ZONE=${ZONE:-asia-south1-b} # Mumbai, next to LiveKit Cloud India South (c3 is in b and c)
REGION=${ZONE%-*}
VM=${VM:-talkims}
MACHINE=${MACHINE:-e2-medium} # 2 shared vCPU, 4 GB (+4 GB swap); c3-standard-4 for live demos
GC=(gcloud --project "$PROJECT" --quiet)

cd "$(dirname "$0")/.."
[[ -f .env ]] || { echo "missing .env (copy .env.example and fill it in)"; exit 1; }
# One server env for every worktree: the main checkout's (where the shared .git lives).
ENV_DEPLOY="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.env.deploy"
# New secrets for a running server would lock the api out of its database. A failed
# lookup (say, expired gcloud login) stops the script too.
if [[ ! -f "$ENV_DEPLOY" ]]; then
  EXISTING=$("${GC[@]}" compute instances list --filter="name=$VM" --zones "$ZONE" --format='value(name)')
  [[ -z $EXISTING ]] || {
    echo "missing $ENV_DEPLOY, but $VM already exists: copy it there from wherever $VM was deployed"
    exit 1
  }
fi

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
command -v docker >/dev/null || { apt-get update && apt-get install -y docker.io docker-compose-v2; }
[ -f /swapfile ] || { fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && echo "/swapfile none swap sw 0 0" >> /etc/fstab; }
swapon -a'
fi

ssh_vm() { "${GC[@]}" compute ssh "$VM" --zone "$ZONE" --command "$1"; }
echo "waiting for Docker on $VM..."
until ssh_vm 'docker compose version' >/dev/null 2>&1; do sleep 10; done

# 2. Server env: .env, minus the keys the server sets itself.
SITE_HOST="${IP//./-}.sslip.io"
if [[ ! -f "$ENV_DEPLOY" ]]; then
  umask 077
  printf 'TALKIMS_ACCESS_CODE=%s\nPOSTGRES_PASSWORD=%s\n' \
    "$(openssl rand -hex 4)" "$(openssl rand -hex 16)" > "$ENV_DEPLOY"
fi
grep -q '^INVENTREE_PASSWORD=' "$ENV_DEPLOY" ||
  printf 'INVENTREE_PASSWORD=%s\n' "$(openssl rand -hex 8)" >> "$ENV_DEPLOY"
grep -q '^HORILLA_PASSWORD=' "$ENV_DEPLOY" || # every demo employee's Horilla login
  printf 'HORILLA_PASSWORD=%s\nHORILLA_MCP_TOKEN=%s\n' \
    "$(openssl rand -hex 8)" "$(openssl rand -hex 16)" >> "$ENV_DEPLOY"
SERVER_ENV=$(mktemp)
trap 'rm -f "$SERVER_ENV"' EXIT
OVERRIDES='TALKIMS_ACCESS_CODE|POSTGRES_PASSWORD|INVENTREE_PASSWORD|INVENTREE_URL|HORILLA_PASSWORD|HORILLA_MCP_TOKEN|HORILLA_URL|HORILLA_MCP_URL|HORILLA_HOSTS|HORILLA_SITE_URL|TALKIMS_AGENT_NAME|TALKIMS_CORS_ORIGINS|SITE_HOST|TALKIMS_DATABASE_NAME'
{
  grep -vE "^($OVERRIDES)=" .env || true
  cat "$ENV_DEPLOY"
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
echo "TalkIMS: https://$SITE_HOST  (access code in $ENV_DEPLOY)"
echo "InvenTree: https://inventree.$SITE_HOST  (user talkims, INVENTREE_PASSWORD in $ENV_DEPLOY)"
echo "Horilla HR: https://hr.$SITE_HOST  (user acm-001 = Priya, HORILLA_PASSWORD in $ENV_DEPLOY)"
