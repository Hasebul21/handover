"""Step 5 replaced the Step 4 leave stand-in with the real handler. This fails if it is back."""

import inspect
from pathlib import Path

from hr_steward.agent import pipeline
from hr_steward.agent.leave import handle_leave

SRC = Path(pipeline.__file__).resolve().parents[1]


def test_the_pipeline_has_no_leave_stand_in():
    assert not hasattr(pipeline, "leave_stand_in")
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8").lower()
        assert "stand-in" not in text and "stand_in" not in text, path.name


def test_a_leave_request_goes_to_the_real_leave_handler():
    assert pipeline.handle_leave is handle_leave
    assert "handle_leave(ctx)" in inspect.getsource(pipeline.after_route)
