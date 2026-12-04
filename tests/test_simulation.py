"""Every end-to-end scenario (cable pulls, low storage, wrong password…) must pass."""

import pytest

from phonebridge.simulator.scenarios import SCENARIOS


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s.__name__ for s in SCENARIOS])
def test_scenario(scenario, tmp_path):
    result = scenario(tmp_path)
    failed = [f"{c.description}: {c.detail}" for c in result.checks if not c.passed]
    assert result.error is None, result.error
    assert not failed, "\n".join(failed)
    assert result.checks, "A scenario must check something"
