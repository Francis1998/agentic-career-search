"""Source configuration routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from autoapply_agent.api.deps import get_session
from autoapply_agent.db.models import SQLITE_MAX_INTEGER, SourceConfig
from autoapply_agent.schemas.source_configs import (
    DetectedBoard,
    DetectionEvidence,
    ExistingSource,
    SourceConfigCreate,
    SourceConfigRead,
    SourceConfigUpdate,
    SourceCreateBody,
    SourceDetectRequest,
    SourceDetectResponse,
)
from autoapply_agent.services.read_queries import list_source_configs as query_source_configs
from autoapply_agent.services.source_detection import (
    Board,
    Detection,
    InvalidLinkError,
    board_keys,
    detect,
    suggest_name,
)

router = APIRouter(prefix="/source-configs", tags=["source-configs"])


@router.post("", response_model=SourceConfigRead, status_code=status.HTTP_201_CREATED)
async def create_source_config(
    payload: SourceConfigCreate,
    session: AsyncSession = Depends(get_session),
) -> SourceConfig:
    """Create a source configuration record.

    Args:
        payload: Create payload.
        session: Request-scoped async session.

    Returns:
        Created source config.
    """

    source_config = SourceConfig(
        name=payload.name,
        source_type=payload.source_type.value,
        base_url=str(payload.base_url),
        enabled=payload.enabled,
        timeout_seconds=payload.timeout_seconds,
    )
    session.add(source_config)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="source config with this name already exists",
        ) from exc
    await session.refresh(source_config)
    return source_config


@router.post("/detect", response_model=SourceDetectResponse)
async def detect_source_config(
    payload: SourceDetectRequest,
    session: AsyncSession = Depends(get_session),
) -> SourceDetectResponse:
    """Work out the source type and base URL from a careers link. Creates nothing.

    The link is read as text: no request is made to it, and its query string is neither
    returned, stored nor logged.

    Args:
        payload: The pasted link.
        session: Request-scoped async session.

    Returns:
        The boards the link names, each with a body for ``POST /source-configs``.
    """

    try:
        detection = detect(payload.url)
    except InvalidLinkError as exc:
        # Without "input": the refused link can hold a password or a token.
        raise RequestValidationError(
            [{"type": "link_invalid", "loc": ("body", "url"), "msg": str(exc)}]
        ) from None
    sources = await query_source_configs(session) if detection.boards else []
    candidates = [_detected_board(board, sources) for board in detection.boards]
    return SourceDetectResponse(
        status=("ambiguous" if len(candidates) > 1 else "detected")
        if candidates
        else "not_detected",
        message=_detection_message(detection, candidates),
        candidates=candidates,
    )


def _detected_board(board: Board, sources: list[SourceConfig]) -> DetectedBoard:
    """Describe a detected board next to the sources that are already configured."""

    existing = [
        ExistingSource.model_validate(source)
        for source in sources
        if source.source_type == board.source_type.value
        and board.key in board_keys(source.base_url)
    ]
    name = suggest_name(board, [source.name for source in sources])
    return DetectedBoard(
        source_type=board.source_type,
        system=board.system,
        base_url=board.base_url,
        suggested_name=name,
        decided_by=[DetectionEvidence.model_validate(item) for item in board.decided_by],
        warning=board.warning,
        existing_sources=existing,
        create_body=None
        if existing
        else SourceCreateBody(name=name, source_type=board.source_type, base_url=board.base_url),
    )


def _detection_message(detection: Detection, candidates: list[DetectedBoard]) -> str:
    """Say in one or two sentences what was found and what to do next."""

    if len(candidates) > 1:
        return f"The link names {len(candidates)} boards. Choose one; nothing was created."
    if candidates:
        board = candidates[0]
        if board.existing_sources:
            source = board.existing_sources[0]
            state = "" if source.enabled else ", which is disabled"
            return f"This {board.system} board is already configured as source {source.id}{state}."
        return f"This board runs on {board.system}. Send create_body to POST /source-configs."
    if detection.system is not None:
        return (
            f"{detection.host} belongs to {detection.system.label}, but the link does not name "
            f"a company board. Expected a link like {detection.system.form}"
        )
    return (
        f"{detection.host} is not a board address this endpoint knows. If it is the company's "
        "own domain, the link alone does not say which system runs it: open one job there and "
        "look for the address of the board behind it (docs/guides/SOURCE_DETECTION_GUIDE.md)."
    )


@router.get("", response_model=list[SourceConfigRead])
async def list_source_configs(session: AsyncSession = Depends(get_session)) -> list[SourceConfig]:
    """List source configs.

    Args:
        session: Request-scoped async session.

    Returns:
        Source config list.
    """

    return await query_source_configs(session)


@router.get("/{source_config_id}", response_model=SourceConfigRead)
async def get_source_config(
    source_config_id: Annotated[int, Path(ge=1, le=SQLITE_MAX_INTEGER)],
    session: AsyncSession = Depends(get_session),
) -> SourceConfig:
    """Get source config by id.

    Args:
        source_config_id: Source config identifier.
        session: Request-scoped async session.

    Returns:
        Source config model.
    """

    source_config = await session.get(SourceConfig, source_config_id)
    if source_config is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source config not found")
    return source_config


@router.patch("/{source_config_id}", response_model=SourceConfigRead)
async def update_source_config(
    source_config_id: Annotated[int, Path(ge=1, le=SQLITE_MAX_INTEGER)],
    payload: SourceConfigUpdate,
    session: AsyncSession = Depends(get_session),
) -> SourceConfig:
    """Patch source config attributes.

    Args:
        source_config_id: Source config identifier.
        payload: Update payload.
        session: Request-scoped async session.

    Returns:
        Updated source config model.
    """

    source_config = await session.get(SourceConfig, source_config_id)
    if source_config is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source config not found")

    if payload.name is not None:
        source_config.name = payload.name
    if payload.base_url is not None:
        source_config.base_url = str(payload.base_url)
    if payload.enabled is not None:
        source_config.enabled = payload.enabled
    if payload.timeout_seconds is not None:
        source_config.timeout_seconds = payload.timeout_seconds

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="source config with this name already exists",
        ) from exc

    await session.refresh(source_config)
    return source_config
