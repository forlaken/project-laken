import pytest

from laken_agent.world.apply import PatchError, apply_patch
from laken_agent.world.schema import WorldPatch, WorldState


def patch(*ops):
    return WorldPatch.model_validate({"summary": "test", "ops": list(ops)})


ZONE = {"op": "ADD_ZONE", "zone": {"id": "cove", "name": "Cove", "biome": "coast"}}
SMITH = {"op": "ADD_ENTITY", "entity": {"id": "npc_smith", "zone_id": "cove", "type": "npc", "name": "Smith"}}
LANTERN = {
    "op": "ADD_ENTITY",
    "entity": {
        "id": "item_lantern",
        "zone_id": "cove",
        "type": "item",
        "name": "Lantern",
        "placement": {"near": "npc_smith"},
    },
}


def base() -> WorldState:
    return apply_patch(WorldState(), patch(ZONE, SMITH, LANTERN))


def test_add_and_update():
    state = apply_patch(base(), patch({"op": "UPDATE_ENTITY", "entity_id": "npc_smith", "name": "Old Smith"}))
    assert state.entities["npc_smith"].name == "Old Smith"
    assert state.entities["npc_smith"].zone_id == "cove"


def test_patch_is_not_applied_in_place():
    state = base()
    apply_patch(state, patch({"op": "REMOVE_ENTITY", "entity_id": "item_lantern"}))
    assert "item_lantern" in state.entities


def test_unknown_zone_and_duplicate_ids_are_reported_together():
    bad_zone = {"op": "ADD_ENTITY", "entity": {"id": "rock", "zone_id": "nowhere", "type": "prop", "name": "Rock"}}
    with pytest.raises(PatchError) as e:
        apply_patch(base(), patch(SMITH, bad_zone))
    assert any("already exists" in m for m in e.value.errors)
    assert any("unknown zone 'nowhere'" in m for m in e.value.errors)


def test_removing_referenced_entity_fails():
    with pytest.raises(PatchError, match="placed near unknown entity 'npc_smith'"):
        apply_patch(base(), patch({"op": "REMOVE_ENTITY", "entity_id": "npc_smith"}))


def test_quest_cycle_is_a_soft_lock():
    q = lambda qid, pre: {
        "op": "ADD_QUEST",
        "quest": {"id": qid, "title": qid, "giver": "npc_smith", "target_entity": "item_lantern", "prerequisites": pre},
    }
    with pytest.raises(PatchError, match="cycle"):
        apply_patch(base(), patch(q("q_a", ["q_b"]), q("q_b", ["q_a"])))


def test_quest_giver_must_be_npc():
    quest = {
        "op": "ADD_QUEST",
        "quest": {"id": "q_x", "title": "x", "giver": "item_lantern", "target_entity": "npc_smith"},
    }
    with pytest.raises(PatchError, match="must be an npc"):
        apply_patch(base(), patch(quest))


def test_dialogue_links_are_checked():
    dlg = {
        "op": "SET_DIALOGUE",
        "dialogue": {
            "id": "dlg_smith",
            "entity_id": "npc_smith",
            "start_node": "hi",
            "nodes": [
                {"id": "hi", "speaker": "Smith", "text": "Hello", "choices": [{"text": "Bye", "next": "missing"}]}
            ],
        },
    }
    with pytest.raises(PatchError, match="unknown node 'missing'"):
        apply_patch(base(), patch(dlg))


def test_single_hero():
    hero = lambda i: {"op": "ADD_ENTITY", "entity": {"id": i, "zone_id": "cove", "type": "hero", "name": i}}
    with pytest.raises(PatchError, match="only one hero"):
        apply_patch(base(), patch(hero("hero_a"), hero("hero_b")))


def test_rules_lock_and_unlock():
    rule = {"op": "LOCK_RULE", "rule": {"id": "style_cel", "category": "art_style", "text": "Cel-shaded, warm palette"}}
    state = apply_patch(base(), patch(rule))
    assert state.rules["style_cel"].category == "art_style"
    assert "style_cel" not in apply_patch(state, patch({"op": "UNLOCK_RULE", "rule_id": "style_cel"})).rules


def test_destructive_ops():
    p = patch({"op": "REMOVE_ENTITY", "entity_id": "item_lantern"}, ZONE)
    assert [op.op for op in p.destructive_ops] == ["REMOVE_ENTITY"]


