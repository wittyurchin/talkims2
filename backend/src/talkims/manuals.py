"""The plant's troubleshooting documents (machine manuals, breakdown logs, past fixes).

They live in a Gemini File Search store, which is the whole retrieval pipeline: Google
chunks, embeds and indexes each uploaded document, and the maintenance colleague's Gemini
request searches the store while it writes the reply (agents/maintenance.py). Nothing is
stored or indexed here.

    uv run python -m talkims.manuals manuals/*.md     # upload the demo documents
"""

from __future__ import annotations

import io
import sys
import time
from functools import cache
from pathlib import Path

from google import genai

from talkims.platform.config import get_manuals_settings as _settings

MAX_BYTES = 20 * 1024 * 1024
INDEX_TIMEOUT = 120  # seconds
TYPES = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@cache
def _client() -> genai.Client:
    return genai.Client(api_key=_settings().google_api_key.get_secret_value())


@cache
def store() -> str:
    """The store's resource name (fileSearchStores/…), created on first use."""
    wanted = _settings().talkims_manuals_store
    for s in _client().file_search_stores.list():
        if s.display_name == wanted:
            return s.name
    return _client().file_search_stores.create(config={"display_name": wanted}).name


def documents() -> list[dict]:
    """Every uploaded document: {id, name, bytes, ready}."""
    docs = _client().file_search_stores.documents.list(parent=store())
    return [
        {
            "id": d.name.rsplit("/", 1)[-1],
            "name": d.display_name,
            "bytes": int(d.size_bytes or 0),
            "ready": "ACTIVE" in str(d.state),
        }
        for d in docs
    ]


def add(name: str, data: bytes) -> None:
    """Upload a document and wait until Google has chunked and indexed it."""
    mime = TYPES.get(Path(name).suffix.lower())
    if mime is None:
        raise ValueError(f"Upload a {', '.join(sorted(TYPES))} file.")
    if not data or len(data) > MAX_BYTES:
        raise ValueError("The file is empty or larger than 20 MB.")
    _upload(name, data, mime)


class IndexingError(RuntimeError):
    """Google accepted the upload but did not finish indexing it."""


def _upload(name: str, data: bytes, mime: str) -> None:
    op = _client().file_search_stores.upload_to_file_search_store(
        file_search_store_name=store(),
        file=io.BytesIO(data),
        config={"display_name": name, "mime_type": mime},
    )
    deadline = time.monotonic() + INDEX_TIMEOUT
    while not op.done:
        if time.monotonic() > deadline:
            raise IndexingError(f"Google is still indexing {name}; check the list in a minute.")
        time.sleep(2)
        op = _client().operations.get(op)
    if op.error:
        raise IndexingError(f"Google could not index {name}: {op.error}")


def remove(document_id: str) -> None:
    _client().file_search_stores.documents.delete(
        name=f"{store()}/documents/{document_id}", config={"force": True}
    )


if __name__ == "__main__":
    for path in map(Path, sys.argv[1:]):
        add(path.name, path.read_bytes())
        print(f"Indexed {path.name}")
    print(f"{len(documents())} documents in {_settings().talkims_manuals_store}.")
