"""DO NOT MERGE: deliberate lint errors for issue #58's test PR.

This file exists only to exercise the Lint workflow. Delete it (or close the
test PR) when done.
"""
import os


def current_dir() -> str:
    return os.getcwd()
