"""Seed knowledge graph curated from public documentation and best practices.

This is intentionally small and auditable.  It gives the generation path a
base image, a canonical exemplar, and instruction/rule pairs; the repair path
is seeded from official documentation only (no repository or trace mining).

Every node and edge carries provenance, including a short evidence quote or
section anchor grounded in the cited page.  No repository from the evaluation
manifests may appear here (see ``overlap_with_repos`` in kg.py).
"""
from __future__ import annotations

from typing import Any

from .kg import KnowledgeGraph

RETRIEVED_AT = "2026-12-22"
DOCKER_BEST = "https://docs.docker.com/build/building/best-practices/"
DOCKER_BEST_USER = "https://docs.docker.com/build/building/best-practices/#user"
DOCKERFILE_REF = "https://docs.docker.com/reference/dockerfile/"
DOCKERFILE_REF_FROM = "https://docs.docker.com/reference/dockerfile/#from"
HADOLINT_WIKI = "https://github.com/hadolint/hadolint/wiki"
HUB = "https://hub.docker.com/_/"
GO_MOD_DOWNLOAD = "https://go.dev/ref/mod#go-mod-download"
GO_MOD_TIDY = "https://go.dev/ref/mod#go-mod-tidy"
NPM_CI = "https://docs.npmjs.com/cli/v10/commands/npm-ci/"
PIP_USER_GUIDE = "https://pip.pypa.io/en/stable/user_guide/"
DOCKER_LANG = {
    "lang:python": "https://docs.docker.com/dhi/migration/examples/python/",
    "lang:nodejs": "https://docs.docker.com/dhi/migration/examples/node/",
    "lang:go": "https://docs.docker.com/dhi/migration/examples/go/",
    "lang:java": "https://docs.docker.com/dhi/migration/examples/java/",
}

SOURCE_TITLES = {
    DOCKER_BEST: "Docker Docs - Building best practices",
    DOCKER_BEST_USER: "Docker Docs - Building best practices",
    DOCKERFILE_REF: "Docker Docs - Dockerfile reference",
    DOCKERFILE_REF_FROM: "Docker Docs - Dockerfile reference",
    GO_MOD_DOWNLOAD: "Go Modules Reference",
    GO_MOD_TIDY: "Go Modules Reference",
    NPM_CI: "npm Docs - npm ci",
    PIP_USER_GUIDE: "pip documentation - User guide",
    DOCKER_LANG["lang:python"]: "Docker Docs - Python migration example",
    DOCKER_LANG["lang:nodejs"]: "Docker Docs - Node.js migration example",
    DOCKER_LANG["lang:go"]: "Docker Docs - Go migration example",
    DOCKER_LANG["lang:java"]: "Docker Docs - Java migration example",
}

BASE_IMAGE_SELECTION = (
    "The first step towards achieving a secure image is to choose the right base image."
)


def _prov(
    source_url: str,
    evidence: str,
    source_title: str | None = None,
    *,
    source_type: str = "official_docs",
    extractor: str = "manual",
) -> dict[str, Any]:
    return {
        "source_type": source_type,
        "source_url": source_url,
        "source_title": source_title or SOURCE_TITLES.get(source_url, source_url),
        "retrieved_at": RETRIEVED_AT,
        "extractor": extractor,
        "evidence": evidence,
    }


