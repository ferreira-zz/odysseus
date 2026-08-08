"""Read-only GNXEZ employee registry snapshots.

The service reads three bounded, JSON-compatible files from a configured local
checkout. It never runs Git, fetches URLs, writes the checkout, or mutates the
last valid snapshot after a failed preview.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
import yaml
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class EmployeeRegistryError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 422, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.details = details or {}


@dataclass(frozen=True)
class _Snapshot:
    registry: dict[str, Any]
    policy: dict[str, Any]
    runtime_index: dict[str, Any]
    registry_sha256: str
    policy_sha256: str
    runtime_index_sha256: str


class EmployeeRegistryService:
    FILES = ("registry.yaml", "model-policy.yaml", "runtime-index.json")

    def __init__(
        self,
        source_dir: str | Path,
        *,
        commit: str | None = None,
        max_file_bytes: int = 2 * 1024 * 1024,
        autoload: bool = True,
    ) -> None:
        self.source_dir = Path(source_dir).expanduser().resolve()
        self.max_file_bytes = max_file_bytes
        self.commit = commit if commit and re.fullmatch(r"[0-9a-f]{40}", commit) else None
        self._snapshot: _Snapshot | None = None
        self._last_error: str | None = None
        if autoload:
            self.activate_from_source()

    def _read_document(self, root: Path, name: str) -> tuple[dict[str, Any], str]:
        try:
            path = (root / name).resolve()
        except OSError as exc:
            raise EmployeeRegistryError(f"unable to resolve source file: {name}", status_code=503) from exc
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise EmployeeRegistryError(f"invalid source path for {name}") from exc
        try:
            with path.open("rb") as handle:
                raw = handle.read(self.max_file_bytes + 1)
        except OSError as exc:
            raise EmployeeRegistryError(f"unable to read source file: {name}", status_code=503) from exc
        if len(raw) > self.max_file_bytes:
            raise EmployeeRegistryError(f"source file too large: {name}")
        try:
            text = raw.decode("utf-8")
            parsed = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
        except (UnicodeDecodeError, json.JSONDecodeError, yaml.YAMLError) as exc:
            raise EmployeeRegistryError(f"invalid registry document: {name}") from exc
        if not isinstance(parsed, dict):
            raise EmployeeRegistryError(f"source document must be an object: {name}")
        return parsed, hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _validate(registry: dict[str, Any], policy: dict[str, Any], runtime_index: dict[str, Any]) -> None:
        required_tiers = {"local_free", "cheap_routine", "standard", "premium"}
        if registry.get("schema_version") != "3.0.0":
            raise EmployeeRegistryError("unsupported registry schema_version")
        employees = registry.get("employees")
        agents = registry.get("agents")
        if not isinstance(employees, list) or not isinstance(agents, list):
            raise EmployeeRegistryError("employees and agents must be arrays")
        identities = [*employees, *agents]
        if not all(isinstance(item, dict) for item in identities):
            raise EmployeeRegistryError("every active identity must be an object")
        ids = [item.get("id") for item in identities]
        if len(identities) != 45 or not all(isinstance(item, str) for item in ids) or len(set(ids)) != 45:
            raise EmployeeRegistryError("registry must contain 45 unique active identities")
        for item in employees:
            if not all(isinstance(item.get(field), str) for field in ("name", "function", "scope", "default_model_tier")):
                raise EmployeeRegistryError("employee display fields must be strings")
            if item["default_model_tier"] not in required_tiers:
                raise EmployeeRegistryError("employee model tier is invalid")
        for item in agents:
            if not all(isinstance(item.get(field), str) for field in ("name", "company", "area", "default_model_tier")):
                raise EmployeeRegistryError("agent display fields must be strings")
            adapters = item.get("adapters")
            if (
                not isinstance(adapters, dict)
                or set(adapters) != {"codex", "claude", "gemini"}
                or not all(isinstance(value, str) and value for value in adapters.values())
            ):
                raise EmployeeRegistryError("agent adapters must define three string paths")
            if item["default_model_tier"] not in required_tiers:
                raise EmployeeRegistryError("agent model tier is invalid")
        root = registry.get("root_employee")
        if root not in ids:
            raise EmployeeRegistryError("root_employee must resolve to an active identity")
        hierarchy = registry.get("hierarchy")
        if not isinstance(hierarchy, list) or len(hierarchy) != 44:
            raise EmployeeRegistryError("hierarchy must contain one edge for every non-root identity")
        if not all(isinstance(edge, dict) for edge in hierarchy):
            raise EmployeeRegistryError("every hierarchy edge must be an object")
        subjects = [edge.get("subject") for edge in hierarchy]
        if not all(isinstance(subject, str) for subject in subjects) or set(subjects) != set(ids) - {root} or len(subjects) != 44:
            raise EmployeeRegistryError("hierarchy subjects are invalid")
        id_set = set(ids)
        parent: dict[str, str] = {}
        for edge in hierarchy:
            if not isinstance(edge.get("supervisor"), str) or edge.get("subject") not in id_set or edge.get("supervisor") not in id_set:
                raise EmployeeRegistryError("hierarchy references an inactive identity")
            for role in ("gate", "reviewer"):
                if role in edge and (not isinstance(edge[role], str) or edge[role] not in id_set):
                    raise EmployeeRegistryError(f"hierarchy {role} references an inactive identity")
            parent[edge["subject"]] = edge["supervisor"]
        for subject in parent:
            node = subject
            seen = {subject}
            while node in parent:
                node = parent[node]
                if node in seen:
                    raise EmployeeRegistryError("hierarchy contains a cycle")
                seen.add(node)
            if node != root:
                raise EmployeeRegistryError("hierarchy does not converge to root_employee")
        aliases = registry.get("aliases")
        if not isinstance(aliases, list) or not all(isinstance(alias, dict) for alias in aliases):
            raise EmployeeRegistryError("aliases must be an array")
        alias_ids = [alias.get("id") for alias in aliases]
        if not all(isinstance(item, str) for item in alias_ids) or len(alias_ids) != len(set(alias_ids)):
            raise EmployeeRegistryError("alias IDs must be unique strings")
        for alias in aliases:
            status = alias.get("status")
            if status == "renamed":
                if alias.get("target") not in id_set:
                    raise EmployeeRegistryError("renamed alias target must be active")
            elif status == "retired":
                targets = alias.get("migration_targets")
                if (
                    not isinstance(targets, list)
                    or not targets
                    or not all(isinstance(target, str) for target in targets)
                    or not set(targets) <= id_set
                ):
                    raise EmployeeRegistryError("retired alias migration targets must be active")
            else:
                raise EmployeeRegistryError("alias status is invalid")
        if policy.get("identity_does_not_pin_provider") is not True:
            raise EmployeeRegistryError("model policy must keep identities provider-neutral")
        tiers = policy.get("tiers")
        if not isinstance(tiers, dict) or set(tiers) != required_tiers or not all(isinstance(value, dict) for value in tiers.values()):
            raise EmployeeRegistryError("model policy tiers are incomplete")
        if policy.get("default_tier") not in required_tiers:
            raise EmployeeRegistryError("model policy default tier is invalid")
        for tier in tiers.values():
            if not isinstance(tier.get("class"), str):
                raise EmployeeRegistryError("model policy tier class must be a string")
            use_for = tier.get("use_for", [])
            if not isinstance(use_for, list) or not all(isinstance(value, str) for value in use_for):
                raise EmployeeRegistryError("model policy tier use_for must be a string array")
        index_identities = runtime_index.get("identities")
        if not isinstance(index_identities, dict) or not all(isinstance(value, dict) for value in index_identities.values()):
            raise EmployeeRegistryError("runtime index identities must be an object map")
        index_ids = set(index_identities)
        if runtime_index.get("registry_schema_version") != "3.0.0" or index_ids != id_set:
            raise EmployeeRegistryError("runtime index does not match the registry")
        index_aliases = runtime_index.get("aliases")
        if not isinstance(index_aliases, dict) or set(index_aliases) != set(alias_ids):
            raise EmployeeRegistryError("runtime index aliases do not match the registry")
        for alias in aliases:
            indexed = index_aliases.get(alias["id"])
            if not isinstance(indexed, dict) or indexed.get("status") != alias["status"]:
                raise EmployeeRegistryError("runtime alias metadata is invalid")
            if alias["status"] == "renamed" and indexed.get("target") != alias["target"]:
                raise EmployeeRegistryError("runtime renamed alias target is invalid")
            if alias["status"] == "retired" and indexed.get("migration_targets") != alias["migration_targets"]:
                raise EmployeeRegistryError("runtime retired alias targets are invalid")

    def _build_snapshot(self, source_dir: str | Path | None = None) -> _Snapshot:
        root = Path(source_dir).expanduser().resolve() if source_dir is not None else self.source_dir
        registry, registry_hash = self._read_document(root, "registry.yaml")
        policy, policy_hash = self._read_document(root, "model-policy.yaml")
        runtime_index, runtime_hash = self._read_document(root, "runtime-index.json")
        try:
            self._validate(registry, policy, runtime_index)
        except EmployeeRegistryError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise EmployeeRegistryError("malformed nested registry snapshot") from exc
        return _Snapshot(registry, policy, runtime_index, registry_hash, policy_hash, runtime_hash)

    def activate_from_source(self) -> dict[str, Any]:
        try:
            candidate = self._build_snapshot()
        except EmployeeRegistryError as exc:
            self._last_error = str(exc)
            raise
        self._snapshot = candidate
        self._last_error = None
        return self.status()

    def preview(self, source_dir: str | Path | None = None) -> dict[str, Any]:
        candidate = self._build_snapshot(source_dir)
        return {
            "valid": True,
            "activated": False,
            "identity_count": len(candidate.runtime_index["identities"]),
            "registry_sha256": candidate.registry_sha256,
            "policy_sha256": candidate.policy_sha256,
            "runtime_index_sha256": candidate.runtime_index_sha256,
        }

    def _active(self) -> _Snapshot:
        if self._snapshot is None:
            raise EmployeeRegistryError("GNXEZ registry is not loaded", status_code=503, details={"last_error": self._last_error})
        return self._snapshot

    def status(self) -> dict[str, Any]:
        if self._snapshot is None:
            return {"loaded": False, "identity_count": 0, "commit": self.commit, "last_error": self._last_error}
        return {
            "loaded": True,
            "identity_count": len(self._snapshot.runtime_index["identities"]),
            "commit": self.commit,
            "registry_sha256": self._snapshot.registry_sha256,
            "policy_sha256": self._snapshot.policy_sha256,
            "runtime_index_sha256": self._snapshot.runtime_index_sha256,
            "last_error": self._last_error,
        }

    def _identity_records(self) -> list[dict[str, Any]]:
        snapshot = self._active()
        edges = {edge["subject"]: edge for edge in snapshot.registry["hierarchy"]}
        records = []
        for identity_type, items in (("employee", snapshot.registry["employees"]), ("agent", snapshot.registry["agents"])):
            for source in items:
                item = copy.deepcopy(source)
                item["type"] = identity_type
                item["hierarchy"] = copy.deepcopy(edges.get(item["id"], {"subject": item["id"], "supervisor": None}))
                records.append(item)
        return records

    def list_identities(
        self,
        *,
        q: str | None = None,
        company: str | None = None,
        tier: str | None = None,
        runtime: str | None = None,
    ) -> list[dict[str, Any]]:
        records = self._identity_records()
        if q:
            needle = q.casefold()
            records = [item for item in records if needle in f"{item.get('id', '')} {item.get('name', '')} {item.get('area', '')}".casefold()]
        if company:
            records = [item for item in records if str(item.get("company", item.get("scope", ""))).casefold() == company.casefold()]
        if tier:
            records = [item for item in records if item.get("default_model_tier") == tier]
        if runtime:
            records = [item for item in records if runtime in item.get("adapters", {})]
        return records

    def get_identity(self, identity_id: str) -> dict[str, Any]:
        snapshot = self._active()
        requested = identity_id
        aliases = {alias["id"]: alias for alias in snapshot.registry["aliases"]}
        alias = aliases.get(identity_id)
        if alias and alias.get("status") == "retired":
            raise EmployeeRegistryError(
                f"identity is retired: {identity_id}",
                status_code=410,
                details={"migration_targets": alias.get("migration_targets", [])},
            )
        if alias:
            identity_id = alias["target"]
        match = next((item for item in self._identity_records() if item["id"] == identity_id), None)
        if match is None:
            raise EmployeeRegistryError(f"identity not found: {requested}", status_code=404)
        if requested != identity_id:
            match["resolved_from"] = requested
        return match

    def hierarchy(self) -> dict[str, Any]:
        snapshot = self._active()
        return {"root": snapshot.registry["root_employee"], "edges": copy.deepcopy(snapshot.registry["hierarchy"])}

    @staticmethod
    def _slug(value: str) -> str:
        normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
        return re.sub(r"[^a-z0-9]+", "-", normalized.casefold()).strip("-")

    def projects(self) -> list[dict[str, Any]]:
        records = self._identity_records()
        agents = [item for item in records if item["type"] == "agent"]
        projects = []
        for company in sorted({item.get("company", "") for item in agents}):
            members = [item for item in agents if item.get("company") == company]
            supervisors = sorted({item["hierarchy"].get("supervisor") for item in members if item["hierarchy"].get("supervisor")})
            member_ids = {item["id"] for item in members}
            internal_coordinators = sorted(member_ids.intersection(supervisors))
            if len(internal_coordinators) == 1:
                coordinator = internal_coordinators[0]
            elif len(supervisors) == 1:
                coordinator = supervisors[0]
            else:
                coordinator = None
            projects.append({
                "id": self._slug(company),
                "name": company,
                "coordinator": coordinator,
                "member_count": len(members),
            })
        return projects

    def adapter_status(self) -> dict[str, Any]:
        agents = [item for item in self._identity_records() if item["type"] == "agent"]
        return {
            runtime: {
                "configured": sum(runtime in item.get("adapters", {}) for item in agents),
                "expected": len(agents),
                "ready": all(runtime in item.get("adapters", {}) for item in agents),
            }
            for runtime in ("codex", "claude", "gemini")
        }

    def model_policy(self) -> dict[str, Any]:
        return copy.deepcopy(self._active().policy)