def test_partial_nested_update_keeps_other_fields():
    state = apply_patch(
        base(), patch({"op": "UPDATE_ENTITY", "entity_id": "item_lantern", "placement": {"rotation_y": 1.5}})
    )
    assert state.entities["item_lantern"].placement.near == "npc_smith"
    assert state.entities["item_lantern"].placement.rotation_y == 1.5


def test_removing_dialogue_unlinks_entities():
    dlg = {
        "op": "SET_DIALOGUE",
        "dialogue": {
            "id": "dlg_smith",
            "entity_id": "npc_smith",
            "start_node": "hi",
            "nodes": [{"id": "hi", "speaker": "Smith", "text": "Hello"}],
        },
    }
    link = {"op": "UPDATE_ENTITY", "entity_id": "npc_smith", "dialogue_graph_id": "dlg_smith"}
    state = apply_patch(base(), patch(dlg, link))
    state = apply_patch(state, patch({"op": "REMOVE_DIALOGUE", "dialogue_id": "dlg_smith"}))
    assert state.entities["npc_smith"].dialogue_graph_id is None


def test_mechanics_are_set_replaced_and_removed():
    lift = {"id": "ski_lift", "name": "riding the ski lift"}
    state = apply_patch(WorldState(), patch({"op": "SET_MECHANIC", "mechanic": lift}))
    assert state.mechanics["ski_lift"].description == ""
    hoops = {"id": "hoops", "name": "shooting hoops", "description": "F to shoot", "requests": ["higher arcs"]}
    state = apply_patch(state, patch({"op": "SET_MECHANIC", "mechanic": hoops}))
    state = apply_patch(state, patch({"op": "REMOVE_MECHANIC", "mechanic_id": "ski_lift"}))
    assert list(state.mechanics) == ["hoops"]
    # worlds saved before requests had kinds kept them on their mechanic: they move to the world's requests
    old = WorldState.model_validate({"mechanics": {"hoops": hoops}})
    assert [(r.module, r.text, r.kind) for r in old.requests] == [("hoops", "higher arcs", None)]


def test_requests_are_added_for_a_mechanic_or_the_whole_game():
    hoops = {"id": "hoops", "name": "shooting hoops"}
    state = apply_patch(WorldState(), patch({"op": "SET_MECHANIC", "mechanic": hoops}))
    state = apply_patch(state, patch({"op": "ADD_REQUEST", "module": "hoops", "text": "higher arcs"}))
    state = apply_patch(state, patch({"op": "ADD_REQUEST", "module": "game", "text": "camera closer"}))
    assert [(r.module, r.text) for r in state.requests] == [("hoops", "higher arcs"), ("game", "camera closer")]
    again = apply_patch(state, patch({"op": "ADD_REQUEST", "module": "game", "text": "camera closer"}))
    assert len({r.key for r in again.requests}) == 3  # the same words twice are two requests
    with pytest.raises(PatchError, match="unknown module"):
        apply_patch(state, patch({"op": "ADD_REQUEST", "module": "fishing", "text": "bigger fish"}))


def test_remove_zone_only_once_it_is_empty():
    peak = {"op": "ADD_ZONE", "zone": {"id": "peak", "name": "Peak", "biome": "snow"}}
    with pytest.raises(PatchError, match="unknown zone 'cove'"):
        apply_patch(base(), patch(peak, {"op": "REMOVE_ZONE", "zone_id": "cove"}))
    moves = [{"op": "UPDATE_ENTITY", "entity_id": e, "zone_id": "peak"} for e in ("npc_smith", "item_lantern")]
    state = apply_patch(base(), patch(peak, *moves, {"op": "REMOVE_ZONE", "zone_id": "cove"}))
    assert list(state.zones) == ["peak"] and state.entities["npc_smith"].zone_id == "peak"


def test_update_placement_near_drops_fixed_position_but_rotation_keeps_it():
    pinned = {"op": "UPDATE_ENTITY", "entity_id": "item_lantern", "placement": {"position": [5, 0, 5]}}
    state = apply_patch(base(), patch(pinned))
    turn = {
        "op": "UPDATE_ENTITY",
        "entity_id": "item_lantern",
        "placement": {"rotation_y": 1, "near": None, "position": None},
    }
    assert apply_patch(state, patch(turn)).entities["item_lantern"].placement.position == [5, 0, 5]
    move = {"op": "UPDATE_ENTITY", "entity_id": "item_lantern", "name": None, "placement": {"near": "npc_smith"}}
    lantern = apply_patch(state, patch(move)).entities["item_lantern"]
    assert lantern.placement.position is None and lantern.placement.near == "npc_smith" and lantern.name


