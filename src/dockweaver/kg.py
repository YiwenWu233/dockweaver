"""Knowledge graph model, provenance audit, and dual-path retrieval.

The graph is plain JSON so it is diff-able, reviewable, and needs no database
service.  Every node and edge must carry provenance; the audit helpers are
meant to be run in CI and before every experiment.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

NODE_TYPES = {
    "Language",
    "BaseImage",
    "Exemplar",
    "Instruction",
    "Rule",
    "Error",
    "Solution",
}
RELATION_TYPES = {
    "RECOMMENDS",
    "USES_IMAGE",
    "CONTAINS",
    "AVOIDS",
    "GOVERNED_BY",
    "VIOLATES",
    "TRIGGERS",
    "FIXES",
    "REPLACES",
    "HAS_TROUBLE_WITH",
    "FOLLOWS_RULE",
}
PROVENANCE_KEYS = {"source_type", "retrieved_at", "evidence"}
MAX_EVIDENCE_CHARS = 200


def _norm_repo(ref: str) -> str | None:
    if not ref:
        return None
    m = re.search(r"github\.com[/:]([^/\s]+)/([^/\s#?]+)", ref)
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    if repo.endswith(".git"):
        repo = repo[:-4]
    return f"{owner.lower()}/{repo.lower()}"


def _iter_provenance(entry: dict[str, Any]) -> Iterable[dict[str, Any]]:
    prov = entry.get("provenance")
    if isinstance(prov, dict):
        yield prov
        for value in prov.values():
            if isinstance(value, dict):
                yield value
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        yield item


def _check_provenance(prov: Any, label: str) -> list[str]:
    if not isinstance(prov, dict) or not PROVENANCE_KEYS <= prov.keys():
        missing = sorted(PROVENANCE_KEYS - set(prov or {})) if isinstance(prov, dict) else sorted(PROVENANCE_KEYS)
        return [f"{label}: missing provenance keys {missing}"]
    evidence = prov.get("evidence")
    if not isinstance(evidence, str) or not evidence.strip():
        return [f"{label}: provenance evidence must be a non-empty string"]
    if len(evidence) > MAX_EVIDENCE_CHARS:
        return [f"{label}: provenance evidence is {len(evidence)} chars (max {MAX_EVIDENCE_CHARS})"]
    return []


class KnowledgeGraph:
    def __init__(self, nodes: list[dict], edges: list[dict]):
        self.nodes = nodes
        self.edges = edges
        self.by_id = {n["id"]: n for n in nodes}
        self.out: dict[str, list[dict]] = defaultdict(list)
        self.inc: dict[str, list[dict]] = defaultdict(list)
        for e in edges:
            self.out[e["source"]].append(e)
            self.inc[e["target"]].append(e)

    @classmethod
    def load(cls, path: str | Path) -> "KnowledgeGraph":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data.get("nodes", []), data.get("edges", []))

    def save(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps({"nodes": self.nodes, "edges": self.edges}, indent=2, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )

    # ------------------------------------------------------------------
    # Validation / audits
    # ------------------------------------------------------------------
    def validate(self) -> list[str]:
        errors: list[str] = []
        ids = set()
        for node in self.nodes:
            nid = node.get("id")
            if not nid:
                errors.append("node without id")
                continue
            if nid in ids:
                errors.append(f"duplicate node id: {nid}")
            ids.add(nid)
            if node.get("type") not in NODE_TYPES:
                errors.append(f"{nid}: unknown node type {node.get('type')!r}")
            errors.extend(_check_provenance(node.get("provenance"), nid))
        for edge in self.edges:
            for end in ("source", "target"):
                if edge.get(end) not in ids:
                    errors.append(f"edge references missing {end}: {edge.get(end)!r}")
            if edge.get("type") not in RELATION_TYPES:
                errors.append(f"unknown relation type: {edge.get('type')!r}")
            errors.extend(
                _check_provenance(
                    edge.get("provenance"),
                    f"edge {edge.get('source')}->{edge.get('target')}",
                )
            )
        return errors

    def overlap_with_repos(self, eval_repos: Iterable[str]) -> dict[str, Any]:
        """Find any provenance that points at an evaluation repository."""
        eval_set = {r for r in (_norm_repo(u) or u.lower() for u in eval_repos) if r}
        hits: list[dict[str, Any]] = []
        for kind, collection in (("node", self.nodes), ("edge", self.edges)):
            for entry in collection:
                for prov in _iter_provenance(entry):
                    for key, value in prov.items():
                        values = value if isinstance(value, list) else [value]
                        for item in values:
                            if not isinstance(item, str):
                                continue
                            repo = _norm_repo(item)
                            if repo and repo in eval_set:
                                hits.append(
                                    {
                                        "kind": kind,
                                        "id": entry.get("id")
                                        or f"{entry.get('source')}->{entry.get('target')}",
                                        "repo": repo,
                                        "field": key,
                                    }
                                )
        return {"overlapping_repos": sorted({h["repo"] for h in hits}), "hits": hits}

    def source_type_counts(self) -> dict[str, int]:
        counts: Counter[str] = Counter()
        for node in self.nodes:
            prov = node.get("provenance") or {}
            counts[str(prov.get("source_type", "unknown"))] += 1
        return dict(counts)

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------
    @staticmethod
    def _norm_lang(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.lower())

    def _language_node(self, language: str) -> dict | None:
        target = self._norm_lang(language)
        for node in self.nodes:
            if node.get("type") == "Language":
                props = node.get("properties") or {}
                names = [str(props.get("name", "")), str(node.get("id", ""))]
                if any(target and target in self._norm_lang(n) for n in names):
                    return node
        return None

    def _neighbors(self, node_id: str, rel_type: str, direction: str = "out") -> list[dict]:
        bucket = self.out if direction == "out" else self.inc
        key = "target" if direction == "out" else "source"
        return [
            self.by_id[e[key]]
            for e in bucket.get(node_id, [])
            if e.get("type") == rel_type and e[key] in self.by_id
        ]

    def query_generation_path(self, language: str) -> dict[str, Any]:
        """Return base image, exemplar, good/bad instructions, and rules."""
        lang = self._language_node(language)
        result: dict[str, Any] = {
            "language": language,
            "base_image": None,
            "exemplar": None,
            "good_instructions": [],
            "bad_instructions": [],
        }
        if not lang:
            return result

        bases = self._neighbors(lang["id"], "RECOMMENDS")
        if bases:
            base = bases[0]
            result["base_image"] = {
                **{k: v for k, v in (base.get("properties") or {}).items()},
                "name": (base.get("properties") or {}).get("display_name")
                or (base.get("properties") or {}).get("name"),
                "provenance": _prov_summary(base),
                "evidence": _evidence_summary(base),
            }

        exemplars = [
            n
            for n in self.nodes
            if n.get("type") == "Exemplar"
            and self._norm_lang(language)
            and self._norm_lang(language)
            in self._norm_lang(str((n.get("properties") or {}).get("language", "")))
        ]
        if exemplars:
            ex = exemplars[0]
            result["exemplar"] = {
                "name": (ex.get("properties") or {}).get("name"),
                "content": (ex.get("properties") or {}).get("content", ""),
                "provenance": _prov_summary(ex),
                "evidence": _evidence_summary(ex),
            }

        for inst in self._neighbors(lang["id"], "CONTAINS"):
            props = inst.get("properties") or {}
            item = {
                "id": inst.get("id"),
                "code": props.get("text") or props.get("code"),
                "keyword": props.get("keyword"),
                "category": props.get("category"),
                "provenance": _prov_summary(inst),
                "evidence": _evidence_summary(inst),
            }
            rules = self._neighbors(inst["id"], "GOVERNED_BY") or self._neighbors(
                inst["id"], "VIOLATES"
            )
            if rules:
                rp = rules[0].get("properties") or {}
                item["rule_id"] = rules[0].get("id")
                item["rule_desc"] = rp.get("description") or rp.get("text")
            (result["good_instructions"] if props.get("is_good", True) else result["bad_instructions"]).append(item)
        return result

    def query_repair_path(self, error_log: str) -> dict[str, Any]:
        """Match a build error to Error/Solution nodes."""
        log_lower = (error_log or "").lower()
        best: tuple[int, dict] | None = None
        for node in self.nodes:
            if node.get("type") != "Error":
                continue
            props = node.get("properties") or {}
            signatures = props.get("log_signature") or []
            if isinstance(signatures, str):
                signatures = [signatures]
            score = sum(1 for sig in signatures if str(sig).lower() in log_lower)
            if score and (best is None or score > best[0]):
                best = (score, node)
        if best is None:
            return {"matched": False}

        err = best[1]
        solutions = sorted(
            self._neighbors(err["id"], "FIXES"),
            key=lambda node: (
                (node.get("properties") or {}).get("priority", 100),
                str(node.get("id") or ""),
            ),
        )
        return {
            "matched": True,
            "score": best[0],
            "error": {
                "id": err.get("id"),
                "symptom": (err.get("properties") or {}).get("symptom"),
                "root_cause": (err.get("properties") or {}).get("root_cause"),
                "category": (err.get("properties") or {}).get("category"),
                "provenance": _prov_summary(err),
                "evidence": _evidence_summary(err),
            },
            "solutions": [
                {
                    "id": s.get("id"),
                    "text": (s.get("properties") or {}).get("text"),
                    "code": (s.get("properties") or {}).get("code"),
                    "strategy": (s.get("properties") or {}).get("strategy"),
                    "provenance": _prov_summary(s),
                    "evidence": _evidence_summary(s),
                }
                for s in solutions
            ],
        }


def _prov_summary(node: dict) -> Any:
    prov = node.get("provenance") or {}
    return prov.get("source_url") or prov.get("source_ref") or prov.get("source_type")


def _evidence_summary(node: dict) -> str:
    prov = node.get("provenance") or {}
    return str(prov.get("evidence") or "")
