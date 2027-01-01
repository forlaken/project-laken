from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    Column,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.ext.asyncio import AsyncEngine

PROJECTION_TABLES = ("zones", "entities", "quests", "dialogues", "rules")


class Tables:
    def __init__(self, embedding_dim: int):
        self.embedding_dim = embedding_dim
        md = self.metadata = MetaData()
        self.projects = Table(
            "projects",
            md,
            Column("id", Text, primary_key=True),
            Column("name", Text, nullable=False),
            Column("current_version", Integer, nullable=False, server_default="0"),
            Column("owner_id", Text, index=True),
            Column("created_at", DateTime(timezone=True), server_default=func.now()),
        )
        self.users = Table(
            "users",
            md,
            Column("id", Text, primary_key=True),
            Column("email", Text),
            Column("name", Text),
            Column("created_at", DateTime(timezone=True), server_default=func.now()),
        )
        self.world_versions = Table(
            "world_versions",
            md,
            Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            Column("version", Integer, nullable=False),
            Column("summary", Text, nullable=False),
            Column("patch", JSONB),
            Column("snapshot", JSONB, nullable=False),
            Column("brief", JSONB),
            Column("created_at", DateTime(timezone=True), server_default=func.now()),
            PrimaryKeyConstraint("project_id", "version"),
        )
        self.projections = {
            name: Table(
                f"world_{name}",
                md,
                Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
                Column("id", Text, nullable=False),
                Column("data", JSONB, nullable=False),
                PrimaryKeyConstraint("project_id", "id"),
            )
            for name in PROJECTION_TABLES
        }
        self.project_briefs = Table(
            "project_briefs",
            md,
            Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
            Column("data", JSONB, nullable=False),
            Column("updated_at", DateTime(timezone=True), server_default=func.now(), onupdate=func.now()),
        )
        self.chats = Table(
            "chats",
            md,
            Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            Column("thread_id", Text, nullable=False),
            Column("title", Text, nullable=False),
            Column("created_at", DateTime(timezone=True), server_default=func.now()),
            PrimaryKeyConstraint("project_id", "thread_id"),
        )
        self.generation_jobs = Table(
            "generation_jobs",
            md,
            Column("id", Text, primary_key=True),
            Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
            Column("world_version", Integer, nullable=False),
            Column("status", Text, nullable=False),
            Column("error", Text),
            Column("manifest", JSONB),
            Column("created_at", DateTime(timezone=True), nullable=False),
            Column("finished_at", DateTime(timezone=True)),
        )
        self.rule_embeddings = Table(
            "rule_embeddings",
            md,
            Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            Column("rule_id", Text, nullable=False),
            Column("category", Text, nullable=False),
            Column("text", Text, nullable=False),
            Column("embedding", Vector(embedding_dim), nullable=False),
            PrimaryKeyConstraint("project_id", "rule_id"),
        )
        self.art_versions = Table(
            "art_versions",
            md,
            Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            Column("version", Integer, nullable=False),
            Column("summary", Text, nullable=False, server_default=""),
            Column("snapshot", JSONB, nullable=False),
            Column("created_at", DateTime(timezone=True), server_default=func.now()),
            PrimaryKeyConstraint("project_id", "version"),
        )
        self.art_files = Table(
            "art_files",
            md,
            Column("id", Text, primary_key=True),
            Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
            Column("mime", Text, nullable=False),
            Column("data", LargeBinary, nullable=False),
            Column("created_at", DateTime(timezone=True), server_default=func.now()),
        )
        # Not tied to a project: the shared asset library outlives the game a look was first made for.
        self.library_assets = Table(
            "library_assets",
            md,
            Column("id", Text, primary_key=True),
            Column("kind", Text, nullable=False, index=True),
            Column("style", Text, nullable=False),
            Column("description", Text, nullable=False),
            Column("cost", Float),
            Column("style_embedding", Vector(embedding_dim), nullable=False),
            Column("embedding", Vector(embedding_dim), nullable=False),
            Column("family", Text),
            Column("item", Text),
            Column("item_embedding", Vector(embedding_dim)),
            Column("concept", LargeBinary, nullable=False),
            Column("concept_mime", Text, nullable=False),
            Column("model", LargeBinary, nullable=False),
            Column("created_at", DateTime(timezone=True), server_default=func.now()),
        )
        self.props = Table(
            "props",
            md,
            Column("id", Text, primary_key=True),
            Column("name", Text, nullable=False),
            Column("description", Text, nullable=False),
            Column("tags", ARRAY(Text), nullable=False, server_default="{}"),
            Column("asset_url", Text),
            Column("triangle_count", Integer),
            Column("search_text", Text, nullable=False),
            Column("tsv", TSVECTOR, Computed("to_tsvector('english', search_text)", persisted=True)),
            Column("embedding", Vector(embedding_dim), nullable=False),
        )

    async def create_all(self, engine: AsyncEngine) -> None:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.run_sync(self.metadata.create_all)
            await conn.execute(text("ALTER TABLE world_versions ADD COLUMN IF NOT EXISTS brief JSONB"))
            # Databases from before plan snapshots: give each project's current version its saved plan.
            await conn.execute(
                text(
                    "UPDATE world_versions wv SET brief = pb.data FROM projects p, project_briefs pb "
                    "WHERE wv.brief IS NULL AND p.id = wv.project_id AND wv.version = p.current_version "
                    "AND pb.project_id = p.id"
                )
            )
            await conn.execute(text("ALTER TABLE projects ADD COLUMN IF NOT EXISTS owner_id TEXT"))
            for column in ("family TEXT", "item TEXT", f"item_embedding vector({self.embedding_dim})"):
                await conn.execute(text(f"ALTER TABLE library_assets ADD COLUMN IF NOT EXISTS {column}"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_projects_owner_id ON projects (owner_id)"))
