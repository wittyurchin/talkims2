"""Manuals tab: the documents the maintenance colleague answers from (talkims/manuals.py).

Upload, list, delete, for signed-in people whose role has `manuals.manage`. Google chunks
and indexes each upload; nothing is kept here.
"""

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from google.genai.errors import APIError

from talkims import manuals
from talkims.identity import service
from talkims.models.identity import AuthSession
from talkims.routes.identity import current_session


def _manager(s: AuthSession = Depends(current_session)) -> None:
    service.require(service.identity_of(s), "manuals.manage")


router = APIRouter(prefix="/api/manuals", tags=["manuals"], dependencies=[Depends(_manager)])


def _google(e: Exception) -> HTTPException:
    return HTTPException(502, f"Google File Search: {getattr(e, 'message', e)}")


@router.get("")
def list_documents() -> list[dict]:
    try:
        return manuals.documents()
    except APIError as e:
        raise _google(e) from e


@router.post("")
async def upload(request: Request, name: str = Query(min_length=1, max_length=200)) -> list[dict]:
    """Add a document (the file as the request body). Answers once it is searchable."""
    too_large = HTTPException(413, "The file is larger than 20 MB.")
    if int(request.headers.get("content-length") or 0) > manuals.MAX_BYTES:
        raise too_large
    data = bytearray()
    async for chunk in request.stream():  # stop reading at the limit, whatever the header said
        data += chunk
        if len(data) > manuals.MAX_BYTES:
            raise too_large
    try:
        await run_in_threadpool(manuals.add, name, bytes(data))
        return await run_in_threadpool(manuals.documents)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except (APIError, manuals.IndexingError) as e:
        raise _google(e) from e


@router.delete("/{document_id}", status_code=204)
def delete(document_id: str = Path(pattern=r"^[\w-]{1,100}$")) -> None:
    try:
        manuals.remove(document_id)
    except APIError as e:
        raise _google(e) from e
