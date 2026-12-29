"""What is open in the panel (`about`) and opening a page (`panel_open`).

Only known pages and ids that actually exist in their stores are accepted. Screen text, form
contents and free-form URLs are never accepted."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from armlab import evaluation, training
from armlab.agent.conflict import RuntimeConflict
from armlab.assistant.registry import Answer, Tool, ToolError
from armlab.jobs import mask_keys
from armlab.sim.scenefile import SceneError
from armlab.sim.scenestore import SceneNotFound, SceneStore

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime
    from armlab.jobs.manager import JobManager

PageName = Literal[
    "home",
    "operate",
    "record",
    "run",
    "datasets",
    "training",
    "scenes",
    "activity",
    "diagnostics",
    "settings",
]
PAGES = frozenset(PageName.__args__)
_ABOUT_KEYS = frozenset({"page", "id", "episode"})
# Strict safe token: no whitespace, newlines, brackets or control characters.
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}")


def _safe(value: Any, page: str = "") -> str | None:
    if not isinstance(value, str) or mask_keys(value) != value:
        return None
    # A dataset from the Hub is called "user/name".
    parts = value.split("/", 1) if page == "datasets" else [value]
    return value if all(_SAFE_ID.fullmatch(part) for part in parts) else None


def _datasets(runtime: AgentRuntime) -> list[dict[str, Any]]:
    try:
        return runtime.datasets()
    except RuntimeConflict:
        return []


def _find_dataset(runtime: AgentRuntime, raw_id: str) -> dict[str, Any] | None:
    rows = _datasets(runtime)
    for row in rows:
        if row.get("dataset_id") == raw_id:
            return row
    by_name = [row for row in rows if row.get("name") == raw_id]
    return by_name[0] if len(by_name) == 1 else None


def _has_scene(name: str) -> bool:
    try:
        SceneStore().get(name)
        return True
    except (SceneNotFound, SceneError, ValueError):
        return False


def _has_training(run_id: str) -> bool:
    try:
        training.RunStore().get(run_id)
        return True
    except (KeyError, ValueError, OSError):
        return False


def _has_round(round_id: str) -> bool:
    try:
        evaluation.read(round_id)
        return True
    except (KeyError, ValueError, OSError):
        return False


def _has_job(jobs: JobManager | None, job_id: str) -> bool:
    if jobs is None:
        return False
    return any(row.get("id") == job_id for row in jobs.store.list())


def _resolve_id(
    page: str, raw_id: Any, runtime: AgentRuntime, jobs: JobManager | None
) -> tuple[str | None, dict[str, Any] | None]:
    """Return `(safe_id, dataset_row)` if `raw_id` exists in `page`'s store, else `(None, None)`."""
    if not isinstance(raw_id, str) or not raw_id:
        return None, None
    if page == "datasets":
        row = _find_dataset(runtime, raw_id)
        if row is None:
            return None, None
        return _safe(row.get("name"), page), row
    clean = _safe(raw_id)
    if clean is None:
        return None, None
    if page == "training":
        return (clean, None) if _has_training(clean) else (None, None)
    if page in ("scenes", "operate"):
        return (clean, None) if _has_scene(clean) else (None, None)
    if page == "run":
        return (clean, None) if (_has_training(clean) or _has_round(clean)) else (None, None)
    if page == "activity":
        return (clean, None) if _has_job(jobs, clean) else (None, None)
    return None, None


