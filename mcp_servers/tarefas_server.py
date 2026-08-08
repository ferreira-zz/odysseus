"""
tarefas_server.py

MCP server exposing the Notion "Tarefas" database (hub "Projetos e Tarefas",
workspace Gabriel's Notion): list/create tasks, move status, check deadlines,
and surface tasks marked as delegable to an agent.

Calls the Notion API directly over HTTPS — no Notion Workers/paid-plan
dependency. Requires NOTION_TAREFAS_TOKEN (a Notion internal integration
token shared only with the "Tarefas" and "Sistemas e Projetos" databases;
see automation/tarefas-agent-tools/README.md in the `gabriel` repo for setup
steps). Deliberately a separate token from the read-only one used by
notion-kanban-sync, per infra.md's "menor escopo possível" rule.
"""

import asyncio
import os
import re

import httpx
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

server = Server("tarefas")

NOTION_VERSION = "2025-09-03"
NOTION_API_BASE = "https://api.notion.com/v1"

TAREFAS_DS = "aa5c5664-f873-4e47-a167-ca9877eda8e2"
PROJETOS_DS = "b2bf31cf-0694-4118-b103-e280f8281e47"

STATUS_VALUES = ["A fazer", "Aguardando", "Fazendo", "Feita", "Arquivada"]
OPEN_STATUSES = ["A fazer", "Aguardando", "Fazendo"]
PRIORIDADE_VALUES = ["Baixa", "Média", "Alta"]
ESFORCO_VALUES = ["🟢 ≤15min", "🟡 ≤1h", "🟠 ≤meio dia", "🔴 dia+"]

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)


def _token() -> str:
    return os.environ.get("NOTION_TAREFAS_TOKEN", "").strip()


def _headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def _open_status_filter() -> dict:
    return {"or": [{"property": "Status", "status": {"equals": s}} for s in OPEN_STATUSES]}


async def _query_tarefas(client: httpx.AsyncClient, token: str, filter_obj: dict) -> list[dict]:
    resp = await client.post(
        f"{NOTION_API_BASE}/data_sources/{TAREFAS_DS}/query",
        headers=_headers(token),
        json={"filter": filter_obj, "page_size": 50, "sorts": [{"property": "Prazo", "direction": "ascending"}]},
    )
    resp.raise_for_status()
    return resp.json().get("results", [])


async def _resolve_projeto_id(client: httpx.AsyncClient, token: str, projeto: str) -> str | None:
    if _UUID_RE.match(projeto):
        return projeto
    resp = await client.post(
        f"{NOTION_API_BASE}/data_sources/{PROJETOS_DS}/query",
        headers=_headers(token),
        json={"filter": {"property": "Projeto", "title": {"contains": projeto}}, "page_size": 5},
    )
    resp.raise_for_status()
    results = resp.json().get("results", [])
    return results[0]["id"] if results else None


def _task_summary(page: dict) -> dict:
    props = page.get("properties", {})

    def prop(name: str) -> dict:
        return props.get(name) or {}

    title = prop("Nome da tarefa").get("title") or []
    status = prop("Status").get("status") or {}
    prioridade = prop("Prioridade").get("select") or {}
    esforco = prop("Esforço").get("select") or {}
    prazo = prop("Prazo").get("date") or {}
    fazer_em = prop("Fazer em").get("date") or {}
    return {
        "id": page.get("id", ""),
        "url": page.get("url", ""),
        "nome": title[0]["plain_text"] if title else "",
        "status": status.get("name"),
        "prioridade": prioridade.get("name"),
        "esforco": esforco.get("name"),
        "delegavel": bool(prop("Delegável").get("checkbox")),
        "prazo": prazo.get("start"),
        "fazer_em": fazer_em.get("start"),
        "projeto_ids": [r["id"] for r in prop("Projeto").get("relation") or []],
    }


