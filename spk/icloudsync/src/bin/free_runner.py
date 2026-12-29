#!/usr/bin/env python3
"""
Free Runner — background process that scans for or deletes photos in iCloud, see
free_icloud.py.

Usage: python3 free_runner.py <account_id> scan|delete
"""
import logging
import os
import sys

PKG_TARGET = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LIB_DIR = os.path.join(PKG_TARGET, "lib")
VENDOR_DIR = os.path.join(LIB_DIR, "vendor")
sys.path.insert(0, LIB_DIR)
if os.path.isdir(VENDOR_DIR):
    sys.path.insert(0, VENDOR_DIR)

import free_icloud
import log_utils

logging.basicConfig(
    handlers=[log_utils.file_handler("sync.log")],
    level=log_utils.configured_level(),
)


def main():
    if len(sys.argv) != 3 or sys.argv[2] not in ("scan", "delete"):
        sys.exit("Usage: free_runner.py <account_id> scan|delete")
    log_utils.set_account(sys.argv[1])
    free_icloud.run(sys.argv[1], sys.argv[2])


if __name__ == "__main__":
    main()
