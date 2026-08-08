import json
from pathlib import Path

import pytest

from src.employee_registry import EmployeeRegistryError, EmployeeRegistryService


def write_fixture(root: Path, *, valid: bool = True) -> None:
    employees = [
        {
            "id": "geraldo-maestro" if index == 0 else f"employee-{index}",
            "name": f"Employee {index}",
            "function": "coordinator",
            "scope": "global",
            "importable": index != 0,
            "profile": "EMPLOYEE.md",
            "default_model_tier": "standard",
        }
        for index in range(12)
    ]
    agents = [
        {
            "id": f"agent-{index}",
            "name": f"Agent {index}",
            "company": "Gnxez",
            "area": "Test",
            "profile": f".codex/agents/agent_{index}.toml",
            "adapters": {
                "codex": f".codex/agents/agent_{index}.toml",
                "claude": f".claude/agents/agent-{index}.md",
                "gemini": f".gemini/agents/agent-{index}.md",
            },
            "importable": True,
            "default_model_tier": "standard",
        }
        for index in range(33)
    ]
    identities = [*employees, *agents]
    hierarchy = [
        {"subject": item["id"], "supervisor": "geraldo-maestro"}
        for item in identities
        if item["id"] != "geraldo-maestro"
    ]
    # One agent coordinates peers inside the same company context.
    next(edge for edge in hierarchy if edge["subject"] == "agent-0")["supervisor"] = "agent-1"
    registry = {
        "schema_version": "3.0.0" if valid else "2.0.0",
        "repository": "https://github.com/ferreira-zz/gnexz",
        "root_employee": "geraldo-maestro",
        "employees": employees,
        "agent_roots": {"codex": ".codex/agents", "claude": ".claude/agents", "gemini": ".gemini/agents"},
        "agents": agents,
        "aliases": [
            {"id": "old-agent", "target": "agent-0", "status": "renamed"},
            {"id": "retired-agent", "status": "retired", "migration_targets": ["agent-1"]},
        ],
        "hierarchy": hierarchy,
        "model_policy": "model-policy.yaml",
        "runtime_resolution": {"contract": "contracts/runtime-resolution.schema.json", "index": "runtime-index.json"},
    }
    policy = {
        "schema_version": "1.0.0",
        "identity_does_not_pin_provider": True,
        "default_tier": "cheap_routine",
        "tiers": {name: {"class": label} for name, label in {
            "local_free": "Local", "cheap_routine": "Luna", "standard": "Terra", "premium": "Sol"
        }.items()},
        "escalate_when": ["sensitive_data"],
    }
    index = {
        "schema_version": "1.0.0",
        "registry_schema_version": "3.0.0",
        "root_employee": "geraldo-maestro",
        "model_policy": "model-policy.yaml",
        "identities": {item["id"]: {"name": item["name"]} for item in identities},
        "aliases": {
            "old-agent": {"status": "renamed", "target": "agent-0", "message": "use agent-0"},
            "retired-agent": {
                "status": "retired",
                "migration_targets": ["agent-1"],
                "message": "choose migration target",
            },
        },
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "registry.yaml").write_text(json.dumps(registry), encoding="utf-8")
    (root / "model-policy.yaml").write_text(json.dumps(policy), encoding="utf-8")
    (root / "runtime-index.json").write_text(json.dumps(index), encoding="utf-8")


def test_service_loads_valid_snapshot_and_computes_integrity(tmp_path):
    write_fixture(tmp_path)
    service = EmployeeRegistryService(tmp_path, commit="a" * 40)
    status = service.status()
    assert status["loaded"] is True
    assert status["identity_count"] == 45
    assert status["commit"] == "a" * 40
    assert len(status["registry_sha256"]) == 64
    assert len(status["policy_sha256"]) == 64
    assert len(service.list_identities()) == 45
    assert service.projects()[0]["coordinator"] == "agent-1"


def test_alias_resolution_and_retirement_are_explicit(tmp_path):
    write_fixture(tmp_path)
    service = EmployeeRegistryService(tmp_path)
    resolved = service.get_identity("old-agent")
    assert resolved["id"] == "agent-0"
    assert resolved["resolved_from"] == "old-agent"
    with pytest.raises(EmployeeRegistryError, match="retired") as error:
        service.get_identity("retired-agent")
    assert error.value.status_code == 410
    assert error.value.details["migration_targets"] == ["agent-1"]


