import argparse
import asyncio
import json
import sys


def _run(coro):
    # psycopg's async driver needs a selector event loop on Windows.
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)


async def _serve(host: str, port: int) -> None:
    import uvicorn

    from .api import create_app

    await uvicorn.Server(uvicorn.Config(create_app(), host=host, port=port)).serve()


async def _seed_props() -> None:
    from .config import Settings
    from .memory.semantic import load_seed_props
    from .runtime import build_pg_runtime

    rt = await build_pg_runtime(Settings())
    try:
        props = load_seed_props()
        await rt.memory.upsert_props(props)
        print(f"Seeded {len(props)} props")
    finally:
        await rt.aclose()


async def _worker() -> None:
    import logging

    from .config import Settings
    from .jobs import run_worker
    from .runtime import build_pg_runtime, gemini_chat, gemini_models

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings()
    llm, embeddings = gemini_models(settings)
    rt = await build_pg_runtime(settings, llm, embeddings)
    try:
        # a whole generated game is long: let the writer answer at length
        rules_llm = gemini_chat(settings, settings.rules_model, max_output_tokens=65536)
        fast_llm = gemini_chat(settings, settings.fast_model)
        await run_worker(rt.repo, rt.jobs, rt.memory.search_props, llm, rules_llm, fast_llm=fast_llm)
    finally:
        await rt.aclose()


async def _eval_build(only: list[str], concurrency: int, out: str) -> None:
    from pathlib import Path

    from .build_eval import BRIEFS, report_json, run
    from .config import Settings
    from .memory.semantic import load_seed_props
    from .runtime import build_memory_runtime, gemini_chat, gemini_models

    settings = Settings()
    llm, embeddings = gemini_models(settings)
    rt = build_memory_runtime(llm, embeddings, settings.max_draft_attempts, gemini_chat(settings, settings.fast_model))
    await rt.memory.upsert_props(load_seed_props())
    names = [b["name"] for b in BRIEFS]
    if unknown := sorted(set(only or []) - set(names)):
        raise SystemExit(f"unknown brief {unknown}: choose from {names}")
    cases = [b for b in BRIEFS if not only or b["name"] in only]
    Path(f"{out}l").unlink(missing_ok=True)
    report = await run(rt, cases, concurrency, partial=f"{out}l")
    Path(out).write_text(report_json(report), encoding="utf-8")
    print(report_json(report["summary"]))


async def _chat(project_id: str | None, name: str) -> None:
    from .config import Settings
    from .runtime import build_pg_runtime
    from .world.brief import CreativeBrief

    rt = await build_pg_runtime(Settings())
    try:
        project_id = project_id or await rt.repo.create_project(name)
        print(f"Project {project_id}. Type /world, /plan, /history, /rollback N, or /quit.")
        brief = await rt.repo.get_brief(project_id)
        if (await rt.repo.get_state(project_id))[0] == 0 and (brief is None or brief.status == "interviewing"):
            print(
                "director> Hi! Before we build anything, let's plan your game together. What's the idea? "
                "Tell me about the world you picture and what the player does there."
            )
        thread_id = None
        while True:
            line = (await asyncio.to_thread(input, "you> ")).strip()
            if not line:
                continue
            if line == "/quit":
                return
            if line == "/world":
                version, state = await rt.repo.get_state(project_id)
                print(f"v{version}", json.dumps(state.model_dump(mode="json", exclude_defaults=True), indent=2))
                continue
            if line == "/plan":
                print((await rt.repo.get_brief(project_id) or CreativeBrief()).render())
                continue
            if line == "/history":
                for v in await rt.repo.history(project_id):
                    print(f"v{v.version}  {v.summary}")
                continue
            if line.startswith("/rollback"):
                version = await rt.repo.rollback(project_id, int(line.split()[1]))
                await rt.reindex_rules(project_id)
                print(f"Now at v{version}")
                continue
            result = await rt.runner.send(project_id, line, thread_id)
            thread_id = result.thread_id
            while True:
                for reply in result.replies:
                    print(f"director> {reply}")
                if result.outcome and result.outcome.get("ops"):
                    print(f"  [saved v{result.outcome['version']}]\n  " + result.outcome["ops"].replace("\n", "\n  "))
                if not result.interrupt:
                    break
                if result.interrupt["type"] == "clarify":
                    prompt = f"director> {result.interrupt['question']}\nyou> "
                else:
                    removed = ", ".join(
                        next(v for k, v in op.items() if k != "op") for op in result.interrupt["destructive_ops"]
                    )
                    prompt = f"director> {result.interrupt['summary']}\nThis removes: {removed}. Apply? [y/N] "
                answer = (await asyncio.to_thread(input, prompt)).strip()
                result = await rt.runner.resume(project_id, thread_id, answer)
    finally:
        await rt.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="laken-agent")
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    sub.add_parser("seed-props", help="load the starter prop library into pgvector")
    sub.add_parser("worker", help="run queued generation jobs")
    ev = sub.add_parser("eval-build", help="plan and build a set of test games with Gemini and report how they did")
    ev.add_argument("--only", nargs="*", default=[], help="brief names to run (default: all)")
    ev.add_argument("--concurrency", type=int, default=3)
    ev.add_argument("--out", default="build_eval.json")
    chat = sub.add_parser("chat", help="chat with the Creative Director in the terminal")
    chat.add_argument("--project", help="existing project id")
    chat.add_argument("--name", default="Untitled world")
    args = parser.parse_args()

    if args.cmd == "serve":
        _run(_serve(args.host, args.port))
    elif args.cmd == "seed-props":
        _run(_seed_props())
    elif args.cmd == "worker":
        _run(_worker())
    elif args.cmd == "eval-build":
        _run(_eval_build(args.only, args.concurrency, args.out))
    else:
        _run(_chat(args.project, args.name))
