"""antigravity_session_service / session_tools / session_manager 单元测试。

全部通过临时 RoutingPaths 与 mock LS RPC / RPC 返回运行，不碰本机真实 data/ 与真实会话。
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import antigravity_ls_discovery as lsd
from scripts import session_manager
from src.mcp.mcp_server import MCPContext, MCPServer
from src.mcp.tools import session_tools
from src.services import antigravity_session_service as svc


@pytest.fixture
def isolated_paths(tmp_path: Path) -> svc.RoutingPaths:
    data_dir = tmp_path / "data"
    ag_home = tmp_path / "ag_home"
    data_dir.mkdir(parents=True, exist_ok=True)
    ag_home.mkdir(parents=True, exist_ok=True)
    return svc.RoutingPaths(
        project_root=tmp_path,
        data_dir=data_dir,
        antigravity_home=ag_home,
        agentapi_bin=tmp_path / "agentapi",
    )


def _sample_projects() -> list[dict]:
    return [
        {
            "project_id": "34e98b23-4759-4c7d-85af-7330d8e5645e",
            "name": "astra_gateway",
            "workspace_uris": ["file:///Users/devuser/workspace/astra_gateway"],
            "default_branch": "main",
            "updated_at": "2026-09-03T00:04:47Z",
            "is_workspace_only": False,
        },
        {
            "project_id": "0bb9f0d3-519f-4fd3-932a-ec260200dab5",
            "name": "demo_app",
            "workspace_uris": ["file:///Users/devuser/workspace/demo_app"],
            "default_branch": "main",
            "updated_at": "2026-09-01T00:00:00Z",
            "is_workspace_only": False,
        },
    ]


class TestProjectResolutionAndListing:
    def test_resolve_project_by_id_name_uri_and_basename(self, tmp_path: Path):
        projects = _sample_projects()
        p_id, fb = svc.resolve_project("34E98B23-4759-4C7D-85AF-7330D8E5645E", projects)
        assert p_id and p_id["name"] == "astra_gateway" and fb is None

        p_name, _ = svc.resolve_project("Demo_App", projects)
        assert p_name and p_name["project_id"] == "0bb9f0d3-519f-4fd3-932a-ec260200dab5"

        p_uri, _ = svc.resolve_project(
            "file:///Users/devuser/workspace/astra_gateway", projects
        )
        assert p_uri and p_uri["name"] == "astra_gateway"

        p_base, _ = svc.resolve_project("demo_app", projects)
        assert p_base and p_base["name"] == "demo_app"

        local_dir = tmp_path / "unregistered_repo"
        local_dir.mkdir()
        p_none, fb_uri = svc.resolve_project(str(local_dir), projects)
        assert p_none is None
        assert fb_uri == local_dir.resolve().as_uri()

    def test_list_projects_filters_outside_of_project(
        self, isolated_paths, monkeypatch
    ):
        env = lsd.LSEnvironment(100, 52000, "tok", 0.0)

        def fake_rpc(_env, method, body):
            if method == "ListProjects":
                return {
                    "projectIds": [
                        "34e98b23-4759-4c7d-85af-7330d8e5645e",
                        "outside-of-project",
                    ]
                }
            if (
                method == "ReadProject"
                and body["id"] == "34e98b23-4759-4c7d-85af-7330d8e5645e"
            ):
                return {
                    "project": {
                        "id": "34e98b23-4759-4c7d-85af-7330d8e5645e",
                        "name": "astra_gateway",
                        "projectResources": {
                            "resources": [
                                {
                                    "gitFolder": {
                                        "folderUri": "file:///Users/devuser/workspace/astra_gateway",
                                        "defaultBranch": "main",
                                    }
                                }
                            ]
                        },
                    }
                }
            raise AssertionError(f"Unexpected RPC call: {method} {body}")

        monkeypatch.setattr(svc, "_call_ls_rpc", fake_rpc)
        res = svc.list_projects(paths=isolated_paths, ls_env=env)
        assert len(res) == 1
        assert res[0]["name"] == "astra_gateway"
        assert res[0]["workspace_uris"] == ["file:///Users/devuser/workspace/astra_gateway"]


class TestCreateConversation:
    def test_create_conversation_uses_project_env_config_and_binds_all(
        self, isolated_paths, monkeypatch
    ):
        env = lsd.LSEnvironment(100, 52000, "tok", 0.0)
        old_cid = "1c94cc94-f18b-44d6-96f5-5a27a5f9e2ce"
        new_cid = "0337b667-a4d2-44dc-86ea-e4c884ccd2b6"

        svc.bind_alias("gateway", old_cid, paths=isolated_paths)
        svc.bind_bot("ops", old_cid, paths=isolated_paths)
        svc.bind_active_conversation(old_cid, paths=isolated_paths)

        calls: list[tuple[str, dict]] = []

        def fake_rpc(_env, method, body):
            calls.append((method, body))
            if method == "ListProjects":
                return {"projectIds": ["34e98b23-4759-4c7d-85af-7330d8e5645e"]}
            if method == "ReadProject":
                return {
                    "project": {
                        "id": "34e98b23-4759-4c7d-85af-7330d8e5645e",
                        "name": "astra_gateway",
                        "projectResources": {
                            "resources": [
                                {
                                    "gitFolder": {
                                        "folderUri": "file:///Users/devuser/workspace/astra_gateway",
                                        "defaultBranch": "main",
                                    }
                                }
                            ]
                        },
                    }
                }
            if method == "StartCascade":
                assert "projectEnvConfig" in body
                assert "workspaceUris" not in body
                return {
                    "cascadeId": new_cid,
                    "projectEnvInfo": {
                        "workspaceUris": ["file:///Users/devuser/workspace/astra_gateway"]
                    },
                }
            if method == "UpdateConversationAnnotations":
                return {}
            if method == "GetAllCascadeTrajectories":
                return {
                    "trajectorySummaries": {
                        new_cid: {
                            "status": "CASCADE_RUN_STATUS_IDLE",
                            "stepCount": 0,
                            "trajectoryMetadata": {
                                "projectId": "34e98b23-4759-4c7d-85af-7330d8e5645e",
                                "workspaceUris": [
                                    "file:///Users/devuser/workspace/astra_gateway"
                                ],
                            },
                        }
                    }
                }
            raise AssertionError(f"Unexpected RPC {method}")

        monkeypatch.setattr(svc, "_call_ls_rpc", fake_rpc)
        monkeypatch.setattr(
            svc,
            "_send_initial_prompt_via_agentapi",
            Mock(side_effect=AssertionError("must not send prompt by default")),
        )

        result = svc.create_conversation(
            "astra_gateway",
            aliases=["astra"],
            bot_ids=["ops"],
            thread_ids=["om_thread_1"],
            root_id="om_root_1",
            chat_id="oc_group_1",
            set_active=True,
            bind_media_workorder=True,
            takeover_from=old_cid,
            paths=isolated_paths,
            ls_env=env,
        )

        assert result["conversation_id"] == new_cid
        assert result["binding_mode"] == "project_env_config"
        assert result["project_id"] == "34e98b23-4759-4c7d-85af-7330d8e5645e"
        assert result["initial_prompt_dispatched"] is False
        assert any(m == "UpdateConversationAnnotations" for m, _ in calls)

        assert json.loads(isolated_paths.aliases_file.read_text())["gateway"] == new_cid
        assert json.loads(isolated_paths.aliases_file.read_text())["astra"] == new_cid
        assert json.loads(isolated_paths.bot_map_file.read_text())["ops"] == new_cid
        assert (
            json.loads(isolated_paths.bot_map_file.read_text())["media_workorder"]
            == new_cid
        )
        assert isolated_paths.active_conv_file.read_text() == new_cid
        tmap = json.loads(isolated_paths.thread_map_file.read_text())
        assert tmap["om_thread_1"]["conversation_id"] == new_cid
        assert tmap["om_root_1"]["alias"] == "astra"


class TestThreadAndRoutingOperations:
    def test_bind_and_unbind_thread_and_reject_corrupt_json(self, isolated_paths):
        cid = "0337b667-a4d2-44dc-86ea-e4c884ccd2b6"
        svc.bind_alias("astra", cid, paths=isolated_paths)

        bound = svc.bind_thread(
            "om_t1",
            "ASTRA",
            root_id="om_root_t1",
            chat_id="oc_chat_1",
            paths=isolated_paths,
        )
        assert bound["bound_keys"] == ["om_t1", "om_root_t1"]
        assert bound["binding"]["conversation_id"] == cid
        assert bound["binding"]["alias"] == "astra"

        threads = svc.list_threads(conversation_id=cid, paths=isolated_paths)
        assert {item["thread_id"] for item in threads} == {"om_t1", "om_root_t1"}

        route = svc.resolve_route(
            bot_id="other_bot", root_id="om_root_t1", paths=isolated_paths
        )
        assert route["priority"] == "P1_THREAD_BINDING"
        assert route["conversation_id"] == cid

        unbound = svc.unbind_thread("om_t1", root_id="om_root_t1", paths=isolated_paths)
        assert unbound["removed"] is True
        assert svc.list_threads(conversation_id=cid, paths=isolated_paths) == []

        isolated_paths.thread_map_file.write_text("{corrupt", encoding="utf-8")
        with pytest.raises(svc.AntigravitySessionError, match="JSON 解析失败"):
            svc.bind_thread("om_t2", cid, paths=isolated_paths)

    def test_bind_active_rejects_non_uuid(self, isolated_paths):
        with pytest.raises(ValueError, match="合法 UUID"):
            svc.bind_active_conversation("media_workorder", paths=isolated_paths)

    def test_takeover_preserves_or_migrates_threads(self, isolated_paths):
        old_cid = "1c94cc94-f18b-44d6-96f5-5a27a5f9e2ce"
        new_cid = "0337b667-a4d2-44dc-86ea-e4c884ccd2b6"
        svc.bind_alias("ops", old_cid, paths=isolated_paths)
        svc.bind_bot("ops", old_cid, paths=isolated_paths)
        svc.bind_thread("om_hist_1", old_cid, paths=isolated_paths)
        svc.bind_active_conversation(old_cid, paths=isolated_paths)

        res1 = svc.takeover_conversation(old_cid, new_cid, paths=isolated_paths)
        assert res1["migrated_aliases"] == ["ops"]
        assert res1["migrated_bots"] == ["ops"]
        assert res1["updated_active_conversation"] is True
        assert res1["migrated_threads"] == []

        res2 = svc.takeover_conversation(
            old_cid, new_cid, include_threads=True, paths=isolated_paths
        )
        assert res2["migrated_threads"] == ["om_hist_1"]

    def test_list_conversations_enriches_sqlite_rows(self, isolated_paths):
        cid = "0337b667-a4d2-44dc-86ea-e4c884ccd2b6"
        conn = sqlite3.connect(str(isolated_paths.summaries_db_file))
        conn.execute(
            "CREATE TABLE conversation_summaries ("
            "conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, step_count INTEGER, "
            "last_modified_time TEXT, workspace_uris TEXT, status TEXT, source TEXT, "
            "project_id TEXT, parent_conversation_id TEXT)"
        )
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, '', ?, ?, ?, ?, '', ?, '')",
            (
                cid,
                "",
                0,
                "0001-01-01 00:00:00+00:00",
                '["file:///Users/devuser/workspace/astra_gateway"]',
                "CASCADE_RUN_STATUS_IDLE",
                "34e98b23-4759-4c7d-85af-7330d8e5645e",
            ),
        )
        conn.commit()
        conn.close()

        svc.bind_alias("astra", cid, paths=isolated_paths)
        svc.bind_active_conversation(cid, paths=isolated_paths)
        rows = svc.list_conversations(
            project="34e98b23-4759-4c7d-85af-7330d8e5645e", paths=isolated_paths
        )
        assert len(rows) == 1
        assert rows[0]["aliases"] == ["astra"]
        assert rows[0]["is_active_fallback"] is True


class TestMCPAndCLIExposure:
    def test_mcp_server_registers_and_dispatches_session_tools(
        self, isolated_paths, monkeypatch
    ):
        ctx = MCPContext(db_session=Mock(), registry=Mock(), security=Mock())
        server = MCPServer(ctx=ctx, name="astra-gateway", version="1.0.0")

        for tool_name in session_tools.TOOL_NAMES:
            assert tool_name in server.tools
            schema = server.tools[tool_name]
            assert schema["name"] == tool_name
            assert schema["inputSchema"]["type"] == "object"

        monkeypatch.setattr(session_tools.svc, "DEFAULT_PATHS", isolated_paths)
        monkeypatch.setattr(
            session_tools.svc,
            "list_projects",
            lambda **kw: _sample_projects(),
        )
        resp = asyncio.run(
            server._handle_call_tool(
                {
                    "id": 99,
                    "method": "tools/call",
                    "params": {"name": "antigravity_list_projects", "arguments": {}},
                }
            )
        )
        text = resp["result"]["content"][0]["text"]
        parsed = json.loads(text)
        assert parsed["success"] is True
        assert parsed["total"] == 2

        cid = "0337b667-a4d2-44dc-86ea-e4c884ccd2b6"
        bind_resp = asyncio.run(
            server._handle_call_tool(
                {
                    "id": 100,
                    "method": "tools/call",
                    "params": {
                        "name": "antigravity_bind_thread",
                        "arguments": {"thread_id": "om_mcp_1", "target": cid},
                    },
                }
            )
        )
        bind_parsed = json.loads(bind_resp["result"]["content"][0]["text"])
        assert bind_parsed["success"] is True
        assert bind_parsed["binding"]["conversation_id"] == cid

        status_resp = asyncio.run(
            server._handle_call_tool(
                {
                    "id": 101,
                    "method": "tools/call",
                    "params": {
                        "name": "antigravity_get_routing_status",
                        "arguments": {"thread_limit": None, "thread_id": "om_mcp_1"},
                    },
                }
            )
        )
        status_parsed = json.loads(status_resp["result"]["content"][0]["text"])
        assert status_parsed["success"] is True
        assert status_parsed["resolved_route"]["priority"] == "P1_THREAD_BINDING"
        assert status_parsed["resolved_route"]["conversation_id"] == cid

        conv_resp = asyncio.run(
            server._handle_call_tool(
                {
                    "id": 102,
                    "method": "tools/call",
                    "params": {
                        "name": "antigravity_list_conversations",
                        "arguments": {"limit": None},
                    },
                }
            )
        )
        conv_parsed = json.loads(conv_resp["result"]["content"][0]["text"])
        assert conv_parsed["success"] is True
        assert conv_parsed["conversations"] == []

    def test_cli_parser_and_status_execution(self, monkeypatch, capsys):
        monkeypatch.setattr(
            session_manager.svc,
            "get_routing_status",
            lambda thread_limit=20: {
                "active_conversation": "x",
                "thread_limit": thread_limit,
            },
        )
        rc = session_manager.main(["status", "--json", "--thread-limit", "5"])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out == {"active_conversation": "x", "thread_limit": 5}
