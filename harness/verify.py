"""Verify-after-act: classify a side-effecting result, and if the outcome is uncertain
(timeout, pending, ...) require a read-only state check before any further state change."""

UNCERTAIN_STATUS = {"pending", "processing", "queued", "accepted", "in_progress", "unknown"}
TRANSIENT = ("timeout", "timed out", "temporarily unavailable", "connection", "503", "504", "try again")

# Each note: what happened, the safe next step, and when to stop. {action} and {reads} are filled in by the runner.
VERIFY_NOTE = ("HARNESS: the outcome of {action} is uncertain; it may already have taken effect. "
               "Next: check the current state with a read-only tool ({reads}). Do not repeat it unless the "
               "state shows it did not happen. Other state changes are blocked until you check.")
BLOCK_NOTE = ("HARNESS: blocked, not executed. The outcome of an earlier action, {action}, is still uncertain. "
              "Next: check the current state with a read-only tool ({reads}), then decide.")
FAILED_NOTE = ("HARNESS: this action failed and did not take effect. Change what caused the error (arguments, "
               "which item) or look again with a read-only tool ({reads}). Do not resend it unchanged.")


def outcome(result) -> str:
    if not isinstance(result, dict):
        return "ok"
    if str(result.get("status", "")).lower() in UNCERTAIN_STATUS:
        return "uncertain"
    if "error" in result:
        return "uncertain" if any(t in str(result["error"]).lower() for t in TRANSIENT) else "failed"
    return "ok"
