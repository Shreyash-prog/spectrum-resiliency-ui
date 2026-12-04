#!/usr/bin/env bash
# Builds the sign-in and cards background videos from the supplied portrait originals (720x1280).
#
#   SRC_DIR   folder holding the originals (default: the uploads folder named below)
#   OUT_DIR   where the files go (default: frontend/public/media)
#
# Each background comes in two framings, so it reads clearly on every screen instead of being cropped and stretched by the browser:
#   *-p.mp4  portrait, small (phones, narrow windows, tablets held upright): the whole frame, downscaled, so it stays sharp
#   *-l.mp4  landscape 1920x1080 (laptops, monitors): the best 16:9 band of the original, pre-scaled once with Lanczos, lightly denoised and
#            sharpened (CAS), instead of a 720 px wide video that the browser would stretch 2-4 times
# and a poster per framing taken from the first frame of that file (no jump when the video starts).
# Loops are seamless (the tail cross-fades into the head); slow-motion ones are frame-interpolated so they stay smooth.
set -euo pipefail
SRC_DIR="${SRC_DIR:-/root/.claude/uploads/5c30a4a3-b16d-5ec6-8969-17e53f92e0e9}"
OUT_DIR="${OUT_DIR:-$(cd "$(dirname "$0")/.." && pwd)/public/media}"
mkdir -p "$OUT_DIR"

# build NAME SRCFILE T X SLOW FPS  PORTRAIT_PRE PORTRAIT_WxH  LAND_CROP LAND_WxH  CRF_P CRF_L
build() {
  [ -n "${BG:-}" ] && [ "$BG" != "$1" ] && return 0
  local name=$1 src=$2 T=$3 X=$4 S=$5 F=$6 ppre=$7 pdim=$8 lcrop=$9 ldim=${10} crfp=${11} crfl=${12}
  for fr in p l; do
    local pre dim crf post
    if [ $fr = p ]; then pre=$ppre; dim=$pdim; crf=$crfp; post="hqdn3d=1.2:1.2:2:2,cas=0.35"
    else pre=$lcrop; dim=$ldim; crf=$crfl; post="hqdn3d=1.5:1.5:3:3,scale=${ldim/x/:}:flags=lanczos,cas=0.55"; fi
    local pw=${pdim%x*} ph=${pdim#*x}
    local slow=""; [ "$S" != "1" ] && slow=",setpts=${S}*PTS,minterpolate=fps=${F}:mi_mode=mci:mc_mode=aobmc:vsbmc=1"
    # portrait: downscale first (cheap interpolation), landscape: crop the band at source size, interpolate, then upscale
    local scale_p=""; [ $fr = p ] && scale_p=",scale=${pw}:${ph}:flags=lanczos"
    ffmpeg -loglevel error -y -i "$SRC_DIR/$src" -an -filter_complex \
      "[0:v]${pre},fps=${F}${scale_p},split=3[a0][b0][c0];[a0]trim=0:${X},setpts=PTS-STARTPTS[a];[b0]trim=${X}:$(echo "$T - $X" | bc),setpts=PTS-STARTPTS[b];[c0]trim=$(echo "$T - $X" | bc):${T},setpts=PTS-STARTPTS[c];[c][a]xfade=transition=fade:duration=${X}:offset=0[x];[x][b]concat=n=2:v=1:a=0[l];[l]null${slow},${post}[v]" \
      -map "[v]" -c:v libx264 -preset slow -crf "$crf" -profile:v high -pix_fmt yuv420p -movflags +faststart -r "$F" "$OUT_DIR/${name}-${fr}.mp4"
    ffmpeg -loglevel error -y -i "$OUT_DIR/${name}-${fr}.mp4" -frames:v 1 -q:v 4 "$OUT_DIR/${name}-${fr}-poster.jpg"
    printf '%-22s %8s bytes\n' "${name}-${fr}.mp4" "$(stat -c %s "$OUT_DIR/${name}-${fr}.mp4")"
  done
}
#     name         source             T   X   slow fps portrait-pre    portrait-dim land-crop                 land-dim   crfP crfL
build login-bg    92474a3a-instdown.mp4  15  1.5 1  30  "null"           540x960   "crop=720:405:0:430"        1920x1080  30  30
build cards-dark  072efb46-instdown.mp4  14  2   3  24  "null"           480x854   "crop=720:405:0:440"        1920x1080  35  34
build cards-light dd225cf7-instdown.mp4  10  1   2.5 30 "crop=720:1080:0:200" 480x720 "crop=720:405:0:420"      1920x1080  32  31