LANGUAGES = [
    {
        "id": "lang:python",
        "name": "Python",
        "package_manager": "pip",
        "frameworks": ["Flask", "Django", "FastAPI"],
        "base": "img:python-slim",
        "source": DOCKER_LANG["lang:python"],
        "evidence": "This example shows how to migrate a Python application to Docker Hardened Images.",
        "base_evidence": "Before (DOI): A sample Dockerfile using Docker Official Images",
    },
    {
        "id": "lang:nodejs",
        "name": "Node.js",
        "package_manager": "npm",
        "frameworks": ["Express", "NestJS", "Next.js"],
        "base": "img:node-alpine",
        "source": DOCKER_LANG["lang:nodejs"],
        "evidence": "This example shows how to migrate a Node.js application to Docker Hardened Images.",
        "base_evidence": "Before (DOI): A sample Dockerfile using Docker Official Images",
    },
    {
        "id": "lang:go",
        "name": "Go",
        "package_manager": "go modules",
        "frameworks": ["Gin", "Echo", "net/http"],
        "base": "img:golang-alpine",
        "source": DOCKER_LANG["lang:go"],
        "evidence": "This example shows how to migrate a Go application to Docker Hardened Images.",
        "base_evidence": "Before (DOI): A sample Dockerfile using Docker Official Images",
    },
    {
        "id": "lang:java",
        "name": "Java",
        "package_manager": "maven",
        "frameworks": ["Spring Boot", "Quarkus", "Micronaut"],
        "base": "img:temurin-jre",
        "source": DOCKER_LANG["lang:java"],
        "evidence": "This example shows how to migrate a Java application to Docker Hardened Images.",
        "base_evidence": "Before (DOI): A sample Dockerfile using Docker Official Images",
    },
]

BASE_IMAGES = [
    {
        "id": "img:python-slim",
        "display_name": "python:3.12-slim",
        "os": "debian",
        "os_version": "bookworm",
        "package_managers": ["apt", "pip"],
        "source": f"{HUB}python",
        "source_title": "Docker Hub - python",
        "evidence": "Python is an interpreted, interactive, object-oriented, open-source programming language.",
    },
    {
        "id": "img:node-alpine",
        "display_name": "node:20-alpine",
        "os": "alpine",
        "os_version": "3.20",
        "package_managers": ["apk", "npm"],
        "source": f"{HUB}node",
        "source_title": "Docker Hub - node",
        "evidence": "Node.js is a JavaScript-based platform for server-side and networking applications.",
    },
    {
        "id": "img:golang-alpine",
        "display_name": "golang:1.23-alpine",
        "os": "alpine",
        "os_version": "3.20",
        "package_managers": ["apk", "go"],
        "source": f"{HUB}golang",
        "source_title": "Docker Hub - golang",
        "evidence": "Go (golang) is a general purpose, higher-level, imperative programming language.",
    },
    {
        "id": "img:temurin-jre",
        "display_name": "eclipse-temurin:21-jre",
        "os": "ubuntu",
        "os_version": "jammy",
        "package_managers": ["apt"],
        "source": f"{HUB}eclipse-temurin",
        "source_title": "Docker Hub - eclipse-temurin",
        "evidence": "Official Images for OpenJDK binaries built by Eclipse Temurin.",
    },
    {
        "id": "img:temurin-jdk",
        "display_name": "maven:3.9-eclipse-temurin-21",
        "os": "ubuntu",
        "os_version": "jammy",
        "package_managers": ["apt", "maven"],
        "source": f"{HUB}maven",
        "source_title": "Docker Hub - maven",
        "evidence": "Apache Maven is a software project management and comprehension tool.",
    },
]

