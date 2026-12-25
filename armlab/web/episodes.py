"""Read-only views of recorded episodes (docs/protocol.md). The client names a dataset by its id,
never by a path."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

import anyio
import anyio.to_thread
from fastapi import FastAPI, Query, Response
from fastapi.responses import FileResponse, JSONResponse

from armlab import episodes, paths
from armlab.agent.runtime import AgentRuntime, RuntimeConflict
from armlab.clips import ClipMaker
from armlab.episodes import EpisodeError
from armlab.recording import DatasetConflict

log = logging.getLogger(__name__)
_NO_STORE = {"Cache-Control": "no-store"}
READERS = 2  # at once, in threads of their own: the other routes keep theirs


def add_routes(app: FastAPI, runtime: AgentRuntime) -> ClipMaker:
    """The caller closes the answer when the agent stops."""
    clips = ClipMaker(paths.state_dir() / "clips", lambda: runtime.recording_dataset() is not None)
    readers = anyio.CapacityLimiter(READERS)

    def json(content: dict, status: int = 200) -> Response:
        return JSONResponse(content, status_code=status, headers=_NO_STORE)

    async def answer(dataset_id: str, read: Callable[[Path], Response]) -> Response:
        try:
            return await anyio.to_thread.run_sync(
                lambda: read(runtime.dataset_path(dataset_id)), limiter=readers
            )
        except FileNotFoundError:
            return json({"error": "No such dataset. Reload the list."}, 404)
        except (DatasetConflict, RuntimeConflict) as exc:
            return json({"error": str(exc)}, 409)
        except EpisodeError as exc:
            return json({"error": str(exc)}, 400)
        except OSError as exc:
            log.warning("reading an episode failed: %s", exc)
            return json({"error": "The dataset could not be read."}, 500)

    @app.get("/api/episodes")
    async def list_episodes(
        dataset_id: str, offset: int = Query(0, ge=0), around: int | None = None
    ) -> Response:
        return await answer(
            dataset_id, lambda root: json(episodes.list_episodes(root, offset, around=around))
        )

    @app.get("/api/episodes/{index}")
    async def episode(index: int, dataset_id: str) -> Response:
        return await answer(dataset_id, lambda root: json(episodes.episode_detail(root, index)))

    @app.get("/api/episodes/{index}/frames")
    async def frames(index: int, dataset_id: str) -> Response:
        def read(root: Path) -> Response:
            return Response(
                episodes.episode_frames(root, index), 200, _NO_STORE, "application/octet-stream"
            )

        return await answer(dataset_id, read)

    @app.get("/api/episodes/{index}/clip")
    async def clip(index: int, dataset_id: str, camera: str) -> Response:
        def read(root: Path) -> Response:
            made = clips.ask(dataset_id, episodes.video_segment(root, index, camera))
            if made is None:
                return json({"preparing": True}, 202)
            return FileResponse(made, media_type="video/mp4", headers=_NO_STORE)

        return await answer(dataset_id, read)

    return clips
