#!/bin/bash
# Test bed in WSL/Linux (needs uv): upstream sources of urllib3 and requests
# with their tests, a Python 3.8 venv for the patched copy and a Python 3.12
# venv for the unpatched baseline.
# Usage: setup_testbed.sh <urllib3 version> <requests version> <unpacked wheels dir>
#   the wheels dir holds the unpatched packages from the wheels (urllib3,
#   requests) plus idna, certifi and charset_normalizer
set -e
export PATH=$HOME/.local/bin:$PATH
U=$1; Q=$2; X=$3
T=$HOME/ictest
rm -rf $T; mkdir -p $T/src $T/shim $T/base
cd $T/src
curl -sL https://github.com/urllib3/urllib3/archive/refs/tags/$U.tar.gz | tar xz
curl -sL https://github.com/psf/requests/archive/refs/tags/v$Q.tar.gz | tar xz
cp $X/urllib3/_version.py urllib3-$U/src/urllib3/
for d in urllib3 requests idna certifi charset_normalizer; do cp -r $X/$d $T/base/; done
printf 'from backports.zoneinfo import *  # test shim\nfrom backports.zoneinfo import ZoneInfo\n' > $T/shim/zoneinfo.py
cd $T
DEPS='pytest<9 pytest-timeout pytest-socket trustme h2 hypercorn quart quart-trio trio anyio[trio] httpx pysocks brotli pytest-httpbin==2.1.0 httpbin~=0.10.0'
uv python install -q 3.8 3.12
uv venv -q -p 3.8 v38;  uv pip install -q -p v38/bin/python $DEPS backports.zoneinfo tzdata
uv venv -q -p 3.12 v312; uv pip install -q -p v312/bin/python $DEPS backports.zstd
echo "test bed ready in $T"
