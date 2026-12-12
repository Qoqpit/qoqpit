"""A command removed from the queue may own a later result, but not once the same command
was typed again after it: the result then goes to the one typed last."""

from datetime import UTC, datetime

from qoqpit.kernel.chat_records import PERSON, AbandonedInput, ChatEvent, Kept
from qoqpit.kernel.chat_state import Chat
from qoqpit.kernel.input_confirmation import FileBoundary, InputPosition

PATH = "/c/rollout.jsonl"
AT = datetime(2026, 12, 12, 3, 0, tzinfo=UTC)


def chat(removed_at: int) -> tuple[Chat, ChatEvent]:
    row = ChatEvent(id="again", kind="message", at=AT, sender=PERSON, text="/usage", waiting=True)
    removed = AbandonedInput(text="/usage", boundary=FileBoundary(PATH, (1, 2), removed_at))
    kept = Kept(
        waiting=[row], checking={"again": FileBoundary(PATH, (1, 2), 500)}, abandoned=[removed]
    )
    return Chat(kept=kept), row


def test_a_command_typed_again_after_a_removed_one_takes_its_result() -> None:
    result = InputPosition(PATH, 500, (1, 2))
    earlier, row = chat(removed_at=400)
    assert earlier.match_command("/usage", result, AT) == row
    later, _ = chat(removed_at=600)
    assert later.match_command("/usage", InputPosition(PATH, 700, (1, 2)), AT) is None
