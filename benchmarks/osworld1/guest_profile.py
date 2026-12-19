"""Prompt additions shared by the OSWorld guest launcher and release checks."""

from hashlib import sha256
from pathlib import Path

PROFILE_DIR = Path(__file__).with_name("assisted")
PROFILES = {
    "assisted-v1": ("profile.txt", "d22ec63b426464c2e45b5b4604fa0be649157e413c1effa37514217074db1ca3"),
    "assisted-v2": ("profile-v2.txt", "73b0853c25af4bcbebd9f600944f46150980dbd0436f3f030a1c3787937913c2"),
}

# A successful final answer is the shipping bridge's only agent-owned terminal channel.
# This is the entire benchmark protocol addition to the system prompt of either run.
TERMINAL_PROTOCOL = (
    "If you determine the requested task is infeasible, return exactly INFEASIBLE "
    "as your entire final answer."
)


def system_suffix(profile: str) -> str:
    if profile != "raw" and profile not in PROFILES:
        raise ValueError("Unknown OSWorld profile")
    return TERMINAL_PROTOCOL


def task_text(profile: str, instruction: str) -> str:
    """Raw tasks pass straight through. Assisted tasks use the release-pinned bytes."""
    if profile == "raw":
        return instruction
    if profile not in PROFILES:
        raise ValueError("Unknown OSWorld profile")
    filename, expected_hash = PROFILES[profile]
    content = (PROFILE_DIR / filename).read_bytes()
    if sha256(content).hexdigest() != expected_hash:
        raise ValueError("Assisted profile differs from the reviewed version")
    return instruction + "\n\n" + content.decode("utf-8")