# (id, language, is_good, text, keyword, category, rule_ids)
INSTRUCTIONS = [
    ("I_PY_01", "lang:python", True, "FROM python:3.12-slim", "FROM", "base-image", ["DL3006"]),
    ("I_PY_02", "lang:python", True, "COPY requirements.txt ./", "COPY", "copy", ["DL3020"]),
    ("I_PY_03", "lang:python", True, "RUN pip install --no-cache-dir -r requirements.txt", "RUN", "package-management", ["DL3042"]),
    ("I_NODE_01", "lang:nodejs", True, "FROM node:20-alpine", "FROM", "base-image", ["DL3006"]),
    ("I_NODE_02", "lang:nodejs", True, "COPY package*.json ./", "COPY", "copy", ["DL3020"]),
    ("I_NODE_03", "lang:nodejs", True, "RUN npm ci --omit=dev", "RUN", "package-management", []),
    ("I_GO_01", "lang:go", True, "COPY go.mod go.sum ./", "COPY", "copy", ["DL3020"]),
    ("I_GO_02", "lang:go", True, "RUN go mod download", "RUN", "package-management", []),
    ("I_GO_03", "lang:go", True, "RUN CGO_ENABLED=0 go build -trimpath -ldflags=\"-s -w\" -o /out/app .", "RUN", "build", []),
    ("I_JAVA_01", "lang:java", True, "FROM maven:3.9-eclipse-temurin-21 AS builder", "FROM", "base-image", ["DL3006"]),
    ("I_JAVA_02", "lang:java", True, "RUN mvn -B -q -DskipTests package", "RUN", "build", []),
    ("I_JAVA_03", "lang:java", True, "COPY --from=builder /src/target/*.jar /app/app.jar", "COPY", "copy", ["DL3020"]),
    ("I_SEC_01", "lang:python", True, "USER app", "USER", "security", ["DL3002"]),
    ("I_BAD_01", "lang:python", False, "FROM ubuntu:latest", "FROM", "base-image", ["DL3006", "DL3007"]),
    ("I_BAD_02", "lang:python", False, "RUN apt-get install -y curl", "RUN", "package-management", ["DL3008", "DL3015", "DL3009"]),
    ("I_BAD_03", "lang:python", False, "RUN pip install flask", "RUN", "package-management", ["DL3013", "DL3042"]),
    ("I_BAD_04", "lang:nodejs", False, "ADD . /app", "ADD", "copy", ["DL3020"]),
    ("I_BAD_05", "lang:nodejs", False, "CMD npm start", "CMD", "entrypoint", ["DL3025"]),
    ("I_BAD_06", "lang:java", False, "FROM openjdk", "FROM", "base-image", ["DL3006"]),
    ("I_BAD_07", "lang:go", False, "FROM golang", "FROM", "base-image", ["DL3006"]),
    ("I_BAD_08", "lang:go", False, "ADD . .", "ADD", "copy", ["DL3020"]),
    ("I_BAD_09", "lang:java", False, "CMD java -jar app.jar", "CMD", "entrypoint", ["DL3025"]),
]

