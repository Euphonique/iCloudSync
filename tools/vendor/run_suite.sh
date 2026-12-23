#!/bin/bash
# Runs the upstream test suite of urllib3 or requests against a given copy
# of the libraries. Test bed: see setup_testbed.sh and tools/README.md.
# Usage: run_suite.sh <label> <venv: v38|v312> <library dir> <urllib3|requests>
T=$HOME/ictest
label=$1; venv=$2; py=$T/$venv/bin/python; lib=$3; suite=$4
if [ "$suite" = urllib3 ]; then
  cd $T/src/urllib3-*/ && tests="test --ignore=test/contrib/emscripten"
else
  cd $T/src/requests-*/ && tests="tests"
fi
# Python 3.8 lacks zoneinfo, which the urllib3 test helpers import
shim=$([ "$venv" = v38 ] && echo "$T/shim:")
PYTHONPATH=$lib:$shim$PWD PYTHONWARNINGS=ignore::DeprecationWarning \
  timeout 1500 $py -m pytest $tests -q -p no:cacheprovider --timeout=60 --timeout-method=signal \
  -o "filterwarnings=ignore::DeprecationWarning" --continue-on-collection-errors -rfE \
  > $T/$label.txt 2>&1
grep -E "^(FAILED|ERROR) " $T/$label.txt | sed "s/ - .*//; s/\[.*//" | sort -u > $T/$label.lst
echo "$label: $(tail -1 $T/$label.txt)"
