from dockweaver.validate import (
    compare_static,
    dockerfile_instructions,
    static_attrs,
    static_comparison,
)


def test_dockerfile_instructions_and_continuations():
    text = """
    # comment
    FROM python:3.12 AS base
    RUN apt-get update && \\
        apt-get install -y curl
    ENV A=1 B="two words"
    WORKDIR /app
    """
    ins = dockerfile_instructions(text)
    assert [i for i, _ in ins] == ["FROM", "RUN", "ENV", "WORKDIR"]
    assert "apt-get install -y curl" in ins[1][1]


def test_static_attrs_and_equivalence():
    original = """
    FROM alpine
    WORKDIR /srv
    ENV PORT=8080 MODE=prod
    EXPOSE 8080
    ENTRYPOINT ["/app/run"]
    CMD ["--serve"]
    """
    generated = """
    FROM alpine:3.20
    WORKDIR /srv
    ENV MODE=prod PORT=8080
    EXPOSE 8080/tcp
    ENTRYPOINT ["/app/run"]
    CMD ["--serve"]
    """
    assert static_attrs(original).exposed_ports == ["8080"]
    diff = compare_static(original, generated)
    assert diff["match"] is True

    bad = generated.replace('ENTRYPOINT ["/app/run"]', 'ENTRYPOINT ["/bin/sh", "-c", "run"]')
    diff2 = compare_static(original, bad)
    assert diff2["match"] is False
    assert diff2["checks"]["entrypoint"] is False


def test_static_comparison_unavailable_without_original():
    generated = "FROM python:3.12-slim\nWORKDIR /app\nCMD [\"python\", \"-V\"]\n"
    result = static_comparison("", generated)
    assert result["available"] is False
    assert result["match"] is None
    assert result["checks"] == {}
    assert "no original Dockerfile/Containerfile" in result["reason"]

    present = static_comparison(generated, generated)
    assert present["available"] is True
    assert present["match"] is True
