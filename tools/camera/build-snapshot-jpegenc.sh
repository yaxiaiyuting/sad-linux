#!/bin/bash
# Build the private SM-G9209 fast RGBA JPEG encoder plugin in an empty directory.
# Never install into the system GStreamer plugin directory.
set -euo pipefail
if (( $# != 1 && $# != 3 )); then
    echo "usage: $0 new-directory [unpacked-arm64-headers arm64-libraries]" >&2
    exit 2
fi
here=$(realpath "$(dirname "$0")")
mkdir "$1"
cc=${CC:-cc}
if (( $# == 3 )); then
    cc=${CROSS_COMPILE:-aarch64-linux-gnu-}gcc
    includes=(-I"$2/usr/include/gstreamer-1.0" -I/usr/include/gstreamer-1.0
              -I"$2/usr/include/glib-2.0"
              -I"$2/usr/lib/aarch64-linux-gnu/glib-2.0/include")
    libs=(-L"$3" -l:libgstvideo-1.0.so.0 -l:libgstreamer-1.0.so.0
          -l:libgobject-2.0.so.0 -l:libglib-2.0.so.0)
else
    read -ra includes <<< "$(pkg-config --cflags gstreamer-1.0 gstreamer-video-1.0)"
    read -ra libs <<< "$(pkg-config --libs gstreamer-1.0 gstreamer-video-1.0)"
fi
plugin="$1/libgstg9209jpegenc.so"
"$cc" -fPIC -shared -O2 -Wall -Wextra -Werror -Wl,-z,defs,-z,relro,-z,now \
    "${includes[@]}" "$here/g9209jpegenc.c" "${libs[@]}" -o "$plugin"
sha256sum "$plugin"
