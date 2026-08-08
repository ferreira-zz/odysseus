from fastapi import FastAPI
from fastapi.testclient import TestClient
from pathlib import Path

import routes.employee_registry_routes as routes


class FakeRegistry:
    def list_identities(self, **filters):
        return [{"id": "geraldo-maestro", "name": "Geraldo Maestro", "type": "employee", "adapters": {}}]

    def get_identity(self, identity_id):
        if identity_id != "geraldo-maestro":
            raise routes.EmployeeRegistryError("not found", status_code=404)
        return {"id": identity_id, "name": "Geraldo Maestro"}

    def hierarchy(self):
        return {"root": "geraldo-maestro", "edges": []}

    def projects(self):
        return [{"id": "gabriel", "coordinator": "eulalia-gabriel"}]

    def adapter_status(self):
        return {
            runtime: {"configured": 33, "expected": 33, "ready": True}
            for runtime in ("codex", "claude", "gemini")
        }

    def model_policy(self):
        return {"default_tier": "cheap_routine"}

    def status(self):
        return {"loaded": True, "identity_count": 45}

    def preview(self):
        return {"valid": True, "identity_count": 45, "activated": False}


def client(monkeypatch):
    monkeypatch.setattr(routes, "require_admin", lambda request: None)
    app = FastAPI()
    app.include_router(routes.setup_employee_registry_routes(FakeRegistry()))
    return TestClient(app)


def test_read_only_registry_routes(monkeypatch):
    api = client(monkeypatch)
    assert api.get("/api/employees").json()["items"][0]["id"] == "geraldo-maestro"
    assert api.get("/api/employees/geraldo-maestro").status_code == 200
    assert api.get("/api/employees/missing").status_code == 404
    assert api.get("/api/employees/hierarchy").json()["root"] == "geraldo-maestro"
    assert api.get("/api/employee-projects").json()["items"][0]["id"] == "gabriel"
    assert api.get("/api/employee-adapters/status").json()["codex"]["configured"] == 33
    assert api.get("/api/model-policy").json()["default_tier"] == "cheap_routine"
    assert api.get("/api/employee-registry/status").json()["identity_count"] == 45
    preview = api.post("/api/employee-registry/sync-preview")
    assert preview.status_code == 200
    assert preview.json()["activated"] is False
    assert api.post("/api/employees").status_code == 405
    assert api.put("/api/employees/geraldo-maestro").status_code == 405
    assert api.delete("/api/employees/geraldo-maestro").status_code == 405


def test_mobile_page_is_read_only_and_accessible():
    text = (routes.STATIC_EMPLOYEE_PAGE).read_text(encoding="utf-8")
    assert 'name="viewport"' in text
    assert "/api/employees" in text
    assert "/api/employees/hierarchy" in text
    assert "innerHTML" not in text
    assert "fetch(" in text
    assert 'method: "POST"' not in text
    assert 'data-tab="hierarchy" disabled' in text
    assert "if(!state.hierarchy||!state.policy)return" in text


def test_registry_routes_reject_non_admin_requests(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    app = FastAPI()
    app.state.auth_manager = type("Auth", (), {"is_configured": True, "is_admin": lambda self, user: False})()
    app.include_router(routes.setup_employee_registry_routes(FakeRegistry()))
    api = TestClient(app)
    assert api.get("/api/employees").status_code == 403
    assert api.get("/api/employees/hierarchy").status_code == 403
    assert api.post("/api/employee-registry/sync-preview").status_code == 403


def test_app_wires_the_defined_gnxez_source_variable():
    text = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    assert '_gnxez_source = os.getenv("GNXEZ_REGISTRY_DIR"' in text
    assert "EmployeeRegistryService(\n    _gnxez_source," in text
