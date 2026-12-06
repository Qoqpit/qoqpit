"""Contract cases specific to the built-in harnesses."""

import pytest

from qoqpit.testing.harnesses import HarnessContract


class BuiltInHarnessContract(HarnessContract):
    @pytest.fixture(
        params=[
            pytest.param("Which test: the first or the second?", id="plain"),
            pytest.param("„Który test?”", id="closing-quote"),
            pytest.param("[Który test?]", id="closing-bracket"),
        ],
    )
    def final_question(self, request: pytest.FixtureRequest) -> str:
        return str(request.param)
