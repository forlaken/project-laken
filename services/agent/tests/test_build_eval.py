from fakes import ScriptedLLM
from test_planning import AREA, CORE, DRAFT, FULL, QUESTS, runtime

from laken_agent.build_eval import kind, run
from laken_agent.world.brief import PlanTurn, WorldDraft
from laken_agent.world.schema import WorldPatch


def test_errors_of_one_kind_count_together():
    a = kind("entity 'town_3_innkeeper' references unknown dialogue 'town_3_dialogue_innkeeper'")
    assert a == kind("entity 'bram' references unknown dialogue 'diag_x'") == "entity X references unknown dialogue X"


async def test_the_eval_reports_each_build_and_the_errors_its_steps_hit():
    llm = ScriptedLLM(
        {
            PlanTurn: [PlanTurn(**FULL, summarized=True, reply="Plan..."), PlanTurn(ready_to_build=True, reply="!")],
            WorldDraft: [DRAFT],
            WorldPatch: [CORE, AREA, {**QUESTS, "ops": []}, QUESTS],
        }
    )
    report = await run(runtime(llm), [{"name": "lake", "brief": "everything"}], concurrency=1)
    summary = report["summary"]
    assert summary["built"] == 1 and summary["failed_attempts_by_step"] == {"quests": 1}
    assert any("WorldPatch schema" in k for k in summary["error_kinds"])
