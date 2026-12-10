#!/bin/bash
# Writes the Mac's screen to stdout as low-latency H.264 (Annex B), encoded on
# the Mac's hardware video encoder. serve.py starts one per viewer and pipes
# it down the same HTTPS/WebSocket connection the app already uses.
#   capture.sh screen   the real screen
#   capture.sh test     a moving test pattern (no screen-recording permission needed)
# A second argument, `again`, is serve.py replacing a capture whose screen just
# changed shape under it (display.py): same viewer, same connection.
set -euo pipefail

FFMPEG="$(command -v ffmpeg)"
SOURCE="${1:-screen}"
IS_AGAIN="${2:-}"

# The phone's decoder (web/app/video.js) assumes this frame rate. It is asked of
# the screen and enforced again on the way out (-r): a Mac with no monitor was
# seen handing over 108 frames a second whatever was asked, and the extra ones
# are dropped before they are encoded
FPS=30
BITRATE=6M
MAX_BITRATE=8M
# Rate-control window: small, so a burst of detail never queues seconds of video
BUFFER_SIZE=2M
# One keyframe a second, so a viewer who joins or falls behind recovers fast
KEYFRAME_EVERY=30
# The screen is sent at its own size and shape, whatever they are: the phone
# does the fitting. Two things the hardware H.264 encoder cannot take are put
# right here: a side longer than 4096 px (a 5K display; it refuses to start),
# which is scaled down to fit, and an odd width or height, which loses a pixel.
# A display within the limit passes through at full size.
MAX_SIDE=4096
SHAPE="scale=w='min(iw,$MAX_SIDE)':h='min(ih,$MAX_SIDE)':force_original_aspect_ratio=decrease:force_divisible_by=2"

if [ "$SOURCE" = "test" ]; then
    INPUT=(-re -f lavfi -i "testsrc2=size=1920x1080:rate=${FPS}")
else
    INPUT=(-f avfoundation -capture_cursor 1 -framerate "$FPS" -pixel_format nv12 -i "Capture screen 0:none")
fi

# The viewer's connection handler; once it is gone nobody reads this stream
VIEWER=$PPID
# How often the viewer is checked on
WATCH_S=2

if [ "$SOURCE" != "test" ]; then
    # A sleeping display has no screen to capture (the capture source vanishes),
    # so wake it and keep it awake for as long as this capture runs. A capture
    # that replaces one does not wait for the wake: the one before held the
    # display awake until a moment ago, and the viewer is looking at a frozen picture
    if [ "$IS_AGAIN" = "again" ]; then
        /usr/bin/caffeinate -u -t 2 &
    else
        /usr/bin/caffeinate -u -t 2
    fi
    /usr/bin/caffeinate -d -w $$ &
fi

# ffmpeg runs as a child, not via exec: while AVFoundation waits for a frame
# (locked or sleeping screen) it ignores SIGTERM and never writes, so it would
# never notice the viewer is gone. This script watches for it and kills it.
# serve.py also kills the whole process group when the viewer disconnects.
stop_ffmpeg() {
    kill -KILL "$FFMPEG_PID" 2>/dev/null || true
}
trap stop_ffmpeg EXIT
trap 'exit 0' TERM INT HUP

# aud=insert marks the start of every frame, which is how the phone splits the stream
"$FFMPEG" -hide_banner -loglevel warning -nostdin \
    "${INPUT[@]}" \
    -vf "$SHAPE" \
    -c:v h264_videotoolbox -realtime 1 -prio_speed 1 -allow_sw 0 \
    -profile:v main -bf 0 -g "$KEYFRAME_EVERY" \
    -b:v "$BITRATE" -maxrate "$MAX_BITRATE" -bufsize "$BUFFER_SIZE" \
    -r "$FPS" -pix_fmt yuv420p -an \
    -bsf:v h264_mp4toannexb,h264_metadata=aud=insert \
    -flush_packets 1 -f h264 pipe:1 &
FFMPEG_PID=$!

while kill -0 "$VIEWER" 2>/dev/null && kill -0 "$FFMPEG_PID" 2>/dev/null; do
    sleep "$WATCH_S"
done