def test_quest_steps_and_flags_are_checked():
    from laken_agent.world.apply import validate_world
    from laken_agent.world.schema import WorldState

    world = WorldState.model_validate(
        {
            "zones": {"zz": {"id": "zz", "name": "Z", "biome": "snow"}},
            "entities": {
                "jo": {"id": "jo", "zone_id": "zz", "type": "npc", "name": "Jo"},
                "ski": {"id": "ski", "zone_id": "zz", "type": "item", "name": "Ski"},
            },
            "mechanics": {"lift": {"id": "lift", "name": "riding the lift"}},
            "quests": {
                "skis": {
                    "id": "skis",
                    "title": "Lost skis",
                    "giver": "jo",
                    "steps": [{"kind": "collect", "items": ["ski"]}, {"kind": "use", "target": "lift"}],
                    "requires": ["met_jo"],
                    "sets": ["jo_trusts_you"],
                }
            },
            "dialogues": {
                "hi": {
                    "id": "hi",
                    "entity_id": "jo",
                    "start_node": "aa",
                    "nodes": [
                        {"id": "aa", "speaker": "Jo", "text": "Hi", "choices": [{"text": "Hey", "sets": ["met_jo"]}]}
                    ],
                    "start_when": [{"requires": ["jo_trusts_you"], "node": "aa"}],
                }
            },
        }
    )
    assert validate_world(world) == []
    world.quests["skis"].steps[1].target = "gondola"
    world.quests["skis"].requires = ["ghost_flag"]
    errors = validate_world(world)
    assert any("mechanic 'gondola'" in e for e in errors)
    assert any("flag 'ghost_flag'" in e for e in errors)
    world.quests["skis"].steps = []
    assert any("has no steps" in e for e in validate_world(world))


def test_npc_behavior_is_checked():
    from laken_agent.world.apply import validate_world
    from laken_agent.world.schema import WorldState

    jo = {"id": "jo", "zone_id": "zz", "type": "npc", "name": "Jo"}
    jo["behavior"] = {
        "activity": "patrol",
        "route": ["lift", "lodge"],
        "schedule": [{"from_hour": 18, "at": "lodge"}],
        "reactions": [{"requires": ["storm"], "hidden": True}],
    }
    world = WorldState.model_validate(
        {
            "zones": {"zz": {"id": "zz", "name": "Z", "biome": "snow"}},
            "entities": {
                "jo": jo,
                "lift": {"id": "lift", "zone_id": "zz", "type": "landmark", "name": "Lift"},
                "lodge": {"id": "lodge", "zone_id": "zz", "type": "landmark", "name": "Lodge"},
            },
        }
    )
    errors = validate_world(world)
    assert errors == ["entity 'jo' behavior requires flag 'storm', but no quest or dialogue choice sets it (soft-lock)"]
    world.entities["jo"].behavior.route = ["lift", "cave"]
    assert any("goes to 'cave'" in e for e in validate_world(world))
    world.entities["lift"].behavior = world.entities["jo"].behavior
    assert any("only npcs and creatures" in e for e in validate_world(world))


GOODS = [
    {"op": "SET_ECONOMY", "economy": {"currency": "shillings", "start_money": 15}},
    {"op": "SET_GOOD", "good": {"id": "rod", "name": "Oak rod", "price": 12}},
    {
        "op": "SET_SHOP",
        "shop": {"id": "tackle", "name": "Tackle shop", "keeper": "npc_smith", "stock": [{"good": "rod"}]},
    },
]


def test_shops_need_a_keeper_goods_and_a_currency():
    world = apply_patch(base(), patch(*GOODS))
    assert world.shops["tackle"].stock[0].good == "rod"
    with pytest.raises(PatchError) as e:
        apply_patch(base(), patch(*GOODS[1:]))
    assert "shops and money rewards need the game's currency (SET_ECONOMY)" in e.value.errors
    bad = {"op": "SET_SHOP", "shop": {"id": "xx", "name": "X", "keeper": "item_lantern", "stock": [{"good": "net"}]}}
    with pytest.raises(PatchError) as e:
        apply_patch(world, patch(bad))
    assert "shop 'xx' keeper 'item_lantern' must be an existing npc" in e.value.errors
    assert "shop 'xx' sells 'net', which is not a good (SET_GOOD it first)" in e.value.errors


