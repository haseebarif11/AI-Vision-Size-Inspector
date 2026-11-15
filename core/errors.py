"""Structured errors for ordinary inspection failures."""

from __future__ import annotations


class VisionError(Exception):
    """An expected failure the operator can act on.

    These errors are for empty files, bad numbers, missing cameras, and
    rejected calibrations. They are not a substitute for segmentation
    quality flags, which are returned as results rather than raised.
    """

    def __init__(self, message: str, code: str = "vision_error") -> None:
        super().__init__(message)
        self.message = message
        self.code = code