# Per-instruction provenance: (source_url, evidence quote/section anchored in page).
COPY_PAGE_QUOTE = (
    "COPY supports basic copying of files into the container, from the build context "
    "or from a stage in a multi-stage build."
)
RUN_PAGE_QUOTE = (
    "The RUN instruction will execute any commands to create a new layer on top of "
    "the current image."
)
FROM_PAGE_QUOTE = "The FROM instruction specifies the base image from which you are building."
ADD_PAGE_QUOTE = (
    "The ADD instruction copies new files or directories from <src> and adds them to "
    "the filesystem of the image at the path <dest>."
)
CMD_PAGE_QUOTE = (
    "The CMD instruction sets the command to be executed when running a container from an image."
)
MULTISTAGE_QUOTE = (
    "Multi-stage builds let you reduce the size of your final image, by creating a "
    "cleaner separation between the building of your image and the final output."
)
NON_ROOT_QUOTE = "If a service can run without privileges, use USER to change to a non-root user."
INSTRUCTION_PROVENANCE = {
    "I_PY_01": (DOCKER_BEST, BASE_IMAGE_SELECTION),
    "I_PY_02": (DOCKER_BEST, COPY_PAGE_QUOTE),
    "I_PY_03": (PIP_USER_GUIDE, '"Requirements files" are files containing a list of items to be installed using pip install like so'),
    "I_NODE_01": (DOCKER_BEST, BASE_IMAGE_SELECTION),
    "I_NODE_02": (DOCKER_BEST, COPY_PAGE_QUOTE),
    "I_NODE_03": (NPM_CI, "This command is similar to npm install, except it's meant to be used in automated environments such as test platforms, continuous integration, and deployment"),
    "I_GO_01": (DOCKER_BEST, COPY_PAGE_QUOTE),
    "I_GO_02": (GO_MOD_DOWNLOAD, "The go mod download command downloads the named modules into the module cache."),
    "I_GO_03": (DOCKER_LANG["lang:go"], 'RUN CGO_ENABLED = 0 GOOS = linux go build -a -ldflags = "-s -w" --installsuffix cgo -o main .'),
    "I_JAVA_01": (DOCKER_BEST, MULTISTAGE_QUOTE),
    "I_JAVA_02": (DOCKER_LANG["lang:java"], "RUN mvn -B package -DskipTests"),
    "I_JAVA_03": (DOCKER_LANG["lang:java"], "COPY --from = builder /app/target/app.jar /app/app.jar"),
    "I_SEC_01": (DOCKER_BEST, NON_ROOT_QUOTE),
    "I_BAD_01": (DOCKERFILE_REF, FROM_PAGE_QUOTE),
    "I_BAD_02": (DOCKERFILE_REF, RUN_PAGE_QUOTE),
    "I_BAD_03": (DOCKERFILE_REF, RUN_PAGE_QUOTE),
    "I_BAD_04": (DOCKERFILE_REF, ADD_PAGE_QUOTE),
    "I_BAD_05": (DOCKERFILE_REF, CMD_PAGE_QUOTE),
    "I_BAD_06": (DOCKERFILE_REF, FROM_PAGE_QUOTE),
    "I_BAD_07": (DOCKERFILE_REF, FROM_PAGE_QUOTE),
    "I_BAD_08": (DOCKERFILE_REF, ADD_PAGE_QUOTE),
    "I_BAD_09": (DOCKERFILE_REF, CMD_PAGE_QUOTE),
}

# (id, description, severity, category, evidence quote from the rule wiki page)
RULES = [
    ("DL3006", "Always tag the version of an image explicitly", "warning", "base-image", "Always tag the version of an image explicitly."),
    ("DL3007", "Using latest is prone to errors if the image will ever update", "warning", "base-image", "Using latest is prone to errors if the image will ever update. Pin the version explicitly to a release tag."),
    ("DL3008", "Pin versions in apt-get install", "warning", "package-management", "Pin versions in apt-get install."),
    ("DL3009", "Delete the apt-get lists after installing something", "info", "package-management", "Delete the apt-get lists after installing something."),
    ("DL3013", "Pin versions in pip", "warning", "package-management", "Pin versions in pip."),
    ("DL3015", "Avoid additional packages by specifying --no-install-recommends", "info", "package-management", "Avoid additional packages by specifying --no-install-recommends."),
    ("DL3018", "Pin versions in apk add", "warning", "package-management", "Pin versions in apk add"),
    ("DL3020", "Use COPY instead of ADD for files and folders", "error", "dockerfile-best-practice", "Use COPY instead of ADD for files and folders"),
    ("DL3025", "Use arguments JSON notation for CMD and ENTRYPOINT arguments", "warning", "dockerfile-best-practice", "Use arguments JSON notation for CMD and ENTRYPOINT arguments"),
    ("DL3042", "Avoid use of cache directory with pip; use --no-cache-dir", "warning", "package-management", "Avoid cache directory with pip install --no-cache-dir <package>"),
    ("DL4006", "Set the SHELL option -o pipefail before RUN with a pipe", "warning", "shell", "Set the SHELL option -o pipefail before RUN with a pipe in"),
    ("DL3002", "Last USER should not be root", "warning", "security", "Last user should not be root."),
]

