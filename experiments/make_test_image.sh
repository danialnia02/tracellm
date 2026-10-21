#!/bin/sh
# Build a small disk image holding an AnythingLLM storage folder with one deleted file,
# so `tracellm <image>` can be tested without admin rights or a VM.
#
# mtools writes straight into the image file, so no loop device and no elevation is needed.
# The image is FAT16, not NTFS - enough to exercise image intake end to end, but run the
# final evaluation on an NTFS VM disk.
#
#   ./make_test_image.sh <folder with an anythingllm storage copy> <output dir>
#
# Then:  python -m tracellm.cli <output dir>/test.img -o out
set -e
SRC="$1"
OUT="$2"
[ -d "$SRC" ] && [ -n "$OUT" ] || { echo "usage: $0 <storage folder> <output dir>"; exit 1; }
mkdir -p "$OUT/payload/vector-cache" "$OUT/payload/documents"
cp "$SRC/anythingllm.db" "$OUT/payload/anythingllm.db"
cp "$SRC"/vector-cache/*.json "$OUT/payload/vector-cache/" 2>/dev/null || true
printf 'DELETED-CANARY secret quarterly figures for the carving test\n' > "$OUT/payload/documents/deleteme.json"
sha256sum "$OUT/payload/documents/deleteme.json"

cat > "$OUT/build-inner.sh" <<'INNER'
set -e
apk add --no-cache mtools dosfstools >/dev/null
export MTOOLS_SKIP_CHECK=1
I=/w/test.img
rm -f $I
dd if=/dev/zero of=$I bs=1M count=64 status=none
mkfs.vfat -F 16 $I >/dev/null
mmd -i $I ::anythingllm-desktop ::anythingllm-desktop/storage \
         ::anythingllm-desktop/storage/vector-cache ::anythingllm-desktop/storage/documents
mcopy -i $I /w/payload/anythingllm.db ::anythingllm-desktop/storage/
mcopy -i $I /w/payload/vector-cache/*.json ::anythingllm-desktop/storage/vector-cache/
mcopy -i $I /w/payload/documents/deleteme.json ::anythingllm-desktop/storage/documents/
mdel -i $I ::anythingllm-desktop/storage/documents/deleteme.json
echo "built /w/test.img with documents/deleteme.json deleted"
INNER

MSYS_NO_PATHCONV=1 docker run --rm -v "$(cd "$OUT" && pwd -W 2>/dev/null || pwd):/w" \
    alpine sh /w/build-inner.sh
