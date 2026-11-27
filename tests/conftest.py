import pytest

from hr_steward.runtime.run import Runtime


@pytest.fixture
def traces_dir(tmp_path):
    return tmp_path / "traces"


@pytest.fixture
def runtime(traces_dir):
    return Runtime(traces_dir, clock_today="2026-12-01")
