#!/usr/bin/env python3
"""Retired on 2026-12-15: a commit no longer names a site key.

A change ships switched on everywhere once its tests pass and a measure shows it does at least as well as before; no
site key guards it any more. This stub always succeeds, so that a gate written before the withdrawal does not block a
push. Nothing in this repository calls it. Delete it once no gate fetches it.
"""

import sys

if __name__ == "__main__":
    print("check_key_line: retired on 2026-12-15, nothing is checked")
    sys.exit(0)
