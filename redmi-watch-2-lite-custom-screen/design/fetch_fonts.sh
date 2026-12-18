#!/bin/sh
# Download MiSans Latin (Xiaomi's free font, the one Utility uses) into design/fonts/.
set -e
cd "$(dirname "$0")"
mkdir -p fonts
for w in Regular Medium Demibold; do
    curl -fsSL -o "fonts/MiSansLatin-$w.woff2" \
        "https://cdn.jsdelivr.net/npm/misans@5.0.0/lib/Latin/MiSansLatin-$w.woff2"
done
echo "fonts in $(pwd)/fonts"
