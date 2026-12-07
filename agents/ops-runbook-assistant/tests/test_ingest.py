from pathlib import Path

from ops_runbook_assistant.ingest import chunk_markdown, parse_runbook, split_front_matter


def test_front_matter_is_parsed_and_stripped():
    meta, body = split_front_matter("---\ntitle: X\nservice: Kafka\n---\n# X\nbody\n")
    assert meta == {"title": "X", "service": "Kafka"}
    assert body.startswith("# X")


def test_no_front_matter():
    meta, body = split_front_matter("# Title\ntext")
    assert meta == {}
    assert body == "# Title\ntext"


def test_chunks_by_h2_with_overview():
    body = "# T\nintro\n\n## Triage\nstep 1\n\n## Fix\nstep 2\n"
    sections = chunk_markdown(body)
    assert [s.path for s in sections] == ["Overview", "Triage", "Fix"]
    assert "step 2" in sections[2].text


def test_headings_inside_code_fences_are_not_split():
    body = "## Script\n```bash\n## not a heading\necho hi\n```\n"
    sections = chunk_markdown(body)
    assert len(sections) == 1
    assert "## not a heading" in sections[0].text


def test_oversized_section_splits_by_h3_and_keeps_fences_whole():
    fence = "```\n" + "\n".join(f"line {i}" for i in range(50)) + "\n```"
    body = "## Mitigation\n### A\n" + ("a" * 300 + "\n\n") * 3 + "### B\n" + fence + "\n"
    sections = chunk_markdown(body, max_chars=600)
    paths = [s.path for s in sections]
    assert paths[0] == "Mitigation > A"
    assert any(p.startswith("Mitigation > B") for p in paths)
    for s in sections:
        assert s.text.count("```") % 2 == 0


def test_parse_runbook_defaults(tmp_path: Path):
    f = tmp_path / "storage" / "disk-full.md"
    f.parent.mkdir()
    f.write_text("# Disk full\n## Fix\nrm logs\n")
    rb = parse_runbook(f, tmp_path)
    assert rb.runbook_id == "storage/disk-full"
    assert rb.title == "Disk full"
    assert rb.service == "storage"
