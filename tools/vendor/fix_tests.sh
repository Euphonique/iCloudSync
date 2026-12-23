#!/bin/bash
# Test-only changes so the urllib3 suite loads on Python 3.8 (run after
# setup_testbed.sh). The libraries under test are not touched here.
cd ~/ictest/src/urllib3-*/test
sed -i 's/^except ModuleNotFoundError:$/except ImportError:/' test_response.py
sed -i 's/^TYPE_SOCKET_PAIR = tuple\[socket, socket\]/TYPE_SOCKET_PAIR = typing.Tuple[socket, socket]/' test_wait.py
# Parenthesized context managers (3.10 syntax): Python 3.12's ast.unparse
# writes them as one plain "with a, b:" line
for f in test_connection.py test_proxymanager.py test_retry.py test_ssltransport.py \
         with_dummyserver/test_socketlevel.py; do
  ~/ictest/v312/bin/python - "$f" <<'EOF'
import ast, sys
p = sys.argv[1]
tree = ast.parse(open(p).read())
open(p, "w").write("from __future__ import annotations\n" + ast.unparse(tree) + "\n"
                   if "from __future__ import annotations" not in ast.unparse(tree) else ast.unparse(tree) + "\n")
EOF
done
echo fixed
