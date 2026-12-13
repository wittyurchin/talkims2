"""Manuals tab: the documents the maintenance colleague answers from (talkims/manuals.py).

Upload, list, delete. Google chunks and indexes each upload; nothing is kept here.
"""

from fastapi import APIRouter, Body, HTTPException, Query
from google.genai.errors import APIError

from talkims import manuals

router = APIRouter(prefix="/api/manuals", tags=["manuals"])


def _google(e: APIError) -> HTTPException:
    return HTTPException(502, f"Google File Search: {e.message}")


@router.get("")
def list_documents() -> list[dict]:
    try:
        return manuals.documents()
    except APIError as e:
        raise _google(e) from e


@router.post("")
def upload(
    name: str = Query(min_length=1, max_length=200),
    data: bytes = Body(media_type="application/octet-stream"),
) -> list[dict]:
    """Add a document (the file as the request body). Answers once it is searchable."""
    try:
        manuals.add(name, data)
        return manuals.documents()
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except APIError as e:
        raise _google(e) from e


@router.delete("/{document_id}", status_code=204)
def delete(document_id: str) -> None:
    try:
        manuals.remove(document_id)
    except APIError as e:
        raise _google(e) from e
