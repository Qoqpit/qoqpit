"""The shared checks of what a harness starts a session with: a model it offers, and a
reasoning effort, a permission mode or an auto-compact size (`Capabilities.start`)."""

from collections.abc import Sequence

import pytest

from qoqpit.kernel.harnesses import Harness, LaunchRequest
from qoqpit.kernel.places import Place
from qoqpit.kernel.start_choices import Start, StartChoices


def holds(command: Sequence[str], words: Sequence[str]) -> bool:
    """Whether `words` come in `command` one after another."""
    return any(
        list(command[at : at + len(words)]) == list(words)
        for at in range(len(command) - len(words) + 1)
    )


class StartChoicesContract:
    def choices(self, harness: Harness) -> StartChoices:
        choices = harness.capabilities.start
        if choices is None:
            pytest.skip("this harness starts a session with its model only")
        return choices

    @pytest.mark.anyio
    async def test_a_launch_takes_each_model_it_offers(
        self, harness: Harness, place: Place
    ) -> None:
        for model in harness.capabilities.models:
            assert (await harness.launch(LaunchRequest("s1", "/work", model.id), place)).command

    @pytest.mark.anyio
    async def test_a_launch_refuses_a_model_it_does_not_offer(
        self, harness: Harness, place: Place
    ) -> None:
        if harness.capabilities.model_reader is not None:
            pytest.skip("the kernel checks a model against the models it read")
        with pytest.raises(ValueError, match="no-such-model"):
            await harness.launch(LaunchRequest("s1", "/work", "no-such-model"), place)

    def test_its_start_choices_are_named_for_people(self, harness: Harness) -> None:
        choices = self.choices(harness)
        modes = choices.permission_modes
        assert choices.program.strip()
        assert len({mode.id for mode in modes}) == len(modes)
        assert all(mode.name.strip() and "\n" not in mode.note for mode in modes)
        assert all(mode.note.strip() for mode in modes if mode.unattended)
        assert len(set(choices.efforts)) == len(choices.efforts)
        assert len(set(choices.compact)) == len(choices.compact)

    def test_no_choice_gives_no_start_option(self, harness: Harness) -> None:
        assert list(self.choices(harness).options(Start())) == []

    @pytest.mark.anyio
    async def test_a_launch_gives_each_choice_through_the_program_s_own_options(
        self, harness: Harness, place: Place
    ) -> None:
        choices = self.choices(harness)
        plain = (await harness.launch(LaunchRequest("s1", "/work"), place)).command
        starts = [
            *(Start(effort=effort) for effort in choices.efforts),
            *(Start(permission_mode=mode.id) for mode in choices.permission_modes),
            *(Start(compact=size) for size in choices.compact),
        ]
        modes = choices.permission_modes
        for start in starts:
            words = choices.options(start)
            request = LaunchRequest(
                "s1",
                "/work",
                effort=start.effort,
                permission_mode=start.permission_mode,
                compact=start.compact,
            )
            command = (await harness.launch(request, place)).command
            if not words:
                # Only a mode that asks, as the program does by itself, may need no option.
                mode = next(m for m in choices.permission_modes if m.id == start.permission_mode)
                assert not mode.unattended, (start, command)
                others = (choices.options(Start(permission_mode=m.id)) for m in modes)
                assert not any(other and holds(command, other) for other in others), command
                continue
            assert holds(command, words), (start, command)
            assert not holds(plain, words), (start, plain)
