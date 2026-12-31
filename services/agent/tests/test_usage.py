from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from laken_agent.usage import UsageCounter, counting


async def test_tokens_are_counted_per_model_inside_counting_only():
    usage = {
        "input_tokens": 100,
        "output_tokens": 40,
        "total_tokens": 140,
        "input_token_details": {"cache_read": 60},
        "output_token_details": {"reasoning": 30},
    }
    llm = GenericFakeChatModel(
        messages=iter([AIMessage("a", usage_metadata=usage)] * 3), callbacks=[UsageCounter("neon")]
    )
    await llm.ainvoke("outside")
    with counting() as tokens:
        await llm.ainvoke("one")
        await llm.ainvoke("two")
    assert tokens == {"neon": {"calls": 2, "input": 200, "cached": 120, "output": 80, "reasoning": 60}}