def test_invalid_preview_does_not_replace_active_snapshot(tmp_path):
    active = tmp_path / "active"
    invalid = tmp_path / "invalid"
    write_fixture(active)
    write_fixture(invalid, valid=False)
    service = EmployeeRegistryService(active)
    before = service.status()["registry_sha256"]
    with pytest.raises(EmployeeRegistryError, match="schema_version"):
        service.preview(invalid)
    assert service.status()["registry_sha256"] == before
    assert service.status()["identity_count"] == 45


def test_source_files_are_size_bounded(tmp_path):
    write_fixture(tmp_path)
    (tmp_path / "registry.yaml").write_bytes(b"{" + b" " * (2 * 1024 * 1024))
    with pytest.raises(EmployeeRegistryError, match="too large"):
        EmployeeRegistryService(tmp_path, max_file_bytes=1024)


def test_source_reads_are_limited_at_the_file_handle(tmp_path, monkeypatch):
    write_fixture(tmp_path)
    original_open = Path.open
    read_sizes = []

    class TrackingReader:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            self.handle.__enter__()
            return self

        def __exit__(self, *args):
            return self.handle.__exit__(*args)

        def read(self, size=-1):
            read_sizes.append(size)
            return self.handle.read(size)

    def tracked_open(path, *args, **kwargs):
        handle = original_open(path, *args, **kwargs)
        return TrackingReader(handle) if path.name == "registry.yaml" else handle

    monkeypatch.setattr(Path, "open", tracked_open)
    EmployeeRegistryService(tmp_path)
    assert read_sizes == [2 * 1024 * 1024 + 1]


def test_filesystem_read_errors_are_normalized(tmp_path):
    write_fixture(tmp_path)
    registry = tmp_path / "registry.yaml"
    registry.unlink()
    registry.mkdir()
    with pytest.raises(EmployeeRegistryError, match="unable to read source file") as error:
        EmployeeRegistryService(tmp_path)
    assert error.value.status_code == 503


def test_yaml_documents_accept_comments_and_unquoted_keys(tmp_path):
    write_fixture(tmp_path)
    (tmp_path / "model-policy.yaml").write_text(
        """# canonical policy
schema_version: 1.0.0
identity_does_not_pin_provider: true
default_tier: cheap_routine
tiers:
  local_free: {class: Local}
  cheap_routine: {class: Luna}
  standard: {class: Terra}
  premium: {class: Sol}
escalate_when: [sensitive_data]
""",
        encoding="utf-8",
    )
    assert EmployeeRegistryService(tmp_path).status()["loaded"] is True


@pytest.mark.parametrize(
    ("document", "field", "value", "message"),
    [
        ("registry.yaml", "aliases", [None], "aliases"),
        ("registry.yaml", "hierarchy", [None] * 44, "hierarchy edge"),
        ("runtime-index.json", "identities", [], "runtime index identities"),
    ],
)
def test_malformed_nested_shapes_fail_cleanly(tmp_path, document, field, value, message):
    write_fixture(tmp_path)
    path = tmp_path / document
    data = json.loads(path.read_text(encoding="utf-8"))
    data[field] = value
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(EmployeeRegistryError, match=message):
        EmployeeRegistryService(tmp_path)


@pytest.mark.parametrize(
    ("document", "path_parts", "value", "message"),
    [
        ("registry.yaml", ("hierarchy", 0, "subject"), [], "hierarchy subjects"),
        ("registry.yaml", ("aliases", 1, "migration_targets"), [[]], "migration targets"),
        ("registry.yaml", ("agents", 0, "adapters"), None, "agent adapters"),
        ("registry.yaml", ("agents", 0, "company"), [], "agent display fields"),
        ("model-policy.yaml", ("tiers", "standard", "class"), [], "tier class"),
        ("model-policy.yaml", ("tiers", "standard", "use_for"), "invalid", "tier use_for"),
    ],
)
def test_malformed_consumed_fields_fail_as_registry_errors(tmp_path, document, path_parts, value, message):
    write_fixture(tmp_path)
    path = tmp_path / document
    data = json.loads(path.read_text(encoding="utf-8"))
    target = data
    for part in path_parts[:-1]:
        target = target[part]
    target[path_parts[-1]] = value
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(EmployeeRegistryError, match=message):
        EmployeeRegistryService(tmp_path)
