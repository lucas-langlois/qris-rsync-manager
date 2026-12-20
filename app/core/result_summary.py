"""Say in plain words how an operation ended, and what to do next.

The rsync and ssh exit codes are explained in ``man rsync`` (EXIT VALUES); 124
and 130 are the app's own codes for "no host answered" and "stopped".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class Outcome(Enum):
    DONE = "done"
    WARNING = "warning"
    FAILED = "failed"


class NextStep(Enum):
    NONE = "none"
    RUN_AGAIN = "run_again"
    SYNCHRONISE = "synchronise"
    SETUP = "setup"
    OPEN_LOG = "open_log"


@dataclass(frozen=True)
class ResultSummary:
    outcome: Outcome
    headline: str
    advice: str = ""
    next_step: NextStep = NextStep.NONE


CONNECTION_DROPPED_CODES = frozenset({10, 12, 30, 35})
NO_HOST_CODE = 124
STOPPED_CODE = 130


def summarize_result(label: str, code: int, output: str) -> ResultSummary:
    """Explain how *label* ended with exit *code*; *output* is the end of its log."""
    lowered = output.lower()
    label_lower = label.lower()
    # Packaged uploads build archives again on a rerun, so Synchronise (which
    # skips what is already there) is the way to finish them.
    again = NextStep.SYNCHRONISE if ("packaged" in label_lower or "synchronise" in label_lower) else NextStep.RUN_AGAIN
    again_words = "Synchronise sends only what is missing." if again is NextStep.SYNCHRONISE else (
        "Running it again carries on from there."
    )
    if code == 0:
        if "dry run" in label_lower or "compare" in label_lower:
            return ResultSummary(
                Outcome.DONE, f"{label} finished. Nothing was changed.", "The log lists what would be copied."
            )
        return ResultSummary(Outcome.DONE, f"{label} finished.{_file_count(output)}")
    if code == STOPPED_CODE:
        return ResultSummary(
            Outcome.WARNING,
            f"{label} was stopped.",
            f"Files already copied are kept. {again_words}",
            again,
        )
    if "permission denied (publickey" in lowered:
        return ResultSummary(
            Outcome.FAILED,
            "QRIScloud refused your SSH key.",
            "Run First-time setup to register your key with your QSAC.",
            NextStep.SETUP,
        )
    if "no space left on device" in lowered or "disk quota exceeded" in lowered:
        return ResultSummary(
            Outcome.FAILED,
            f"{label} stopped: the destination is full.",
            f"Free some space (or ask for more quota). Files already copied are kept. {again_words}",
            again,
        )
    if code == 24:
        return ResultSummary(
            Outcome.WARNING,
            f"{label} finished. Some files disappeared while it ran.",
            "This is normal for a folder in use. Everything still there was copied.",
        )
    if code == 23:
        return ResultSummary(
            Outcome.WARNING,
            f"{label} finished, but some files or folders were not copied.",
            "The log names them. Usually a file was open, unreadable or changed while it was copied. "
            f"{again_words}",
            again,
        )
    if code == NO_HOST_CODE:
        return ResultSummary(
            Outcome.FAILED,
            "QRIScloud did not answer.",
            f"Check the network or VPN. {again_words}",
            again,
        )
    if code in CONNECTION_DROPPED_CODES:
        advice = f"Files already copied are kept. {again_words}"
        if code == 30 and "download" in label_lower:
            advice += " If the files are on tape, recall them first (Tape status and recall)."
        return ResultSummary(
            Outcome.FAILED,
            "The connection to QRIScloud dropped and the automatic retries ran out.",
            advice,
            again,
        )
    return ResultSummary(
        Outcome.FAILED,
        f"{label} stopped with an error (code {code}).",
        "Open the log to see the reason.",
        NextStep.OPEN_LOG,
    )


_RECEIPT_STEP = re.compile(r"Receipt checksums: ([\d,]+) of ([\d,]+) files")


def _file_count(output: str) -> str:
    # One "N of N" line ends each receipt phase (a packaged upload has several).
    total = 0
    for done, phase_total in _RECEIPT_STEP.findall(output):
        if done == phase_total:
            total += int(phase_total.replace(",", ""))
    if total:
        return f" {total:,} file(s) copied."
    if "No files were transferred" in output:
        return " Nothing needed copying."
    return ""
