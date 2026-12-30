from fakes import ScriptedLLM
from test_manifest import entity
from test_manifest import village as plain_village

from laken_agent.manifest import compile_manifest
from laken_agent.translation import UnitSettings, ZoneSettings, translate, units
from laken_agent.world.schema import Entity


def village():
    """The manifest tests' village with a market area that the baker and barrel are placed near."""
    world = plain_village()
    world.entities["market"] = Entity.model_validate(entity("market", "area", "Market"))
    for id in ("baker", "barrel"):
        world.entities[id].placement.near = "market"
    return world


def settings_for(world, half=1000.0):
    """Settings that put every entity of every unit at a far spot, with a peak per unit and a look for zones."""
    found = units(world)
    return ZoneSettings(
        units=[
            UnitSettings(
                id=unit,
                features=[{"kind": "peak", "points": [{"x": 5, "z": 5}], "width": 30, "height": 20}],
                placements=[{"id": m, "x": half, "z": -half, "rotation_y": 90} for m in members],
                look={"ground": "#AABBCC", "sky": "#112233"} if unit in world.zones else None,
            )
            for unit, (_, members) in found.items()
        ]
    )


async def test_translation_places_shapes_and_fingerprints_every_unit():
    world = village()
    manifest = compile_manifest("p", 1, world, {})
    out = await translate(manifest, world, None, ScriptedLLM({ZoneSettings: [settings_for(world)]}))
    zone = out.zones[0]
    half = world.zones[zone.id].terrain.size / 2
    assert zone.look.ground == "#aabbcc"
    assert {f.owner for f in zone.features} == set(units(world))
    fixed = {i.id: i.position for i in out.instances if world.entities[i.id].placement.position}
    assert fixed == {"hero": (1, 0, 2), "well": (25, 0, 25)}  # positions written in the world stay
    assert all(abs(i.position[0]) < half and i.rotation_y == 90 for i in out.instances if i.id not in fixed)
    assert set(out.sources) == set(units(world)) and not out.translation_problems


async def test_unchanged_units_are_reused_and_only_changed_ones_retranslated():
    world = village()
    first = await translate(
        compile_manifest("p", 1, world, {}), world, None, ScriptedLLM({ZoneSettings: [settings_for(world)]})
    )
    llm = ScriptedLLM({ZoneSettings: []})
    again = await translate(compile_manifest("p", 2, world, {}), world, first.model_dump(mode="json"), llm)
    assert not llm.calls and again.zones == first.zones and again.instances == first.instances

    area = next(e for e in world.entities.values() if e.type == "area")
    world.entities[area.id] = area.model_copy(update={"description": "now on a high plateau"})
    answer = ZoneSettings(units=[u for u in settings_for(world, 7.0).units if u.id == area.id])
    llm = ScriptedLLM({ZoneSettings: [answer]})
    changed = await translate(compile_manifest("p", 3, world, {}), world, first.model_dump(mode="json"), llm)
    asked = llm.calls[0][1][1].content
    assert area.id in asked and '"fixed"' in asked
    moved = {i.id for i in changed.instances if i.position != next(j for j in first.instances if j.id == i.id).position}
    assert moved == set(units(world)[area.id][1])


async def test_a_failed_translation_keeps_the_fixed_layout_and_says_so():
    world = village()
    manifest = compile_manifest("p", 1, world, {})
    out = await translate(manifest, world, None, ScriptedLLM({ZoneSettings: [RuntimeError("quota")]}))
    assert out.instances == manifest.instances and out.zones[0].look is None
    assert out.sources == {} and "fixed layout" in out.translation_problems[0]
