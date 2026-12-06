"""OSC echo confirmation.

Resolume can be set to transmit the OSC message it just applied. A fired cue
stays "pending" until that echo (same address and arguments) arrives, or
until the timeout expires. An optional retry count resends the cue before
it is marked unconfirmed.
"""

from __future__ import annotations

from dataclasses import dataclass

from osc_cues.model import Cue, OscArg, Target, args_match


@dataclass
class Pending:
    cue_id: str
    label: str
    address: str
    args: list[OscArg]
    values: list
    host: str
    port: int
    deadline: float
    retries_left: int


class ConfirmationTracker:
    def __init__(self, timeout_s: float = 0.5):
        self.timeout_s = timeout_s
        self.pending: list[Pending] = []
        self.status: dict[str, str] = {}

    def state(self, cue_id: str) -> str:
        return self.status.get(cue_id, "idle")

    def expect(self, cue: Cue, target: Target, values: list, now: float, retries: int) -> None:
        self.pending = [item for item in self.pending if item.cue_id != cue.id]
        self.status[cue.id] = "pending"
        self.pending.append(
            Pending(
                cue_id=cue.id,
                label=cue.label,
                address=cue.address,
                args=list(cue.args),
                values=list(values),
                host=target.host,
                port=target.port,
                deadline=now + self.timeout_s,
                retries_left=max(0, retries),
            )
        )

    def mark(self, cue_id: str, status: str) -> None:
        self.status[cue_id] = status
        self.pending = [item for item in self.pending if item.cue_id != cue_id]

    def receive(self, address: str, args: tuple | list) -> str | None:
        """Confirm the oldest pending cue this echo matches. One echo, one cue."""
        for index, item in enumerate(self.pending):
            if item.address == address and args_match(item.args, args):
                self.status[item.cue_id] = "confirmed"
                del self.pending[index]
                return item.cue_id
        return None

    def poll(self, now: float, resend) -> list[str]:
        """Expire deadlines. `resend(pending)` is called when a retry is due.

        Returns cue ids that just became unconfirmed.
        """
        failed: list[str] = []
        kept: list[Pending] = []
        for item in self.pending:
            if now < item.deadline:
                kept.append(item)
                continue
            if item.retries_left > 0:
                item.retries_left -= 1
                item.deadline = now + self.timeout_s
                resend(item)
                kept.append(item)
                continue
            self.status[item.cue_id] = "unconfirmed"
            failed.append(item.cue_id)
        self.pending = kept
        return failed