EXEMPLARS = [
    (
        "ex:python",
        "Python-Flask-Best-Practice",
        "lang:python",
        "img:python-slim",
        "single-stage + non-root + gunicorn",
        """FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --create-home --uid 10001 app && chown -R app:app /app
USER app
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "app:app"]
""",
        DOCKER_BEST,
        NON_ROOT_QUOTE,
    ),
    (
        "ex:nodejs",
        "Node.js-Express-Best-Practice",
        "lang:nodejs",
        "img:node-alpine",
        "single-stage + non-root + npm ci",
        """FROM node:20-alpine
WORKDIR /app
COPY package*.json ./
RUN npm ci --omit=dev && npm cache clean --force
COPY . .
RUN addgroup -S app && adduser -S app -G app && chown -R app:app /app
USER app
EXPOSE 3000
CMD ["node", "src/index.js"]
""",
        DOCKER_BEST,
        BASE_IMAGE_SELECTION,
    ),
    (
        "ex:go",
        "Go-Distroless-Multi-Stage",
        "lang:go",
        "img:golang-alpine",
        "multi-stage + static binary + non-root",
        """FROM golang:1.23-alpine AS builder
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/app .
FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=builder /out/app /app
USER nonroot:nonroot
EXPOSE 8080
ENTRYPOINT ["/app"]
""",
        DOCKER_BEST,
        MULTISTAGE_QUOTE,
    ),
    (
        "ex:java",
        "Java-Spring-Boot-Multi-Stage",
        "lang:java",
        "img:temurin-jre",
        "multi-stage + jre runtime + non-root",
        """FROM maven:3.9-eclipse-temurin-21 AS builder
WORKDIR /src
COPY pom.xml ./
RUN mvn -B -q dependency:go-offline
COPY src ./src
RUN mvn -B -q package -DskipTests
FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --from=builder /src/target/*.jar app.jar
RUN useradd --system --uid 10001 app && chown -R app:app /app
USER app
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
""",
        DOCKER_BEST,
        MULTISTAGE_QUOTE,
    ),
]

# (id, language_id, symptom, signatures, root_cause, category)
ERRORS = [
    (
        "err:go-sum",
        "lang:go",
        "go: missing go.sum entry, go.mod needs updates, or go.sum not found",
        ["missing go.sum entry", "updates to go.mod needed", "go mod download", '"/go.sum": not found'],
        "The repository has no go.sum, or go.sum/go.mod entries are stale or incomplete because modules were not tidied or downloaded before the build.",
        "build-dependency",
    ),
    (
        "err:uid-conflict",
        "lang:nodejs",
        "useradd: UID 1000 is not unique",
        ["UID 1000 is not unique", "UID '1000' already exists", "useradd: UID"],
        "The base image already contains a user with UID 1000; creating another user with the same UID fails.",
        "environment-conflict",
    ),
    (
        "err:apt-release",
        "lang:python",
        "apt-get update fails: repository does not have a Release file",
        ["does not have a Release file", "404  Not Found", "The repository"],
        "The base image's OS release is unsupported or the apt sources do not match the image version.",
        "base-image",
    ),
    (
        "err:npm-module",
        "lang:nodejs",
        "Cannot find module or npm dependency missing at runtime",
        ["Cannot find module", "npm ERR! code EUSAGE", "Missing script"],
        "Dependencies were not installed, or package.json-only copying omitted the lockfile and npm ci.",
        "runtime-dependency",
    ),
    (
        "err:python-module",
        "lang:python",
        "ModuleNotFoundError: No module named ...",
        ["ModuleNotFoundError", "No module named", "ImportError"],
        "Python requirements were not installed into the runtime stage, or the wrong interpreter/stage is used.",
        "runtime-dependency",
    ),
]

ERROR_PROVENANCE = {
    "err:go-sum": (
        GO_MOD_TIDY,
        "It also adds any missing entries to go.sum and removes unnecessary entries.",
    ),
    "err:uid-conflict": (
        DOCKERFILE_REF,
        "The USER instruction sets the user name (or UID) and optionally the user group (or GID) to use as the default user and group for the remainder of the current stage.",
    ),
    "err:apt-release": (DOCKERFILE_REF, FROM_PAGE_QUOTE),
    "err:npm-module": (
        DOCKERFILE_REF,
        "The COPY instruction copies new files or directories from <src> and adds them to the filesystem of the image at the path <dest>.",
    ),
    "err:python-module": (DOCKERFILE_REF, RUN_PAGE_QUOTE),
}

