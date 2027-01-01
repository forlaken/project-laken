"""How far each running world build has got, for the studio to show while it waits on the build."""

_builds: dict[str, dict[str, dict[str, str]]] = {}


def plan(project_id: str, steps: list[tuple[str, str]]) -> None:
    """The build's steps in order as (id, label); steps already under way keep their status."""
    was = _builds.get(project_id, {})
    _builds[project_id] = {i: was.get(i, {"name": label, "status": "waiting"}) for i, label in steps}


def report(project_id: str, step: str, status: str) -> None:
    if (s := _builds.get(project_id, {}).get(step)) is not None:
        s["status"] = status


def clear(project_id: str) -> None:
    _builds.pop(project_id, None)


def of(project_id: str) -> list[dict[str, str]]:
    return [dict(s) for s in _builds.get(project_id, {}).values()]
