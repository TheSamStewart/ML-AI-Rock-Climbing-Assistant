"""DO NOT MERGE: deliberate lint errors for issue #58's test PR.

This file exists only to exercise the Lint workflow. Delete it (or close the
test PR) when done.
"""
import os
import json  # DELIBERATE (auto-fixable): F401 unused import; also I001 unsorted


def current_dir() -> str:
    unused_result = os.getcwd()  # DELIBERATE (not auto-fixable): F841 unused variable
    return os.getcwd()
