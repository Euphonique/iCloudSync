#!/bin/bash
# Runs inside the Debian 12 (bookworm, glibc 2.36) chroot.
# Builds a self-contained heif-convert (libheif heif-dec) per DSM architecture:
# libheif + libde265 (HEVC decoder) + libjpeg-turbo (JPEG output), all static,
# libstdc++/libgcc static too, so the binary only needs the DSM's glibc.
# Usage: build_heif.sh [x86_64|aarch64|armv7 ...]
set -euo pipefail
DE265=1.1.3
HEIF=1.23.7
JPEG=3.2.2
B=/build
mkdir -p $B/src $B/out
cd $B/src
fetch() { [ -f "$2" ] || curl -sSLf -o "$2" "$1"; }
fetch https://github.com/strukturag/libde265/releases/download/v$DE265/libde265-$DE265.tar.gz libde265-$DE265.tar.gz
fetch https://github.com/strukturag/libheif/releases/download/v$HEIF/libheif-$HEIF.tar.gz libheif-$HEIF.tar.gz
fetch https://github.com/libjpeg-turbo/libjpeg-turbo/releases/download/$JPEG/libjpeg-turbo-$JPEG.tar.gz libjpeg-turbo-$JPEG.tar.gz
sha256sum *.tar.gz > $B/out/SHA256SUMS
for t in *.tar.gz; do d=${t%.tar.gz}; [ -d "$d" ] || tar xzf "$t"; done

for arch in "${@:-x86_64 aarch64 armv7}"; do
  case $arch in
    x86_64)  triplet=x86_64-linux-gnu;     proc=x86_64;  cc=gcc;  cxx=g++ ;;
    aarch64) triplet=aarch64-linux-gnu;    proc=aarch64; cc=aarch64-linux-gnu-gcc;   cxx=aarch64-linux-gnu-g++ ;;
    armv7)   triplet=arm-linux-gnueabihf;  proc=armv7;   cc=arm-linux-gnueabihf-gcc; cxx=arm-linux-gnueabihf-g++ ;;
  esac
  P=$B/out/$arch/prefix
  W=$B/work/$arch
  rm -rf $W $P; mkdir -p $W $P
  TC=$W/toolchain.cmake
  cat > $TC <<EOF
set(CMAKE_SYSTEM_NAME Linux)
set(CMAKE_SYSTEM_PROCESSOR $proc)
set(CMAKE_C_COMPILER $cc)
set(CMAKE_CXX_COMPILER $cxx)
set(CMAKE_FIND_ROOT_PATH $P)
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
EOF
  export PKG_CONFIG_LIBDIR=$P/lib/pkgconfig
  export PKG_CONFIG_PATH=
  COMMON=(-G Ninja -DCMAKE_TOOLCHAIN_FILE=$TC -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=$P
          -DCMAKE_INSTALL_LIBDIR=lib -DBUILD_SHARED_LIBS=OFF -DCMAKE_POSITION_INDEPENDENT_CODE=ON)

  echo "== $arch: libde265 $DE265"
  cmake -S $B/src/libde265-$DE265 -B $W/de265 "${COMMON[@]}" -DENABLE_SDL=OFF -DENABLE_DECODER=OFF \
        -DENABLE_ENCODER=OFF > $W/de265.log 2>&1
  cmake --build $W/de265 >> $W/de265.log 2>&1 && cmake --install $W/de265 >> $W/de265.log 2>&1

  echo "== $arch: libjpeg-turbo $JPEG"
  cmake -S $B/src/libjpeg-turbo-$JPEG -B $W/jpeg "${COMMON[@]}" -DENABLE_SHARED=OFF -DENABLE_STATIC=ON \
        -DWITH_TURBOJPEG=OFF -DWITH_TOOLS=OFF -DWITH_TESTS=OFF > $W/jpeg.log 2>&1
  cmake --build $W/jpeg >> $W/jpeg.log 2>&1 && cmake --install $W/jpeg >> $W/jpeg.log 2>&1

  echo "== $arch: libheif $HEIF"
  cmake -S $B/src/libheif-$HEIF -B $W/heif "${COMMON[@]}" \
        -DWITH_LIBDE265=ON -DWITH_LIBDE265_PLUGIN=OFF -DENABLE_PLUGIN_LOADING=OFF \
        -DWITH_X265=OFF -DWITH_AOM_DECODER=OFF -DWITH_AOM_ENCODER=OFF -DWITH_DAV1D=OFF -DWITH_RAV1E=OFF \
        -DWITH_SvtEnc=OFF -DWITH_KVAZAAR=OFF -DWITH_UVG266=OFF -DWITH_VVDEC=OFF -DWITH_VVENC=OFF \
        -DWITH_FFMPEG_DECODER=OFF -DWITH_JPEG_DECODER=OFF -DWITH_JPEG_ENCODER=OFF \
        -DWITH_OpenJPEG_DECODER=OFF -DWITH_OpenJPEG_ENCODER=OFF -DWITH_OPENJPH_ENCODER=OFF \
        -DWITH_OPENJPH_DECODER=OFF -DWITH_LIBSHARPYUV=OFF -DWITH_GDK_PIXBUF=OFF \
        -DWITH_EXAMPLES=ON -DWITH_EXAMPLE_HEIF_VIEW=OFF -DBUILD_TESTING=OFF -DWITH_FUZZERS=OFF \
        -DCMAKE_DISABLE_FIND_PACKAGE_PNG=ON -DCMAKE_DISABLE_FIND_PACKAGE_TIFF=ON \
        -DCMAKE_DISABLE_FIND_PACKAGE_ZLIB=ON -DCMAKE_DISABLE_FIND_PACKAGE_Brotli=ON \
        -DCMAKE_EXE_LINKER_FLAGS="-static-libstdc++ -static-libgcc" > $W/heif.log 2>&1
  cmake --build $W/heif --target heif-dec >> $W/heif.log 2>&1

  mkdir -p $B/out/$arch/bin
  bin=$(find $W/heif -name heif-dec -type f | head -1)
  cp "$bin" $B/out/$arch/bin/heif-convert
  ${triplet}-strip $B/out/$arch/bin/heif-convert 2>/dev/null || strip $B/out/$arch/bin/heif-convert
  file $B/out/$arch/bin/heif-convert | cut -d, -f1-2
  echo "   needs: $(${triplet}-readelf -d $B/out/$arch/bin/heif-convert 2>/dev/null | grep NEEDED | sed 's/.*\[\(.*\)\]/\1/' | tr '\n' ' ')"
  echo "   max glibc: $(strings $B/out/$arch/bin/heif-convert | grep -oE 'GLIBC_2\.[0-9]+' | sort -t. -k2 -n | tail -1)"
done