def test_removing_a_keeper_or_good_updates_shops_and_owned_goods_count_as_flags():
    world = apply_patch(base(), patch(*GOODS))
    assert (
        "tackle"
        not in apply_patch(
            world,
            patch(
                {"op": "REMOVE_ENTITY", "entity_id": "item_lantern"}, {"op": "REMOVE_ENTITY", "entity_id": "npc_smith"}
            ),
        ).shops
    )
    quest = {
        "id": "catch",
        "title": "Big catch",
        "giver": "npc_smith",
        "requires": ["owns_rod"],
        "steps": [{"kind": "talk", "target": "npc_smith"}],
        "reward_money": 5,
    }
    world = apply_patch(world, patch({"op": "ADD_QUEST", "quest": quest}))
    with pytest.raises(PatchError) as e:
        apply_patch(world, patch({"op": "REMOVE_GOOD", "good_id": "rod"}))
    assert any("owns_rod" in err for err in e.value.errors), "nothing sells the rod any more"


def test_updating_only_reactions_keeps_the_routine():
    routine = {
        "activity": "wander",
        "at": "item_lantern",
        "lines": ["Hello"],
        "schedule": [{"from_hour": 8, "at": "item_lantern"}],
    }
    world = apply_patch(base(), patch({"op": "UPDATE_ENTITY", "entity_id": "npc_smith", "behavior": routine}))
    reaction = {"requires": ["helped"], "line": "Thanks!"}
    quest = {"id": "help", "title": "Help", "giver": "npc_smith", "steps": [{"kind": "talk", "target": "npc_smith"}]}
    update = patch(
        {"op": "ADD_QUEST", "quest": {**quest, "sets": ["helped"]}},
        {"op": "UPDATE_ENTITY", "entity_id": "npc_smith", "behavior": {"reactions": [reaction]}},
    )
    stored = WorldPatch.model_validate(update.model_dump(mode="json", exclude_unset=True))  # as the graph keeps drafts
    world = apply_patch(world, stored)
    b = world.entities["npc_smith"].behavior
    assert b.activity == "wander" and b.lines == ["Hello"] and len(b.schedule) == 1 and len(b.reactions) == 1


def test_a_keeper_runs_one_shop():
    second = {
        "op": "SET_SHOP",
        "shop": {"id": "bait", "name": "Bait", "keeper": "npc_smith", "stock": [{"good": "rod"}]},
    }
    with pytest.raises(PatchError) as e:
        apply_patch(base(), patch(*GOODS, second))
    assert "'npc_smith' already runs shop 'tackle'; give shop 'bait' its own keeper" in e.value.errors


def test_travel_points_lead_to_another_zone():
    from laken_agent.world.apply import validate_world

    def world(**door):
        return WorldState.model_validate(
            {
                "zones": {z: {"id": z, "name": z, "biome": "forest"} for z in ("town", "cave")},
                "entities": {"door": {"id": "door", "zone_id": "town", "type": "landmark", "name": "Cave mouth", **door}},
            }
        )

    assert validate_world(world(leads_to="cave")) == []
    assert validate_world(world(leads_to="town")) == ["entity 'door' leads to 'town', not another zone"]
    assert validate_world(world(leads_to="moon")) == ["entity 'door' leads to 'moon', not another zone"]
    assert "only landmarks, props and areas" in validate_world(world(leads_to="cave", type="npc"))[0]


def test_a_travel_point_can_be_unlinked():
    door = {"op": "ADD_ENTITY", "entity": {"id": "door", "zone_id": "cove", "type": "landmark", "name": "Gate"}}
    cave = {"op": "ADD_ZONE", "zone": {"id": "cave", "name": "Cave", "biome": "cave"}}
    linked = apply_patch(base(), patch(cave, door, {"op": "UPDATE_ENTITY", "entity_id": "door", "leads_to": "cave"}))
    assert linked.entities["door"].leads_to == "cave"
    renamed = apply_patch(linked, patch({"op": "UPDATE_ENTITY", "entity_id": "door", "name": "Old gate"}))
    assert renamed.entities["door"].leads_to == "cave"
    unlinked = apply_patch(linked, patch({"op": "UPDATE_ENTITY", "entity_id": "door", "leads_to": None}))
    assert unlinked.entities["door"].leads_to is None