# (id, text, code, strategy, source, evidence, priority)
SOLUTIONS = [
    (
        "sol:go-mod-tidy",
        "When the repository has no go.sum or go.sum is missing/uncommitted entries, copy go.mod and the sources, run go mod tidy to generate go.sum and download modules, then build; adapt the build layout to the project.",
        "COPY go.mod ./\nCOPY . .\nRUN go mod tidy\nRUN CGO_ENABLED=0 go build -o /out/app .",
        "add_instruction",
        GO_MOD_TIDY,
        "go mod tidy ensures that the go.mod file matches the source code in the module.",
        1,
    ),
    (
        "sol:go-mod-download",
        "When go.sum exists and is up to date, copy go.mod and go.sum, then download modules before copying the rest of the source.",
        "COPY go.mod go.sum ./\nRUN go mod download",
        "add_instruction",
        GO_MOD_DOWNLOAD,
        "The go mod download command downloads the named modules into the module cache.",
        2,
    ),
    (
        "sol:uid-existing-user",
        "Reuse the base image's existing user, or create a user with an unused UID such as 10001.",
        "USER app",
        "replace_instruction",
        DOCKER_BEST_USER,
        NON_ROOT_QUOTE,
        1,
    ),
    (
        "sol:apt-supported-base",
        "Use a supported base image tag and run apt-get update before installing package lists.",
        "FROM python:3.12-slim",
        "replace_instruction",
        DOCKERFILE_REF_FROM,
        FROM_PAGE_QUOTE,
        1,
    ),
    (
        "sol:npm-ci",
        "Copy package.json and the lockfile, then run npm ci before copying the source.",
        "COPY package*.json ./\nRUN npm ci --omit=dev",
        "add_instruction",
        NPM_CI,
        "This command is similar to npm install, except it's meant to be used in automated environments such as test platforms, continuous integration, and deployment",
        1,
    ),
    (
        "sol:pip-requirements",
        "Copy requirements.txt and install it with --no-cache-dir in the same stage that runs the app.",
        "COPY requirements.txt ./\nRUN pip install --no-cache-dir -r requirements.txt",
        "add_instruction",
        PIP_USER_GUIDE,
        '"Requirements files" are files containing a list of items to be installed using pip install like so',
        1,
    ),
]

ERROR_SOLUTION = [
    # Missing/uncommitted go.sum: tidy first, download remains the conditional alternative.
    ("err:go-sum", "sol:go-mod-tidy"),
    ("err:go-sum", "sol:go-mod-download"),
    ("err:uid-conflict", "sol:uid-existing-user"),
    ("err:apt-release", "sol:apt-supported-base"),
    ("err:npm-module", "sol:npm-ci"),
    ("err:python-module", "sol:pip-requirements"),
]


