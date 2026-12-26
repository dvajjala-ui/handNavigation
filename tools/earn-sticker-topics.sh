#!/usr/bin/env bash
# Runs ON the Oracle VM (docs/ORACLE_VM.md) from ~/handnavigate, not on this PC:
#   scp tools/earn-sticker-topics.sh ubuntu@<vm>:~ && ssh ubuntu@<vm> "nohup setsid bash ~/earn-sticker-topics.sh > ~/earn.log 2>&1 &"
# Earn the enabled Pinterest sticker topics that are not verified yet: one signed-in 20-image batch per topic,
# imported only if that batch verifies (import_collection.py refuses a result whose URL is not the topic's
# configured source). Same steps as deploy/free-vm/earn-topics.sh, but the topic list comes from the database
# (enabled and not pinterest_verified) instead of the four old photo topics hard-coded there.
set -u
cd "$HOME/handnavigate" || exit 1
PY=windows-agent/.venv/bin/python
DATA=/home/ubuntu/handnavigate-data

LIST=/tmp/earn-sticker-topics.list
cat > /tmp/earn-sticker-topics-list.py <<'EOF'
import sys; sys.path[:0] = ["windows-agent", "."]
from core.collections import CollectionDB
with CollectionDB().connect() as c:
    for r in c.execute("select key, label, pinterest_url from public.collection_topics "
                       "where enabled and not pinterest_verified and pinterest_url is not null order by key"):
        print(f"{r['key']}|{r['label']}|{r['pinterest_url']}")
EOF
$PY /tmp/earn-sticker-topics-list.py > "$LIST" || exit 1
echo "=== TOPICS: $(wc -l < "$LIST")"; cat "$LIST"

# The persistent worker owns the saved browser profile while a task runs; always start it again.
systemctl --user stop handnavigate-browser.service
trap 'systemctl --user start handnavigate-browser.service; echo "=== SERVICE: $(systemctl --user is-active handnavigate-browser.service)"' EXIT
sleep 3

while IFS='|' read -r key label url; do
  [ -z "$key" ] && continue
  out="/home/ubuntu/pinterest-results/earn-$key-$(date +%Y%m%d-%H%M)"
  rm -rf "$out"
  echo "=== COLLECT $key ($label) -> $out  $(date -u +%H:%M:%S)"
  HANDNAVIGATE_REMOTE_RUNNER=1 timeout 600 $PY windows-agent/tools/collect_pinterest.py \
    --channel "" --profile-data "$DATA" --topic "$label" --page-url "$url" \
    --count 20 --output "$out" 2>&1 | tail -3
  echo "=== IMPORT $key"
  HANDNAVIGATE_REMOTE_RUNNER=1 $PY windows-agent/tools/import_collection.py \
    --source pinterest --result "$out/result.json" --topic "$key" 2>&1 | tail -2
done < "$LIST"

cat > /tmp/earn-sticker-topics-final.py <<'EOF'
import sys; sys.path[:0] = ["windows-agent", "."]
from core.collections import CollectionDB
with CollectionDB().connect() as c:
    for r in c.execute("select key, enabled, pinterest_verified from public.collection_topics order by key"):
        print("topic", r["key"], "enabled=", r["enabled"], "verified=", r["pinterest_verified"])
    for r in c.execute("select topic_key, count(*) n from public.collected_images group by 1 order by 1"):
        print("library", r["topic_key"], r["n"])
EOF
$PY /tmp/earn-sticker-topics-final.py
echo "=== DONE $(date -u +%H:%M:%S)"
