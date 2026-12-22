from dockweaver.extract import extract_dockerfile, extract_json
from dockweaver.perception import build_tree_text, pack_context, select_files_deterministic
from dockweaver.prompts import (
    build_generation_prompt,
    build_repair_prompt,
    build_understanding_prompt,
)


def test_extract_json():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('prefix {"a": 2} suffix') == {"a": 2}
    assert extract_json('```\n["x", "y"]\n```', expect_array=True) == ["x", "y"]
    assert extract_json("not json", expect_array=True) == []


def test_extract_dockerfile():
    text = "Here you go:\n```dockerfile\nFROM alpine\nRUN echo hi\n```\nDone."
    assert extract_dockerfile(text) == "FROM alpine\nRUN echo hi"
    assert extract_dockerfile("FROM busybox\nCMD [\"sh\"]").startswith("FROM busybox")


def test_perception_excludes_dockerfiles(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "Dockerfile").write_text("FROM leaked\n")
    (repo / "src" / "Containerfile").write_text("FROM leaked2\n")
    (repo / "requirements.txt").write_text("flask\n")
    (repo / "src" / "app.py").write_text("print('hi')\n")
    tree = build_tree_text(repo)
    assert "Dockerfile" not in tree
    assert "Containerfile" not in tree
    selected = select_files_deterministic(repo)
    assert "requirements.txt" in selected
    assert all("Dockerfile" not in p and "Containerfile" not in p for p in selected)


def test_prompt_has_no_leak_and_has_provenance():
    prompt = build_generation_prompt(
        {"language": "python"},
        {"requirements.txt": "flask"},
        {
            "good_instructions": [
                {"code": "COPY requirements.txt .", "rule_desc": "cache deps", "provenance": "docker-docs#1"}
            ]
        },
    )
    assert "docker-docs#1" in prompt
    assert "FROM leaked" not in prompt
    assert "Output only the Dockerfile" in prompt

    repair = build_repair_prompt("FROM alpine\n", "boom", {"errors": [{"symptom": "s", "solution": "x", "provenance": "issue#1"}]})
    assert "issue#1" in repair


def test_optimize_prompt_includes_context_and_knowledge():
    from dockweaver.prompts import build_optimize_prompt

    prompt = build_optimize_prompt(
        "FROM node:latest\nCMD false\n",
        profile={"language": "Node.js"},
        contents={"package.json": '{"scripts": {"test": "mocha"}}'},
        knowledge={
            "good_instructions": [
                {"code": "FROM node:20-alpine", "provenance": "docker-docs#1"}
            ]
        },
        validation_context={"status": "functional_verified", "functional_probe": "npm test"},
        quality_metrics={"hadolint_issues": 3, "image_size_mb": 100.0},
    )
    assert "Original (validated) Dockerfile" in prompt
    assert "FROM node:latest" in prompt
    assert "docker-docs#1" in prompt
    assert "functional_verified" in prompt
    assert "npm test" in prompt
    assert "Output only the improved Dockerfile" in prompt
