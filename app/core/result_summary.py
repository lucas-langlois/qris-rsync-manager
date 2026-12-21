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
    # The log holds the answer (what a comparison found, an unexplained error).
    show_log: bool = False


CONNECTION_DROPPED_CODES = frozenset({10, 12, 30, 35})
NO_HOST_CODE = 124
STOPPED_CODE = 130
NAME_TAKEN_CODE = 73  # Our remote move and copy commands check first (remote_ops).


def summarize_result(label: str, code: int, output: str) -> ResultSummary:
    """Explain how *label* ended with exit *code*; *output* is the end of its log."""
    # Only the last lines: an earlier, retried failure must not decide the message.
    lowered = output[-3000:].lower()
    label_lower = label.lower()
    dry = "dry run" in label_lower or "compare" in label_lower or "preview" in label_lower
    several_phases = "packaged" in label_lower or "synchronise" in label_lower
    # Packaged uploads build archives again on a rerun, so Synchronise (which
    # skips what is already there) is the way to finish them.
    again = NextStep.SYNCHRONISE if several_phases and not dry else NextStep.RUN_AGAIN
    if dry:
        kept, again_words = "", "Nothing was changed. Run the comparison again."
    elif again is NextStep.SYNCHRONISE:
        kept, again_words = "Files already copied are kept. ", "Synchronise sends only what is missing."
    else:
        kept, again_words = "Files already copied are kept. ", "Running it again carries on from there."
    if label == "SSH test":
        if code == 0:
            return ResultSummary(Outcome.DONE, "SSH test passed: QRIScloud accepted your key.")
        if code == STOPPED_CODE:
            return ResultSummary(Outcome.WARNING, "SSH test was stopped.")
        if "permission denied (publickey" not in lowered:
            return ResultSummary(
                Outcome.FAILED,
                f"SSH test failed (code {code}).",
                "The details below give the reason (often the network, VPN or username).",
                NextStep.OPEN_LOG,
                show_log=True,
            )
    if code == 0:
        if dry:
            return ResultSummary(
                Outcome.DONE,
                f"{label} finished. Nothing was changed.",
                "The details below list what would be copied.",
                show_log=True,
            )
        # A packaged upload or Synchronise logs one receipt line per batch, and
        # the early ones may have scrolled out of the log, so no count there.
        return ResultSummary(Outcome.DONE, f"{label} finished.{'' if several_phases else _file_count(output)}")
    if code == STOPPED_CODE:
        return ResultSummary(
            Outcome.WARNING,
            f"{label} was stopped.",
            f"{kept}{again_words}",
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
            f"Free some space (or ask for more quota). {kept}{again_words}",
            again,
        )
    if code == 24:
        return ResultSummary(
            Outcome.WARNING,
            f"{label} finished. Some files disappeared while it ran.",
            "This is normal for a folder in use. Everything still there was "
            + ("checked." if dry else "copied."),
            show_log=True,
        )
    if code == 23:
        return ResultSummary(
            Outcome.WARNING,
            f"{label} finished, but some files or folders were not " + ("checked." if dry else "copied."),
            "The details below name them. Usually a file was open, unreadable or changed while it ran. "
            f"{again_words}",
            again,
            show_log=True,
        )
    if code == NAME_TAKEN_CODE:
        return ResultSummary(
            Outcome.WARNING,
            f"{label} did not run: the destination folder already has an item with this name.",
            "Nothing was changed. Rename one of them, or choose another folder.",
        )
    if code == NO_HOST_CODE:
        return ResultSummary(
            Outcome.FAILED,
            "No QRIScloud host could be reached.",
            f"Check the network or VPN; the log gives the reason. {again_words}",
            again,
        )
    if code in CONNECTION_DROPPED_CODES:
        advice = f"{kept}{again_words}"
        if code == 30 and "download" in label_lower and not dry:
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
        "The details below give the reason.",
        NextStep.OPEN_LOG,
        show_log=True,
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
