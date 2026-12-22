from dockweaver.kg import MAX_EVIDENCE_CHARS
from dockweaver.kg_docs import build_docs_kg, graph_stats
from dockweaver.manifest import load_manifest


def test_docs_kg_valid_and_clean():
    kg = build_docs_kg()
    assert kg.validate() == []
    # Language -> base image and generation-path retrieval must work.
    for lang in ("Python", "Node.js", "Go", "Java"):
        path = kg.query_generation_path(lang)
        assert path["base_image"] is not None, lang
        assert path["base_image"]["evidence"], lang
        assert path["exemplar"] is not None, lang
        assert path["good_instructions"], lang
        assert path["bad_instructions"], lang
    stats = graph_stats(kg)
    assert stats["nodes"] == 58 and stats["edges"] == 63
    assert stats["node:Solution"] == 6 and stats["rel:FIXES"] == 6


def test_docs_kg_evidence_coverage_and_source_urls():
    kg = build_docs_kg()
    for node in kg.nodes:
        prov = node["provenance"]
        assert prov["source_url"].startswith("https://")
        assert prov["evidence"].strip()
        assert len(prov["evidence"]) <= MAX_EVIDENCE_CHARS
    for edge in kg.edges:
        prov = edge["provenance"]
        assert prov["source_url"].startswith("https://")
        assert prov["evidence"].strip()
        assert len(prov["evidence"]) <= MAX_EVIDENCE_CHARS
    assert len({n["provenance"]["source_url"] for n in kg.nodes}) == 29


def test_repair_path_go_sum_returns_both_solutions_deterministically():
    kg = build_docs_kg()
    for log in (
        "go: updates to go.mod needed; missing go.sum entry",
        'failed to calculate checksum: "/go.sum": not found',
    ):
        rep = kg.query_repair_path(log)
        assert rep["matched"], log
        assert rep["error"]["id"] == "err:go-sum"
        ids = [s["id"] for s in rep["solutions"]]
        assert ids == ["sol:go-mod-tidy", "sol:go-mod-download"], log
        assert "go mod tidy" in rep["solutions"][0]["code"]
        assert "when go.sum exists" in rep["solutions"][1]["text"].lower()
        assert all(s["evidence"] for s in rep["solutions"])
        assert rep["error"]["evidence"]
        assert ids == [s["id"] for s in kg.query_repair_path(log)["solutions"]]


def test_docs_kg_clean_against_pilot_and_demo_manifests():
    kg = build_docs_kg()
    for manifest in (
        "data/manifests/pilot_24_checkedout.jsonl",
        "data/manifests/pilot_24.jsonl",
        "data/manifests/demo_repos.jsonl",
    ):
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / manifest
        records = load_manifest(path)
        assert kg.overlap_with_repos([r.repo_url for r in records])["hits"] == []
