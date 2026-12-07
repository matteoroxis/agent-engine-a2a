"""Ingest Markdown runbooks from a local folder into MongoDB.

Usage (inside the app container, where MONGODB_URI points at the local Atlas):
    uv run ingest-runbooks                 # incremental sync of ./runbooks
    uv run ingest-runbooks --force         # re-embed everything
    uv run ingest-runbooks --dry-run       # parse and chunk only, no DB / Voyage calls

Each runbook may start with optional YAML front matter:
    ---
    title: MongoDB disk almost full
    service: mongodb
    severity: high
    tags: [disk, storage]
    owner: dba-team
    ---
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Bump when chunking logic changes so every runbook is re-embedded on the next run.
CHUNKER_VERSION = "1"
MAX_CHUNK_CHARS = 4000

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass
class Section:
    path: str  # e.g. "Mitigation > Scale out"
    text: str


@dataclass
class Runbook:
    runbook_id: str
    source_path: str
    title: str
    service: str
    severity: str
    tags: list[str]
    owner: str
    body: str
    raw: str


# --- Parsing ----------------------------------------------------------------


def split_front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    match = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.DOTALL)
    if not match:
        return {}, text
    meta = yaml.safe_load(match.group(1)) or {}
    return (meta if isinstance(meta, dict) else {}), text[match.end() :]


def parse_runbook(path: Path, root: Path) -> Runbook:
    raw = path.read_text(encoding="utf-8")
    meta, body = split_front_matter(raw)
    rel = path.relative_to(root).as_posix()

    title = str(meta.get("title") or "").strip()
    if not title:
        h1 = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        title = h1.group(1).strip() if h1 else path.stem.replace("-", " ").title()

    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]

    return Runbook(
        runbook_id=rel.removesuffix(".md"),
        source_path=rel,
        title=title,
        service=str(meta.get("service") or path.parent.name or "general").strip().lower(),
        severity=str(meta.get("severity") or "").strip().lower(),
        tags=[str(t).lower() for t in tags],
        owner=str(meta.get("owner") or "").strip(),
        body=body,
        raw=raw,
    )


# --- Chunking ---------------------------------------------------------------


def _split_by_heading(lines: list[str], level: int) -> list[tuple[str, list[str]]]:
    """Split lines at headings of exactly `level`, ignoring headings inside code fences.

    Returns (heading_text, lines) pairs; text before the first heading gets heading "".
    """
    parts: list[tuple[str, list[str]]] = [("", [])]
    in_fence = False
    for line in lines:
        if _FENCE.match(line):
            in_fence = not in_fence
        m = None if in_fence else _HEADING.match(line)
        if m and len(m.group(1)) == level:
            parts.append((m.group(2).strip(), []))
        else:
            parts[-1][1].append(line)
    return [(h, ls) for h, ls in parts if h or "".join(ls).strip()]


def _split_paragraphs(text: str, max_chars: int) -> list[str]:
    """Last resort for oversized sections: pack blank-line separated blocks, never splitting a fence."""
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        if not line.strip() and not in_fence and current:
            blocks.append("\n".join(current))
            current = []
        else:
            current.append(line)
    if current:
        blocks.append("\n".join(current))

    pieces: list[str] = []
    buf = ""
    for block in blocks:
        if buf and len(buf) + len(block) + 2 > max_chars:
            pieces.append(buf)
            buf = block
        else:
            buf = f"{buf}\n\n{block}" if buf else block
    if buf:
        pieces.append(buf)
    return pieces


def chunk_markdown(body: str, max_chars: int = MAX_CHUNK_CHARS) -> list[Section]:
    """Chunk by H2 section; split oversized sections by H3, then by paragraph."""
    lines = [ln for ln in body.splitlines() if not re.match(r"^#\s", ln)]  # H1 is the title
    sections: list[Section] = []
    for h2, h2_lines in _split_by_heading(lines, 2):
        h2_name = h2 or "Overview"
        text = "\n".join(h2_lines).strip()
        if not text:
            continue
        if len(text) <= max_chars:
            sections.append(Section(h2_name, text))
            continue
        for h3, h3_lines in _split_by_heading(h2_lines, 3):
            path = f"{h2_name} > {h3}" if h3 else h2_name
            sub = "\n".join(h3_lines).strip()
            if h3:
                sub = f"### {h3}\n{sub}"
            for i, piece in enumerate(_split_paragraphs(sub, max_chars)):
                sections.append(Section(path if i == 0 else f"{path} (cont. {i + 1})", piece))
    return sections


def embedding_text(rb: Runbook, section: Section) -> str:
    """Contextualize each chunk with runbook-level metadata before embedding."""
    header = [f"Runbook: {rb.title}", f"Service: {rb.service}", f"Section: {section.path}"]
    if rb.tags:
        header.append(f"Tags: {', '.join(rb.tags)}")
    return "\n".join(header) + "\n\n" + section.text


def content_hash(rb: Runbook, embed_model: str) -> str:
    h = hashlib.sha256()
    for part in (CHUNKER_VERSION, embed_model, rb.raw):
        h.update(part.encode("utf-8"))
    return h.hexdigest()


# --- Sync -------------------------------------------------------------------


def load_runbooks(root: Path) -> list[Runbook]:
    return [parse_runbook(p, root) for p in sorted(root.rglob("*.md")) if p.is_file()]


def sync(root: Path, force: bool = False) -> dict[str, int]:
    from ops_runbook_assistant import runbook_store as store

    db = store.get_db()
    store.ensure_indexes(db, wait_seconds=0)
    runbooks_col, chunks_col = db[store.RUNBOOKS], db[store.CHUNKS]

    stats = {"unchanged": 0, "updated": 0, "deleted": 0, "chunks": 0}
    seen: set[str] = set()
    for rb in load_runbooks(root):
        seen.add(rb.runbook_id)
        digest = content_hash(rb, store.EMBED_MODEL)
        existing = runbooks_col.find_one({"runbook_id": rb.runbook_id}, {"content_hash": 1})
        if existing and existing.get("content_hash") == digest and not force:
            stats["unchanged"] += 1
            continue

        sections = chunk_markdown(rb.body)
        vectors = store.embed([embedding_text(rb, s) for s in sections], "document")
        now = datetime.now(timezone.utc)
        docs = [
            {
                "runbook_id": rb.runbook_id,
                "chunk_index": i,
                "title": rb.title,
                "section": s.path,
                "service": rb.service,
                "severity": rb.severity,
                "tags": rb.tags,
                "source_path": rb.source_path,
                "content": s.text,
                "embedding": vec,
                "embed_model": store.EMBED_MODEL,
                "ingested_at": now,
            }
            for i, (s, vec) in enumerate(zip(sections, vectors, strict=True))
        ]
        chunks_col.delete_many({"runbook_id": rb.runbook_id})
        if docs:
            chunks_col.insert_many(docs)
        runbooks_col.replace_one(
            {"runbook_id": rb.runbook_id},
            {
                "runbook_id": rb.runbook_id,
                "title": rb.title,
                "service": rb.service,
                "severity": rb.severity,
                "tags": rb.tags,
                "owner": rb.owner,
                "source_path": rb.source_path,
                "content": rb.body.strip(),
                "chunk_count": len(docs),
                "content_hash": digest,
                "ingested_at": now,
            },
            upsert=True,
        )
        stats["updated"] += 1
        stats["chunks"] += len(docs)
        logger.info("Ingested %s (%d chunks)", rb.source_path, len(docs))

    stale = [d["runbook_id"] for d in runbooks_col.find({"runbook_id": {"$nin": list(seen)}})]
    if stale:
        runbooks_col.delete_many({"runbook_id": {"$in": stale}})
        chunks_col.delete_many({"runbook_id": {"$in": stale}})
        stats["deleted"] = len(stale)
        logger.info("Removed runbooks no longer on disk: %s", ", ".join(stale))

    store.ensure_indexes(db)
    return stats


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(message)s")
    load_dotenv()
    parser = argparse.ArgumentParser(description="Ingest Markdown runbooks into MongoDB")
    parser.add_argument("--dir", default=os.environ.get("RUNBOOKS_DIR", "runbooks"))
    parser.add_argument("--force", action="store_true", help="re-embed every runbook")
    parser.add_argument("--dry-run", action="store_true", help="parse and chunk only")
    args = parser.parse_args()

    root = Path(args.dir).resolve()
    if not root.is_dir():
        raise SystemExit(f"Runbook folder not found: {root}")

    if args.dry_run:
        for rb in load_runbooks(root):
            sections = chunk_markdown(rb.body)
            print(f"{rb.runbook_id}  [{rb.service}]  {rb.title}  -> {len(sections)} chunks")
            for s in sections:
                print(f"    - {s.path} ({len(s.text)} chars)")
        return

    stats = sync(root, force=args.force)
    print(
        f"Done: {stats['updated']} updated ({stats['chunks']} chunks), "
        f"{stats['unchanged']} unchanged, {stats['deleted']} deleted"
    )


if __name__ == "__main__":
    main()