def build_docs_kg() -> KnowledgeGraph:
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen: set[str] = set()
    lang_prov: dict[str, dict[str, Any]] = {}
    rule_prov: dict[str, dict[str, Any]] = {}
    sol_prov: dict[str, dict[str, Any]] = {}

    def add_node(nid: str, ntype: str, props: dict[str, Any], prov: dict[str, Any]) -> None:
        if nid in seen:
            raise ValueError(f"duplicate node id {nid}")
        seen.add(nid)
        nodes.append({"id": nid, "type": ntype, "properties": props, "provenance": prov})

    def add_edge(src: str, dst: str, rel: str, prov: dict[str, Any]) -> None:
        edges.append({"source": src, "target": dst, "type": rel, "properties": {}, "provenance": prov})

    for lang in LANGUAGES:
        lang_prov[lang["id"]] = _prov(lang["source"], lang["evidence"])
        add_node(
            lang["id"],
            "Language",
            {
                "name": lang["name"],
                "default_package_manager": lang["package_manager"],
                "typical_frameworks": lang["frameworks"],
            },
            lang_prov[lang["id"]],
        )
        base_edge_prov = _prov(lang["source"], lang["base_evidence"])
        add_edge(lang["id"], lang["base"], "RECOMMENDS", base_edge_prov)

    for img in BASE_IMAGES:
        add_node(
            img["id"],
            "BaseImage",
            {
                "display_name": img["display_name"],
                "os": img["os"],
                "os_version": img["os_version"],
                "package_managers": img["package_managers"],
                "known_users": [],
            },
            _prov(img["source"], img["evidence"], img["source_title"]),
        )

    for rid, description, severity, category, evidence in RULES:
        rule_prov[rid] = _prov(f"{HADOLINT_WIKI}/{rid}", evidence, f"Hadolint wiki - {rid}")
        add_node(
            f"rule:{rid}",
            "Rule",
            {
                "id": rid,
                "description": description,
                "severity": severity,
                "category": category,
                "source": "Hadolint",
            },
            rule_prov[rid],
        )

    for iid, lang_id, is_good, text, keyword, category, rule_ids in INSTRUCTIONS:
        source_url, evidence = INSTRUCTION_PROVENANCE[iid]
        add_node(
            f"instr:{iid}",
            "Instruction",
            {
                "id": iid,
                "text": text,
                "is_good": is_good,
                "keyword": keyword,
                "category": category,
            },
            _prov(source_url, evidence),
        )
        add_edge(lang_id, f"instr:{iid}", "CONTAINS", lang_prov[lang_id])
        for rid in rule_ids:
            rel = "GOVERNED_BY" if is_good else "VIOLATES"
            add_edge(f"instr:{iid}", f"rule:{rid}", rel, rule_prov[rid])

    for eid, name, language, image, structure, content, source, evidence in EXEMPLARS:
        add_node(
            eid,
            "Exemplar",
            {
                "name": name,
                "language": language.split(":", 1)[1],
                "structure": structure,
                "content": content,
                "source": "curated_from_docs",
            },
            _prov(source, evidence),
        )
        add_edge(eid, image, "USES_IMAGE", _prov(source, BASE_IMAGE_SELECTION))

    for eid, lang_id, symptom, signatures, root_cause, category in ERRORS:
        source_url, evidence = ERROR_PROVENANCE[eid]
        add_node(
            eid,
            "Error",
            {
                "id": eid,
                "symptom": symptom,
                "log_signature": signatures,
                "root_cause": root_cause,
                "stage": "build" if eid != "err:npm-module" else "runtime",
                "category": category,
                "source": "curated_from_docs",
            },
            _prov(source_url, evidence),
        )
        add_edge(lang_id, eid, "HAS_TROUBLE_WITH", lang_prov[lang_id])

    for sid, text, code, strategy, source, evidence, priority in SOLUTIONS:
        sol_prov[sid] = _prov(source, evidence)
        add_node(
            sid,
            "Solution",
            {
                "id": sid,
                "text": text,
                "code": code,
                "strategy": strategy,
                "fix_pattern": strategy,
                "source": "curated_from_docs",
                "priority": priority,
            },
            sol_prov[sid],
        )

    for err, sol in ERROR_SOLUTION:
        add_edge(err, sol, "FIXES", sol_prov[sol])

    return KnowledgeGraph(nodes, edges)


def graph_stats(kg: KnowledgeGraph) -> dict[str, int]:
    from collections import Counter

    types = Counter(n.get("type") for n in kg.nodes)
    rels = Counter(e.get("type") for e in kg.edges)
    return {
        "nodes": len(kg.nodes),
        "edges": len(kg.edges),
        **{f"node:{k}": v for k, v in sorted(types.items())},
        **{f"rel:{k}": v for k, v in sorted(rels.items())},
    }
