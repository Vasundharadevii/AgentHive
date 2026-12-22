"""Document MCP server: read PDF/DOCX/XLSX/CSV/TXT, create DOCX/XLSX/CSV. Sandboxed paths."""

from __future__ import annotations

import csv
import io

from mcp.server.mcpserver import MCPServer

from app.mcp_layer.sandbox import resolve_in_sandbox, surface_errors, roots_from_env

mcp = MCPServer("documents")
MAX_CHARS = 60_000


def _p(path: str):
    return resolve_in_sandbox(path, roots_from_env())


@mcp.tool()
@surface_errors
def read_document(path: str, max_chars: int = 20000) -> str:
    """Extract text from a .pdf, .docx, .xlsx, .csv, .txt or .md file (PDF pages and sheets are labelled)."""
    p = _p(path)
    ext, limit = p.suffix.lower(), min(max_chars, MAX_CHARS)
    if ext == ".pdf":
        from pypdf import PdfReader
        r = PdfReader(str(p))
        text = "\n".join(f"[page {i + 1}]\n{pg.extract_text() or ''}" for i, pg in enumerate(r.pages))
    elif ext == ".docx":
        from docx import Document
        d = Document(str(p))
        text = "\n".join(x.text for x in d.paragraphs)
        for t in d.tables:
            text += "\n" + "\n".join(" | ".join(c.text for c in row.cells) for row in t.rows)
    elif ext in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(str(p), read_only=True, data_only=True)
        parts = []
        for ws in wb.worksheets:
            parts.append(f"[sheet {ws.title}]")
            parts += [" | ".join("" if c is None else str(c) for c in row) for row in ws.iter_rows(values_only=True)]
        text = "\n".join(parts)
    elif ext in (".csv", ".txt", ".md", ".json", ".log"):
        text = p.read_text(encoding="utf-8", errors="replace")
    else:
        raise ValueError(f"Unsupported file type '{ext}'.")
    return text[:limit] + ("\n[truncated]" if len(text) > limit else "")


@mcp.tool()
@surface_errors
def create_docx(path: str, title: str, paragraphs: list[str], overwrite: bool = False) -> str:
    """Create a Word document with a title and paragraphs. Lines starting with '# ' become headings."""
    from docx import Document
    p = _p(path)
    if p.exists() and not overwrite:
        raise FileExistsError(f"{p.name} already exists; pass overwrite=true.")
    p.parent.mkdir(parents=True, exist_ok=True)
    d = Document()
    d.add_heading(title, 0)
    for para in paragraphs:
        d.add_heading(para[2:], 1) if para.startswith("# ") else d.add_paragraph(para)
    d.save(str(p))
    return f"created {p} ({len(paragraphs)} paragraphs)"


@mcp.tool()
@surface_errors
def create_xlsx(path: str, rows: list[list[str | int | float | None]], sheet: str = "Sheet1",
                overwrite: bool = False) -> str:
    """Create an Excel workbook from rows (first row is the header)."""
    from openpyxl import Workbook
    p = _p(path)
    if p.exists() and not overwrite:
        raise FileExistsError(f"{p.name} already exists; pass overwrite=true.")
    p.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = sheet[:31]
    for r in rows:
        ws.append(r)
    wb.save(str(p))
    return f"created {p} ({len(rows)} rows)"


@mcp.tool()
@surface_errors
def append_xlsx_row(path: str, values: list[str | int | float | None], header: list[str] | None = None,
                    sheet: str = "Sheet1") -> str:
    """Append one row to an Excel file (e.g. a job tracker). Creates the file with `header` if it does not exist."""
    from openpyxl import Workbook, load_workbook
    p = _p(path)
    if p.exists():
        wb = load_workbook(str(p))
        ws = wb[sheet] if sheet in wb.sheetnames else wb.create_sheet(sheet[:31])
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        ws = wb.active
        ws.title = sheet[:31]
        if header:
            ws.append(header)
    ws.append(values)
    wb.save(str(p))
    return f"appended row {ws.max_row} to {p.name}"


@mcp.tool()
@surface_errors
def create_csv(path: str, rows: list[list[str | int | float | None]], overwrite: bool = False) -> str:
    """Create a CSV file from rows."""
    p = _p(path)
    if p.exists() and not overwrite:
        raise FileExistsError(f"{p.name} already exists; pass overwrite=true.")
    p.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    p.write_text(buf.getvalue(), encoding="utf-8", newline="")
    return f"created {p} ({len(rows)} rows)"


if __name__ == "__main__":
    mcp.run("stdio")
