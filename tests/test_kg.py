from dockweaver.kg import KnowledgeGraph


def _prov(ref="https://docs.docker.com/", st="official_docs"):
    return {
        "source_type": st,
        "source_url": ref,
        "retrieved_at": "2026-12-22",
        "evidence": "Dockerfile reference test fixture",
    }


def sample_graph():
    nodes = [
        {"id": "lang:python", "type": "Language", "properties": {"name": "Python"}, "provenance": _prov()},
        {"id": "img:python-slim", "type": "BaseImage", "properties": {"display_name": "python:3.12-slim"}, "provenance": _prov()},
        {"id": "ex:1", "type": "Exemplar", "properties": {"language": "Python", "name": "ex1", "content": "FROM python:3.12-slim"}, "provenance": _prov()},
        {"id": "instr:1", "type": "Instruction", "properties": {"text": "COPY requirements.txt .", "is_good": True}, "provenance": _prov()},
        {"id": "rule:1", "type": "Rule", "properties": {"description": "cache deps"}, "provenance": _prov()},
        {"id": "err:1", "type": "Error", "properties": {"symptom": "no such file", "log_signature": ["requirements.txt not found"]}, "provenance": _prov()},
        {"id": "sol:1", "type": "Solution", "properties": {"text": "COPY requirements.txt ."}, "provenance": _prov()},
    ]
    edges = [
        {"source": "lang:python", "target": "img:python-slim", "type": "RECOMMENDS", "provenance": _prov()},
        {"source": "lang:python", "target": "instr:1", "type": "CONTAINS", "provenance": _prov()},
        {"source": "instr:1", "target": "rule:1", "type": "GOVERNED_BY", "provenance": _prov()},
        {"source": "err:1", "target": "sol:1", "type": "FIXES", "provenance": _prov()},
    ]
    return KnowledgeGraph(nodes, edges)


def test_validate_and_retrieval():
    kg = sample_graph()
    assert kg.validate() == []
    gen = kg.query_generation_path("Python")
    assert gen["base_image"]["name"] == "python:3.12-slim"
    assert gen["exemplar"]["name"] == "ex1"
    assert gen["good_instructions"][0]["rule_desc"] == "cache deps"
    rep = kg.query_repair_path("ERROR: requirements.txt not found in context")
    assert rep["matched"] and rep["solutions"][0]["id"] == "sol:1"


def test_validate_requires_evidence_and_length():
    kg = sample_graph()
    assert kg.validate() == []
    del kg.nodes[0]["provenance"]["evidence"]
    assert any("evidence" in err for err in kg.validate())
    kg = sample_graph()
    kg.nodes[0]["provenance"]["evidence"] = "x" * 201
    assert any("201 chars" in err for err in kg.validate())
    kg = sample_graph()
    kg.edges[0]["provenance"]["evidence"] = ""
    assert any("evidence" in err for err in kg.validate())


def test_overlap_audit():
    kg = sample_graph()
    kg.nodes[0]["provenance"]["source_url"] = "https://github.com/acme/app"
    report = kg.overlap_with_repos(["https://github.com/Acme/App"])
    assert report["overlapping_repos"] == ["acme/app"]
    assert report["hits"]
