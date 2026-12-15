#!/usr/bin/env bash
# Prepares Firestore on the free Firebase plan (no payment card) and creates the key the hosted app logs in with.
# Safe to run again. Usage: ./setup_firebase.sh PROJECT_ID
set -euo pipefail
cd "$(dirname "$0")"
[ $# -eq 1 ] || { echo "Usage: ./setup_firebase.sh PROJECT_ID"; exit 1; }
PROJECT=$1
KEY="$HOME/touchdown-firebase-key.json"   # outside the project, so it can never be committed
SA="touchdown-app@$PROJECT.iam.gserviceaccount.com"
g() { gcloud --project "$PROJECT" --quiet "$@"; }
# a new service account can take a few seconds to become visible
retry() { for _ in 1 2 3 4 5; do "$@" >/dev/null && return; sleep 5; done; echo "Failed: $*"; return 1; }

echo "1/3 Firestore database"
g services enable firestore.googleapis.com firebaserules.googleapis.com iam.googleapis.com
g firestore databases describe --database="(default)" >/dev/null 2>&1 ||
  g firestore databases create --database="(default)" --location=eur3 --type=firestore-native

echo "2/3 Database rules (browsers get no direct access)"
firebase deploy --only firestore:rules --project "$PROJECT"

echo "3/3 Key for the hosted app"
if [ -s "$KEY" ]; then
  echo "Keeping the existing key"
else
  g iam service-accounts describe "$SA" >/dev/null 2>&1 || g iam service-accounts create touchdown-app
  retry g projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role roles/datastore.user --condition=None
  (umask 077; g iam service-accounts keys create "$KEY" --iam-account "$SA")
fi
echo "Done. Key: $KEY (keep it secret: it opens the whole database)"