def resolve_about(
    raw: Any, runtime: AgentRuntime, jobs: JobManager | None = None
) -> dict[str, Any] | None:
    """Validate and resolve `about` from a chat message request.

    Raises ValueError for unknown pages, non-objects, or unexpected fields (e.g. screen text).
    Drops missing/stale or unsafe item ids so the person's message still goes through.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("Screen context must be an object.")
    if extra := set(raw.keys()) - _ABOUT_KEYS:
        raise ValueError(f"Unknown screen context field: {sorted(extra)[0]!r}.")
    page = raw.get("page")
    if not isinstance(page, str) or page not in PAGES:
        raise ValueError("Unknown page.")
    resolved_id, dataset_row = _resolve_id(page, raw.get("id"), runtime, jobs)
    out: dict[str, Any] = {"page": page}
    if resolved_id is not None:
        out["id"] = resolved_id
        episode = raw.get("episode")
        if page == "datasets" and isinstance(episode, int) and not isinstance(episode, bool):
            total = dataset_row.get("episodes") if dataset_row else None
            if episode >= 1 and (not isinstance(total, int) or episode <= total):
                out["episode"] = episode
    return out


def about_line(about: dict[str, Any] | None) -> str | None:
    """Single fixed-format context line for the model; unsafe ids are dropped."""
    if not isinstance(about, dict):
        return None
    page = about.get("page")
    if not isinstance(page, str) or page not in PAGES:
        return None
    parts = [page]
    item = _safe(about.get("id"), page)
    if item is not None:
        parts.append(item)
        episode = about.get("episode")
        if (
            page == "datasets"
            and isinstance(episode, int)
            and not isinstance(episode, bool)
            and episode >= 1
        ):
            parts.extend(["episode", str(episode)])
    return f"[Open in the panel: {' '.join(parts)}]"


OPENS = (
    "The page opens in the tab of the person, unless something there is not saved or a recording "
    "goes on. The link to it stays in the chat."
)


class OpenPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: PageName = Field(description="The panel page to open.")
    id: str | None = Field(
        default=None,
        max_length=120,
        description="Optional dataset name, training id, scene name, round id, or job id to open.",
    )
    episode: int | None = Field(
        default=None,
        ge=1,
        description="Optional 1-based episode number when opening a dataset.",
    )


def _page_link(
    args: OpenPage, runtime: AgentRuntime, jobs: JobManager | None
) -> tuple[str, str | None]:
    page, raw_id = args.page, args.id
    if raw_id is None:
        if args.episode is not None:
            raise ToolError("An episode number needs a dataset id.")
        return f"/#/{page}", None
    if page == "datasets":
        row = _find_dataset(runtime, raw_id)
        if row is None:
            raise ToolError("There is no such dataset. Ask dataset_list for the names.")
        ds_id = quote(str(row["dataset_id"]), safe="")
        if args.episode is not None:
            total = row.get("episodes")
            if isinstance(total, int) and args.episode > total:
                raise ToolError(f"This dataset only has {total} episodes.")
            return f"/#/datasets/{ds_id}/episodes/{args.episode}", row.get("name")
        return f"/#/datasets/{ds_id}", row.get("name")
    if args.episode is not None:
        raise ToolError("Only a dataset page can open an episode.")
    clean = _safe(raw_id)
    if clean is None:
        raise ToolError("That id is not valid.")
    if page == "training":
        if not _has_training(clean):
            raise ToolError("There is no such training. Ask training_list for the ids.")
        return f"/#/training/run/{quote(clean, safe='')}", clean
    if page == "scenes":
        if not _has_scene(clean):
            raise ToolError("There is no such scene. Ask scene_list for the names.")
        return f"/#/scenes/{quote(clean, safe='')}", clean
    if page == "run":
        if _has_training(clean):
            return f"/#/run/{quote(clean, safe='')}", clean
        if _has_round(clean):
            return f"/#/run/round/{quote(clean, safe='')}", clean
        raise ToolError("There is no such model or round.")
    if page == "activity":
        if not _has_job(jobs, clean):
            raise ToolError("There is no such job.")
        return f"/#/activity/{quote(clean, safe='')}", clean
    raise ToolError(f'The "{page}" page does not take an id.')


def tools(runtime: AgentRuntime, jobs: JobManager | None) -> list[Tool]:
    def panel_open(args: OpenPage) -> Answer:
        link, resolved = _page_link(args, runtime, jobs)
        return Answer(
            {"page": args.page, "id": resolved, "episode": args.episode, "next": OPENS},
            link=link,
            note=f"open {args.page}" + (f" {resolved}" if resolved else ""),
        )

    return [
        Tool(
            name="panel_open",
            description=(
                "Open a page in this tab of the panel when the person asks to open or go to it. "
                "Do not call unless asked. Pass a known page name and optional existing id."
            ),
            args=OpenPage,
            access="look",
            run=panel_open,
            read_only=True,
            panel_only=True,
        )
    ]
