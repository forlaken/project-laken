import contextlib
import logging
from dataclasses import dataclass, field
from typing import Any

from langchain_core.embeddings import Embeddings
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy.ext.asyncio import create_async_engine

from .art import ArtStore, InMemoryArtStore, PgArtStore
from .config import Settings
from .db import Tables
from .graph.build import AgentDeps, build_graph
from .graph.runner import AgentRunner
from .jobs import InMemoryJobStore, JobStore, PgJobStore
from .library import AssetLibrary, InMemoryAssetLibrary, PgAssetLibrary
from .memory.semantic import InMemorySemanticMemory, PgSemanticMemory, SemanticMemory
from .world.pg import PgWorldRepo
from .world.repo import InMemoryWorldRepo, WorldRepo


@dataclass
class Runtime:
    repo: WorldRepo
    memory: SemanticMemory
    runner: AgentRunner
    jobs: JobStore
    stack: contextlib.AsyncExitStack
    art: ArtStore = field(default_factory=InMemoryArtStore)
    library: AssetLibrary | None = None
    artist: Any = None  # art.Artist, made from the settings on first use

    async def reindex_rules(self, project_id: str) -> None:
        """Sync semantic rule memory with the current world version (e.g. after a rollback)."""
        _, world = await self.repo.get_state(project_id)
        try:
            await self.memory.index_rules(project_id, list(world.rules.values()))
        except Exception:  # the rollback is already saved; a stale index must not report it as failed
            logging.getLogger(__name__).warning("rule re-indexing failed for %s", project_id, exc_info=True)

    async def aclose(self) -> None:
        await self.stack.aclose()


def gemini_chat(settings: Settings, model: str, **options):
    """A Gemini chat model using the service's key, retries and temperature, plus `options` such as max_output_tokens."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    key = settings.resolved_gemini_key()
    if not key:
        raise RuntimeError("Set GEMINI_API_KEY (or LAKEN_GEMINI_API_KEY) to use Gemini")
    extra = {} if settings.chat_temperature is None else {"temperature": settings.chat_temperature}
    from .usage import UsageCounter

    counter = [UsageCounter(model)]
    return ChatGoogleGenerativeAI(model=model, google_api_key=key, max_retries=3, callbacks=counter, **extra, **options)


def gemini_models(settings: Settings):
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    llm = gemini_chat(settings, settings.chat_model, max_output_tokens=settings.chat_max_output_tokens)
    embeddings = GoogleGenerativeAIEmbeddings(
        model=settings.embedding_model,
        google_api_key=settings.resolved_gemini_key(),
        output_dimensionality=settings.embedding_dim,
    )
    return llm, embeddings


async def build_pg_runtime(
    settings: Settings, llm=None, embeddings: Embeddings | None = None, fast_llm=None
) -> Runtime:
    if llm is None or embeddings is None:
        default_llm, default_embeddings = gemini_models(settings)
        llm, embeddings = llm or default_llm, embeddings or default_embeddings
    stack = contextlib.AsyncExitStack()
    engine = create_async_engine(settings.sqlalchemy_url)
    stack.push_async_callback(engine.dispose)
    tables = Tables(settings.embedding_dim)
    await tables.create_all(engine)
    checkpointer = await stack.enter_async_context(AsyncPostgresSaver.from_conn_string(settings.database_url))
    await checkpointer.setup()
    repo = PgWorldRepo(engine, tables)
    memory = PgSemanticMemory(engine, tables, embeddings)
    jobs = PgJobStore(engine, tables)
    deps = AgentDeps(
        llm=llm,
        repo=repo,
        memory=memory,
        max_draft_attempts=settings.max_draft_attempts,
        fast_llm=fast_llm or (gemini_chat(settings, settings.fast_model) if settings.resolved_gemini_key() else llm),
        current_game=jobs.current_game,
    )
    return Runtime(
        repo,
        memory,
        AgentRunner(build_graph(deps, checkpointer)),
        jobs,
        stack,
        PgArtStore(engine, tables),
        PgAssetLibrary(engine, tables, embeddings),
    )


def build_memory_runtime(llm, embeddings: Embeddings, max_draft_attempts: int = 3, fast_llm=None) -> Runtime:
    repo = InMemoryWorldRepo()
    memory = InMemorySemanticMemory(embeddings)
    jobs = InMemoryJobStore()
    deps = AgentDeps(
        llm=llm,
        repo=repo,
        memory=memory,
        max_draft_attempts=max_draft_attempts,
        fast_llm=fast_llm,
        current_game=jobs.current_game,
    )
    runner = AgentRunner(build_graph(deps, InMemorySaver()))
    return Runtime(repo, memory, runner, jobs, contextlib.AsyncExitStack(), library=InMemoryAssetLibrary(embeddings))
