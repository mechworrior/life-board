"""Photo routes of an item; included in the library router (routes.py)."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlmodel import Session, col, func, select

from lifeboard.core.db import get_session
from lifeboard.core.writes import write_transaction
from lifeboard.plugins.library import photos
from lifeboard.plugins.library.models import (
    LibraryItem,
    LibraryPhoto,
    PhotoList,
    PhotoOrderIn,
    PhotoOut,
)

router = APIRouter()
SessionDep = Annotated[Session, Depends(get_session)]

# A multipart envelope around the file: boundary lines and part headers.
ENVELOPE = 16 * 1024
FIELD = "file"
ID_FIELD = "id"  # optional: the photo's id, chosen by the device (an offline queue sends it again)


def photo_url(photo_id: str) -> str:
    return f"/api/library/photos/{photo_id}"


def to_photo_out(row: LibraryPhoto) -> PhotoOut:
    return PhotoOut(
        id=row.id,
        item_id=row.item_id,
        url=photo_url(row.id),
        content_type=row.content_type,
        width=row.width,
        height=row.height,
        bytes=row.bytes,
        sort_order=row.sort_order,
        created_at=row.created_at,
    )


def _live_photos(item_id: str):  # noqa: ANN202
    return (
        select(LibraryPhoto)
        .where(LibraryPhoto.item_id == item_id, col(LibraryPhoto.deleted_at).is_(None))
        .order_by(col(LibraryPhoto.sort_order), col(LibraryPhoto.created_at), col(LibraryPhoto.id))
    )


async def _read_upload(request: Request) -> tuple[bytes, str | None]:
    """The one file of a multipart body, at most MAX_BYTES, before anything is kept; and the
    photo id the device chose, if it sent one (a UUID, else 422)."""
    if not (request.headers.get("content-type") or "").lower().startswith("multipart/form-data"):
        raise HTTPException(status_code=415, detail="send the photo as multipart/form-data")
    declared = request.headers.get("content-length", "")
    if not declared.isdigit():
        raise HTTPException(status_code=411, detail="Content-Length is required")
    if int(declared) > photos.MAX_BYTES + ENVELOPE:
        raise HTTPException(status_code=413, detail="the photo is too large (8 MB at most)")
    async with request.form(max_files=1, max_fields=4, max_part_size=1024) as form:
        upload = form.get(FIELD)
        if upload is None or isinstance(upload, str):
            raise HTTPException(status_code=422, detail=f"send the photo in the field {FIELD!r}")
        data = await upload.read(photos.MAX_BYTES + 1)
        chosen = form.get(ID_FIELD)
    if len(data) > photos.MAX_BYTES:
        raise HTTPException(status_code=413, detail="the photo is too large (8 MB at most)")
    if chosen is None:
        return data, None
    try:
        if not isinstance(chosen, str) or len(chosen) != 36:
            raise ValueError
        return data, str(uuid.UUID(chosen))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{ID_FIELD!r} must be a UUID") from None


@router.post(
    "/items/{item_id}/photos",
    response_model=PhotoOut,
    status_code=201,
    responses={200: {"model": PhotoOut, "description": "The photo was already added (same id)."}},
    # The body is read by hand (see _read_upload), so the schema is stated here.
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": [FIELD],
                        "properties": {
                            FIELD: {"type": "string", "format": "binary"},
                            ID_FIELD: {"type": "string", "format": "uuid"},
                        },
                    }
                }
            },
        }
    },
)
async def upload_photo(
    item_id: uuid.UUID, request: Request, response: Response, session: SessionDep
) -> PhotoOut:
    """Add one photo (multipart, field `file`, a JPEG, PNG or WebP of at most 8 MB). The type
    is read from the bytes. The same bytes twice are one file with two rows.

    With the optional field `id` (a UUID chosen by the device) the upload is safe to repeat: the
    same id with the same bytes for the same item answers 200 with the photo that is already
    there (also if it has been deleted since; it is not brought back), and adds nothing. The same
    id with other bytes, or for another item, is 409."""
    key = str(item_id)
    data, chosen = await _read_upload(request)
    try:
        found = photos.sniff(data)
    except photos.NotAnImage as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    now = datetime.now(UTC)
    with write_transaction(session):
        item = session.get(LibraryItem, key)
        if item is None or item.deleted_at is not None:
            raise HTTPException(status_code=404, detail="item not found")
        if chosen is not None and (same := session.get(LibraryPhoto, chosen)) is not None:
            if same.item_id != key or same.file != photos.file_name(data, found.content_type):
                raise HTTPException(
                    status_code=409, detail="this photo id was used for another photo"
                )
            response.status_code = 200
            return to_photo_out(same)
        live = session.exec(
            select(func.count(), func.max(LibraryPhoto.sort_order)).where(
                LibraryPhoto.item_id == key, col(LibraryPhoto.deleted_at).is_(None)
            )
        ).one()
        if live[0] >= photos.MAX_PER_ITEM:
            raise HTTPException(
                status_code=409, detail=f"an item holds at most {photos.MAX_PER_ITEM} photos"
            )
        row = LibraryPhoto(
            id=chosen or str(uuid.uuid4()),
            item_id=key,
            file=photos.store(data, found.content_type),
            content_type=found.content_type,
            width=found.width,
            height=found.height,
            bytes=len(data),
            sort_order=0 if live[1] is None else live[1] + 1,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.flush()
        return to_photo_out(row)


@router.get("/photos", response_model=PhotoList)
def list_photos(session: SessionDep, item_id: uuid.UUID | None = None) -> PhotoList:
    """Live photos of live items, or of one item; every item's photos in their order."""
    if item_id is not None:
        rows = list(session.exec(_live_photos(str(item_id))))
    else:
        stmt = (
            select(LibraryPhoto)
            .join(LibraryItem, col(LibraryItem.id) == col(LibraryPhoto.item_id))
            .where(col(LibraryPhoto.deleted_at).is_(None), col(LibraryItem.deleted_at).is_(None))
            .order_by(
                col(LibraryPhoto.item_id),
                col(LibraryPhoto.sort_order),
                col(LibraryPhoto.created_at),
                col(LibraryPhoto.id),
            )
        )
        rows = list(session.exec(stmt))
    return PhotoList(photos=[to_photo_out(r) for r in rows])


