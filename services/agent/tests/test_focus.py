from laken_agent.world.focus import focus_world
from laken_agent.world.schema import WorldState


def town(shops: int) -> WorldState:
    entities = {
        "area_harbour": {
            "id": "area_harbour",
            "zone_id": "town",
            "type": "area",
            "name": "Harbour",
            "description": "docks",
        }
    }
    goods, stores = {}, {}
    for i in range(shops):
        keeper = f"npc_keeper_{i}"
        entities[keeper] = {
            "id": keeper,
            "zone_id": "town",
            "type": "npc",
            "name": f"Keeper {i}",
            "description": "runs a stall " + "with crates of goods " * 20,
            "placement": {"near": "area_harbour"},
        }
        goods[f"good_{i}"] = {"id": f"good_{i}", "name": f"Ware {i}", "price": 3}
        stores[f"shop_{i}"] = {
            "id": f"shop_{i}",
            "name": f"Stall {i}",
            "keeper": keeper,
            "stock": [{"good": f"good_{i}"}],
        }
    stores["shop_0"]["name"] = "Tackle shop"
    goods["good_0"]["name"] = "Oak rod"
    return WorldState.model_validate(
        {
            "zones": {"town": {"id": "town", "name": "Town", "biome": "coast"}},
            "entities": entities,
            "goods": goods,
            "shops": stores,
            "economy": {"currency": "shillings"},
        }
    )


def test_a_small_world_is_sent_whole():
    assert '"shop_1"' in focus_world(town(3), "make the oak rod cheaper")


def test_a_big_world_shows_in_full_only_what_the_request_is_about():
    text = focus_world(town(60), "make the oak rod cheaper")
    shown, rest = text.split("\n\nAlso in the world")
    assert '"good_0"' in shown and '"shop_0"' in shown  # named, and the shop that stocks it
    assert '"npc_keeper_0"' in shown and "shillings" in shown  # the shop's keeper, and the economy
    assert '"shop_7"' not in shown and "- shop shop_7: Stall 7" in rest
    assert len(text) < len(focus_world(town(60), "what is in my game?")) / 3


def test_a_chat_topic_is_shown_in_full():
    shown = focus_world(town(60), "make it busier", ids={"shop_9"}).split("\n\nAlso")[0]
    assert '"shop_9"' in shown and '"npc_keeper_9"' in shown and '"shop_8"' not in shown
