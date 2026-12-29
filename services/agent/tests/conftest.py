import asyncio
import sys

if sys.platform == "win32":
    # psycopg's async driver needs a selector event loop on Windows.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
