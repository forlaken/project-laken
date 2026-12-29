import shutil

import pytest

from laken_agent.manifest import compile_manifest
from laken_agent.tuning import tune_mechanics
from laken_agent.world.schema import WorldState

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="tuning runs the viewer code in Node")


def world(**board):
    zone = {"id": "slope", "name": "Slope", "biome": "snow", "terrain": {"seed": 7, "height_scale": 40}}
    mechanics = {"ride": {"id": "ride", "name": "snowboarding", "kind": "board", **board}}
    hunt = {"id": "hunt", "name": "hunting", "kind": None, "missing": "shooting"}
    return WorldState.model_validate({"zones": {"slope": zone}, "mechanics": {**mechanics, "hunt": hunt}})


def tuned(**board):
    return {m.id: m for m in tune_mechanics(compile_manifest("proj_x", 1, world(**board), {})).mechanics}


def test_a_too_fast_board_is_capped_and_others_are_left_alone():
    mechanics = tuned(speed=3, grip=0)
    assert mechanics["ride"].speed < 3 and mechanics["ride"].tested.top_speed <= 25
    assert mechanics["hunt"].tested is None and mechanics["hunt"].missing == "shooting"


def test_a_sticky_board_gets_less_grip_until_it_rides():
    mechanics = tuned(grip=1)
    assert mechanics["ride"].grip < 1 and mechanics["ride"].tested.avg_speed > 0