@router.get(
    "/photos/{photo_id}",
    response_model=PhotoOut,
    responses={
        200: {
            "description": "The image itself, with the type read from its bytes.",
            "content": {mime: {} for mime in photos.EXTENSIONS},
        }
    },
)
def get_photo(photo_id: uuid.UUID, request: Request, session: SessionDep) -> Response:
    """The photo's bytes. The file comes from the stored row, never from the request."""
    row = session.get(LibraryPhoto, str(photo_id))
    path = None if row is None or row.deleted_at is not None else photos.path_of(row.file)
    if row is None or path is None:
        raise HTTPException(status_code=404, detail="photo not found")
    etag = f'"{row.file.split(".")[0]}"'
    headers = {
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=86400",
        "Content-Disposition": "inline",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    try:
        data = path.read_bytes()
    except OSError:
        raise HTTPException(status_code=404, detail="photo file not found") from None
    return Response(content=data, media_type=row.content_type, headers=headers)


@router.delete("/photos/{photo_id}", status_code=204)
def delete_photo(photo_id: uuid.UUID, session: SessionDep) -> Response:
    """Mark a photo deleted. Its file stays: another row may use it, and it is kept for backup."""
    with write_transaction(session):
        row = session.get(LibraryPhoto, str(photo_id))
        if row is None:
            raise HTTPException(status_code=404, detail="photo not found")
        if row.deleted_at is None:
            row.deleted_at = row.updated_at = datetime.now(UTC)
            session.add(row)
    return Response(status_code=204)


@router.put("/items/{item_id}/photos/order", response_model=PhotoList)
def order_photos(item_id: uuid.UUID, body: PhotoOrderIn, session: SessionDep) -> PhotoList:
    """Put the item's photos in the given order; the list must name each live photo once."""
    key = str(item_id)
    with write_transaction(session):
        if session.get(LibraryItem, key) is None:
            raise HTTPException(status_code=404, detail="item not found")
        rows = {r.id: r for r in session.exec(_live_photos(key))}
        wanted = [str(p) for p in body.photo_ids]
        if sorted(wanted) != sorted(rows):
            raise HTTPException(status_code=422, detail="name every photo of the item once")
        now = datetime.now(UTC)
        for position, photo_id in enumerate(wanted):
            if rows[photo_id].sort_order != position:
                rows[photo_id].sort_order = position
                rows[photo_id].updated_at = now
                session.add(rows[photo_id])
        session.flush()
        return PhotoList(photos=[to_photo_out(rows[p]) for p in wanted])