def _format_tasks(tasks: list[dict]) -> str:
    if not tasks:
        return "Nenhuma tarefa encontrada."
    lines = [f"Encontradas {len(tasks)} tarefa(s):\n"]
    for t in tasks:
        marks = [m for m in (t["prioridade"], t["esforco"]) if m]
        if t["prazo"]:
            marks.append(f"prazo {t['prazo']}")
        if t["delegavel"]:
            marks.append("delegável")
        suffix = f" ({', '.join(marks)})" if marks else ""
        lines.append(f"- [{t['status']}] {t['nome']}{suffix} — id: {t['id']}")
    return "\n".join(lines)


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="manage_tarefas",
            description=(
                "Manage the 'Tarefas' Notion database (task tracker shared across Gabriel's "
                "ventures): list open tasks, create a task, move a task's status, check upcoming "
                "deadlines, or list tasks flagged as delegable to an agent."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list_open", "create", "update_status", "due_soon", "list_delegable"],
                        "description": "The action to perform",
                    },
                    "projeto": {"type": "string", "description": "Project name or ID (list_open/create filter)"},
                    "prioridade": {"type": "string", "enum": PRIORIDADE_VALUES, "description": "Priority (list_open filter, create)"},
                    "apenas_delegaveis": {"type": "boolean", "description": "list_open: only tasks flagged Delegável"},
                    "nome": {"type": "string", "description": "Task title (create)"},
                    "esforco": {"type": "string", "enum": ESFORCO_VALUES, "description": "Effort estimate (create)"},
                    "prazo": {"type": "string", "description": "Deadline, YYYY-MM-DD (create)"},
                    "delegavel": {"type": "boolean", "description": "Flag task as delegable to an agent (create)"},
                    "descricao": {"type": "string", "description": "Extra context/description (create)"},
                    "task_id": {"type": "string", "description": "Task page ID (update_status)"},
                    "novo_status": {"type": "string", "enum": STATUS_VALUES, "description": "New status (update_status)"},
                    "dias": {"type": "integer", "description": "Window in days from today (due_soon, default 3)"},
                },
                "required": ["action"],
            },
        )
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    if name != "manage_tarefas":
        return [TextContent(type="text", text=f"Unknown tool: {name}")]

    token = _token()
    if not token:
        return [TextContent(
            type="text",
            text="Error: NOTION_TAREFAS_TOKEN not configured. See automation/tarefas-agent-tools/README.md "
                 "(repo gabriel) for how to create a scoped Notion connection.",
        )]

    action = arguments.get("action", "")

    async with httpx.AsyncClient(timeout=20) as client:
        try:
            if action == "list_open":
                filters = [_open_status_filter()]
                projeto = (arguments.get("projeto") or "").strip()
                if projeto:
                    projeto_id = await _resolve_projeto_id(client, token, projeto)
                    if projeto_id:
                        filters.append({"property": "Projeto", "relation": {"contains": projeto_id}})
                prioridade = arguments.get("prioridade")
                if prioridade:
                    filters.append({"property": "Prioridade", "select": {"equals": prioridade}})
                if arguments.get("apenas_delegaveis"):
                    filters.append({"property": "Delegável", "checkbox": {"equals": True}})
                filter_obj = {"and": filters} if len(filters) > 1 else filters[0]
                results = await _query_tarefas(client, token, filter_obj)
                return [TextContent(type="text", text=_format_tasks([_task_summary(p) for p in results]))]

            elif action == "create":
                nome = (arguments.get("nome") or "").strip()
                if not nome:
                    return [TextContent(type="text", text="Error: create precisa de 'nome'")]
                properties: dict = {
                    "Nome da tarefa": {"title": [{"text": {"content": nome}}]},
                    "Status": {"status": {"name": "A fazer"}},
                }
                if arguments.get("prioridade"):
                    properties["Prioridade"] = {"select": {"name": arguments["prioridade"]}}
                if arguments.get("esforco"):
                    properties["Esforço"] = {"select": {"name": arguments["esforco"]}}
                if arguments.get("prazo"):
                    properties["Prazo"] = {"date": {"start": arguments["prazo"]}}
                if arguments.get("delegavel") is not None:
                    properties["Delegável"] = {"checkbox": bool(arguments["delegavel"])}
                if arguments.get("descricao"):
                    properties["Descrição da tarefa"] = {"rich_text": [{"text": {"content": arguments["descricao"]}}]}
                projeto = (arguments.get("projeto") or "").strip()
                if projeto:
                    projeto_id = await _resolve_projeto_id(client, token, projeto)
                    if projeto_id:
                        properties["Projeto"] = {"relation": [{"id": projeto_id}]}
                resp = await client.post(
                    f"{NOTION_API_BASE}/pages",
                    headers=_headers(token),
                    json={"parent": {"type": "data_source_id", "data_source_id": TAREFAS_DS}, "properties": properties},
                )
                resp.raise_for_status()
                page = resp.json()
                return [TextContent(type="text", text=f"Tarefa criada: {nome} — id: {page.get('id')} — {page.get('url')}")]

            elif action == "update_status":
                task_id = (arguments.get("task_id") or "").strip()
                novo_status = arguments.get("novo_status")
                if not task_id or novo_status not in STATUS_VALUES:
                    return [TextContent(type="text", text="Error: update_status precisa de 'task_id' e 'novo_status' válido")]
                resp = await client.patch(
                    f"{NOTION_API_BASE}/pages/{task_id}",
                    headers=_headers(token),
                    json={"properties": {"Status": {"status": {"name": novo_status}}}},
                )
                resp.raise_for_status()
                return [TextContent(type="text", text=f"Tarefa {task_id} movida para '{novo_status}'")]

            elif action == "due_soon":
                dias = arguments.get("dias") or 3
                from datetime import date, timedelta
                limite = (date.today() + timedelta(days=int(dias))).isoformat()
                filter_obj = {"and": [_open_status_filter(), {"property": "Prazo", "date": {"on_or_before": limite}}]}
                results = await _query_tarefas(client, token, filter_obj)
                return [TextContent(type="text", text=_format_tasks([_task_summary(p) for p in results]))]

            elif action == "list_delegable":
                filter_obj = {"and": [_open_status_filter(), {"property": "Delegável", "checkbox": {"equals": True}}]}
                results = await _query_tarefas(client, token, filter_obj)
                return [TextContent(type="text", text=_format_tasks([_task_summary(p) for p in results]))]

            else:
                return [TextContent(type="text", text=f"Error: Unknown action '{action}'.")]

        except httpx.HTTPStatusError as e:
            return [TextContent(type="text", text=f"Notion API error ({e.response.status_code}): {e.response.text[:500]}")]
        except Exception as e:
            return [TextContent(type="text", text=f"Error: {e}")]


async def run():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(run())
