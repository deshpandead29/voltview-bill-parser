"""Local API. Run:  uvicorn api:app --reload   then open http://127.0.0.1:8000/docs

    POST /v1/documents        one file  -> one document (checks on that bill only)
    POST /v1/batches          many files -> documents + cross-bill checks + findings
    POST /v1/batches/xlsx     many files -> the spreadsheet
    GET  /v1/schema           the JSON Schema for a document
"""
import hmac
import json
import os
import shutil
import tempfile
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from voltview_bills import __version__
from voltview_bills.export_xlsx import write_workbook
from voltview_bills.pipeline import parse_batch, parse_file_safely, sort_key

MAX_BYTES = 20 * 1024 * 1024          # per file
MAX_FILES = 200                        # per batch
MAX_BATCH_BYTES = 200 * 1024 * 1024    # per batch
ROOT = Path(__file__).resolve().parent
ACCOUNTS = ROOT / "config" / "accounts.json"
app = FastAPI(title="VoltView bill parser", version=__version__,
              description="Turns utility bill PDFs into checked, structured data.")


def require_key(x_api_key: Annotated[str | None, Header()] = None):
    expected = os.environ.get("VOLTVIEW_API_KEY")
    if expected and not hmac.compare_digest((x_api_key or "").encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Missing or wrong X-API-Key header.")


async def _read(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    """Read uploads in chunks and stop as soon as a limit is passed, so a huge upload
    is refused without being held in memory first."""
    if len(files) > MAX_FILES:
        raise HTTPException(status_code=413, detail=f"Send at most {MAX_FILES} files at a time.")
    out, total = [], 0
    for f in files:
        chunks, size = [], 0
        while chunk := await f.read(1024 * 1024):
            size += len(chunk)
            total += len(chunk)
            if size > MAX_BYTES:
                raise HTTPException(status_code=413, detail=f"{f.filename} is over 20 MB.")
            if total > MAX_BATCH_BYTES:
                raise HTTPException(status_code=413, detail="These files are over 200 MB together. Send them in smaller batches.")
            chunks.append(chunk)
        out.append((f.filename or "upload.pdf", b"".join(chunks)))
    return out


@app.get("/health")
def health():
    return {"ok": True, "version": __version__}


@app.get("/v1/schema")
def schema():
    return json.loads((ROOT / "schema" / "document.schema.json").read_text())


@app.post("/v1/documents", dependencies=[Depends(require_key)])
async def parse_one(file: UploadFile = File(...), ai: bool = Query(False, description="Allow the AI fallback")):
    (name, data), = await _read([file])
    return parse_file_safely(name, data, use_ai=ai)


@app.post("/v1/batches", dependencies=[Depends(require_key)])
async def parse_many(files: list[UploadFile] = File(...), ai: bool = Query(False),
                     as_of: date | None = Query(None, description="Judge overdue/late against this date")):
    batch = parse_batch(await _read(files), use_ai=ai, as_of=as_of, accounts_config=str(ACCOUNTS))
    batch["documents"].sort(key=sort_key)
    return batch


@app.post("/v1/batches/xlsx", dependencies=[Depends(require_key)])
async def parse_many_xlsx(files: list[UploadFile] = File(...), ai: bool = Query(False),
                          layout: str = Query("default", description="Column layout name in config/"),
                          as_of: date | None = Query(None)):
    cfg = ROOT / "config" / f"columns_{layout}.json"
    if not cfg.exists():
        raise HTTPException(status_code=404, detail=f"No layout called {layout}.")
    batch = parse_batch(await _read(files), use_ai=ai, as_of=as_of, accounts_config=str(ACCOUNTS))
    batch["documents"].sort(key=sort_key)
    folder = tempfile.mkdtemp(prefix="voltview-")
    tmp = Path(folder) / "water bills.xlsx"
    try:
        write_workbook(batch, tmp, str(cfg))
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    # The customer's workbook is deleted as soon as it has been sent: nothing is kept on the server.
    return FileResponse(tmp, filename="water bills.xlsx",
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        background=BackgroundTask(shutil.rmtree, folder, ignore_errors=True))
