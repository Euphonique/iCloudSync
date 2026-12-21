#!/usr/bin/env python3
"""
Drive Runner — one iCloud Drive sync, started from the Drive tab.

Usage: python3 drive_runner.py <account_id> [--full]
Scheduled runs happen inside the scheduler daemon instead.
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

import drive_engine
import log_utils

logging.basicConfig(
    handlers=[log_utils.file_handler("sync.log")],
    level=log_utils.configured_level(),
)
LOGGER = logging.getLogger("drive_runner")


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: drive_runner.py <account_id> [--full]")
    account_id = sys.argv[1]
    log_utils.set_account(account_id)
    try:
        drive_engine.run_drive(account_id, full="--full" in sys.argv[2:])
    except Exception:
        LOGGER.exception("Drive sync crashed for account %s", account_id)


if __name__ == "__main__":
    main()
