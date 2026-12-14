"""The run state machine. Any transition not listed here is an error."""

TRANSITIONS: dict[str, set[str]] = {
    "PENDING": {"PLANNING", "FAILED"},
    "PLANNING": {"PLANNING", "SAMPLE_RUN", "FAILED"},  # PLANNING -> PLANNING: retry after a failed attempt
    "SAMPLE_RUN": {"SAMPLE_CHECK", "FAILED"},
    "SAMPLE_CHECK": {"PLANNING", "LOADING", "SAMPLE_PASSED", "FAILED"},  # SAMPLE_PASSED: dry runs end here
    "LOADING": {"FINAL_CHECK", "PLANNING", "FAILED"},
    "FINAL_CHECK": {"AWAITING_APPROVAL", "PLANNING", "FAILED"},
    "AWAITING_APPROVAL": {"CUTOVER", "REJECTED"},
    "CUTOVER": {"DONE", "FAILED"},
    "DONE": {"ROLLED_BACK"},
    "SAMPLE_PASSED": set(),
    "FAILED": set(),
    "REJECTED": set(),
    "ROLLED_BACK": set(),
}
TERMINAL = {"FAILED", "REJECTED", "ROLLED_BACK", "DONE", "SAMPLE_PASSED"}
STOPS = TERMINAL | {"AWAITING_APPROVAL"}  # where `amigo run` hands back control


class InvalidTransition(RuntimeError):
    pass


def check_transition(current: str, new: str) -> None:
    if new not in TRANSITIONS.get(current, set()):
        raise InvalidTransition(f"{current} -> {new} is not allowed")
