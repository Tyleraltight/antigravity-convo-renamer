# -*- coding: utf-8 -*-
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import renamer


class TestProtobufSafety(unittest.TestCase):
    def test_decode_varint_bounds_and_overflow(self):
        with self.assertRaises(ValueError):
            renamer.decode_varint(b"", 0)
        with self.assertRaises(ValueError):
            renamer.decode_varint(b"\x80", 0)
        with self.assertRaises(ValueError):
            renamer.decode_varint(b"\x80" * 11 + b"\x01", 0)

    def test_parse_proto_truncated_and_non_bytes(self):
        self.assertEqual(renamer.parse_proto(b"\x0a\x64ab"), [])
        self.assertEqual(renamer.parse_proto(b"\x09abcd"), [])
        self.assertEqual(renamer.parse_proto(b"\x0dabc"), [])
        self.assertEqual(renamer.parse_proto(12345), [])

    def test_extract_record_ignores_nested_field3_binary(self):
        wf1 = b"\x0a" + bytes([len("file:///e:/Demo")]) + b"file:///e:/Demo"
        wf3 = b"\x1a" + bytes([4]) + b"\x08\x01\x10\x02"
        pf1 = b"\x0a" + bytes([len(wf1 + wf3)]) + wf1 + wf3
        f17 = b"\x8a\x01" + bytes([len(pf1)]) + pf1
        f1 = b"\x0a" + bytes([4]) + b"Test"
        f2 = f1 + f17
        cid = "11111111-1111-1111-1111-111111111111"
        sub = b"\x0a" + bytes([len(cid)]) + cid.encode() + b"\x12" + bytes([len(f2)]) + f2
        rec = renamer._extract_pb_record(sub)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["curr_name"], "Test")
        self.assertIn("file:///e:/Demo", rec["proj_info"])
        self.assertNotIn("\x08", rec["proj_info"])


class TestServerDiscoveryAndSecurity(unittest.TestCase):
    def test_discover_filters_stale_pid_and_non_loopback(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "hub_1000.json"), "w", encoding="utf-8") as f:
                json.dump({"pid": 99999, "httpsPort": 999, "httpPort": 1000, "csrfToken": "tok1"}, f)
            with open(os.path.join(tmp, "hub_2000.json"), "w", encoding="utf-8") as f:
                json.dump({"pid": 222, "httpsPort": 1999, "httpPort": 2000, "csrfToken": "tok2"}, f)
            with open(os.path.join(tmp, "hub_3000.json"), "w", encoding="utf-8") as f:
                json.dump({"pid": 333, "httpsPort": 2999, "httpPort": 3000, "csrfToken": "tok3"}, f)

            class FakeProc:
                def __init__(self, pid):
                    if pid == 99999:
                        raise renamer.psutil.NoSuchProcess(pid)
                    self._pid = pid

                def name(self):
                    return "svchost.exe" if self._pid == 222 else "language_server.exe"

                def net_connections(self, kind="inet"):
                    if self._pid == 333:
                        return [
                            SimpleNamespace(status=renamer.psutil.CONN_LISTEN, laddr=SimpleNamespace(ip="127.0.0.1", port=2999)),
                            SimpleNamespace(status=renamer.psutil.CONN_LISTEN, laddr=SimpleNamespace(ip="0.0.0.0", port=3000)),
                        ]
                    return []

            with mock.patch.object(renamer, "DAEMON_DIR", tmp), \
                 mock.patch.object(renamer.psutil, "Process", side_effect=FakeProc), \
                 mock.patch.object(renamer.psutil, "process_iter", return_value=[]):
                cands = renamer.discover_language_server_candidates()

            self.assertEqual(cands, [(333, "tok3", "https", 2999)])

    def test_build_local_opener_bypasses_proxy(self):
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9999", "HTTPS_PROXY": "http://127.0.0.1:9999"}):
            opener = renamer.build_local_opener(renamer.ssl.create_default_context())
        proxy_handlers = [h for h in opener.handlers if isinstance(h, renamer.urllib.request.ProxyHandler)]
        self.assertEqual(proxy_handlers, [])


class TestCompactionAndRules(unittest.TestCase):
    def test_sidebar_compaction_chinese_and_english(self):
        cfg = renamer.load_rules_config(None)
        self.assertEqual(
            renamer.translate_and_compact("Project Architecture Review And Enhancement", cfg),
            "项目架构审查完善",
        )
        en = renamer.translate_and_compact("Unknown Library Migration Guide", cfg)
        self.assertLessEqual(len(en), cfg["max_eng_chars"])

        mixed = renamer.translate_and_compact("综合整理IT与非IT两份求职简历", cfg)
        self.assertTrue(mixed.endswith("求职简历"))

        raw_cmd = renamer.translate_and_compact(
            "/start 请在当前电商项目中同步接入 2.75% 的在线支付手续费（Stripe 附加费），要求如下：",
            cfg,
        )
        self.assertEqual(raw_cmd, "2.75% 在线支付手续费")
        self.assertEqual(renamer.translate_and_compact("API UI/UX Refinement", cfg), "API UI/UX优化")

    def test_custom_rules_json_workspace_and_translations(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "rules.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump({
                    "tech_allowlist": ["STRIPE"],
                    "custom_translations": {"stripe integration progress check": "Stripe支付进度"},
                    "workspace_rules": [{
                        "path_contains": "/coursework",
                        "skip_if_matches": "^CourseA-\\d+$",
                        "rules": [{
                            "match_any": ["coursea"],
                            "regex_extract": {"pattern": "week\\s*(\\d+)", "template": "CourseA-{1}", "fallback": "CourseA-Lab"}
                        }]
                    }]
                }, f, ensure_ascii=False)
            cfg = renamer.load_rules_config(cfg_path)
            self.assertEqual(renamer.translate_and_compact("Stripe Integration Progress Check", cfg), "Stripe支付进度")

            handled, title = renamer.match_workspace_rule("file:///e:/Work/coursework", "CourseA Week 4", "", cfg["workspace_rules"])
            self.assertTrue(handled)
            self.assertEqual(title, "CourseA-4")

            handled2, title2 = renamer.match_workspace_rule("file:///e:/Work/coursework", "CourseA-4", "", cfg["workspace_rules"])
            self.assertTrue(handled2)
            self.assertIsNone(title2)

    def test_get_user_prompts_handles_corrupt_tail_and_bad_uuid(self):
        self.assertEqual(renamer.get_user_prompts("../evil"), "")
        with tempfile.TemporaryDirectory() as tmp:
            cid = "11111111-1111-1111-1111-111111111111"
            log_dir = os.path.join(tmp, cid, ".system_generated", "logs")
            os.makedirs(log_dir)
            with open(os.path.join(log_dir, "transcript.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Hello world"}) + "\n")
                f.write('{"type": "USER_INPUT", "content": "truncated\n')
            self.assertEqual(renamer.get_user_prompts(cid, brain_dir=tmp), "Hello world")


class TestOilAgyTitleFeatures(unittest.TestCase):
    def test_sqlite_loads_subagent_and_archived_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "conversation_summaries.db")
            ann_dir = os.path.join(tmp, "annotations")
            os.makedirs(ann_dir)
            cid_main = "11111111-1111-1111-1111-111111111111"
            cid_sub = "22222222-2222-2222-2222-222222222222"
            cid_arch = "33333333-3333-3333-3333-333333333333"
            with open(os.path.join(ann_dir, f"{cid_arch}.pbtxt"), "w", encoding="utf-8") as f:
                f.write('title:"Archived Chat" archived:true')

            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE conversation_summaries "
                "(conversation_id TEXT, title TEXT, workspace_uris TEXT, project_id TEXT, "
                "parent_conversation_id TEXT, nesting_depth INTEGER)"
            )
            conn.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)", (cid_main, "Main Chat", '["file:///e:/P"]', "p1", "", 0))
            conn.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)", (cid_sub, "Subagent", '["file:///e:/P"]', "p1", cid_main, 1))
            conn.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)", (cid_arch, "Archived Chat", '["file:///e:/P"]', "p1", "", 0))
            conn.commit()
            conn.close()

            recs = {r["cid"]: r for r in renamer.load_conversations(db_path=db_path, pb_path=os.path.join(tmp, "missing.pb"), annotations_dir=ann_dir)}
            self.assertFalse(recs[cid_main]["is_subagent"])
            self.assertFalse(recs[cid_main]["archived"])
            self.assertTrue(recs[cid_sub]["is_subagent"])
            self.assertTrue(recs[cid_arch]["archived"])

    def test_project_conflict_disambiguation(self):
        titles = {"proj1": {"1122｜项目架构审查": {"cid-a"}}}
        resolved = renamer.resolve_project_conflict("1122｜项目架构审查", "cid-b", "proj1", titles)
        self.assertEqual(resolved, "1122｜项目架构审查-2")
        self.assertEqual(renamer.resolve_project_conflict("1122｜项目架构审查", "cid-a", "proj1", titles), "1122｜项目架构审查")

    def test_confirmation_only_turn_detection(self):
        turns = [
            {"id": "0", "text": "Implement login flow"},
            {"id": "2", "text": "好的"},
        ]
        self.assertTrue(renamer.is_confirmation_only_turn(turns, {"last_turn_id": "0", "confirmation_skips": 0}))
        self.assertFalse(renamer.is_confirmation_only_turn(turns, {"last_turn_id": "0", "confirmation_skips": 2}))

    def test_stop_hook_dispatch_spawns_worker_and_blocks_recursion(self):
        cid = "11111111-1111-1111-1111-111111111111"
        payload = json.dumps({"hookEventName": "Stop", "conversationId": cid, "fullyIdle": True})
        with mock.patch.object(sys, "stdin", io.StringIO(payload)), \
             mock.patch.object(sys, "stdout", io.StringIO()), \
             mock.patch.object(renamer.subprocess, "Popen") as popen_mock:
            rc = renamer.dispatch_stop_hook()
            self.assertEqual(rc, 0)
            self.assertEqual(popen_mock.call_count, 1)
            self.assertIn(cid, popen_mock.call_args[0][0])

        with mock.patch.dict(os.environ, {"AGY_RENAMER_WORKER": "1"}), \
             mock.patch.object(sys, "stdout", io.StringIO()), \
             mock.patch.object(renamer.subprocess, "Popen") as popen_mock:
            rc = renamer.dispatch_stop_hook()
            self.assertEqual(rc, 0)
            self.assertEqual(popen_mock.call_count, 0)

    def test_single_instance_mutex_blocks_reentry(self):
        if os.name != "nt":
            return
        with mock.patch.object(renamer, "MUTEX_NAME", "Local\\TestOpenSourceRenamerMutex"):
            h1 = renamer._acquire_single_instance_mutex()
            self.assertTrue(h1 and h1 is not False)
            try:
                h2 = renamer._acquire_single_instance_mutex()
                self.assertIs(h2, False)
            finally:
                renamer._get_kernel32().CloseHandle(h1)

    def test_prefixed_title_resummarizes_only_in_single_cid_hook_mode(self):
        cid = "11111111-1111-1111-1111-111111111111"
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "conversation_summaries.db")
            ann_dir = os.path.join(tmp, "annotations")
            brain_dir = os.path.join(tmp, "brain")
            state_dir = os.path.join(tmp, "state")
            os.makedirs(ann_dir)
            log_dir = os.path.join(brain_dir, cid, ".system_generated", "logs")
            os.makedirs(log_dir)
            with open(os.path.join(log_dir, "transcript.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "step_index": 0, "content": "Init plugin"}) + "\n")
                f.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "step_index": 4, "content": "Migrate OpenDesign MCP into Magpie"}) + "\n")

            conn = sqlite3.connect(db_path)
            conn.execute(
                "CREATE TABLE conversation_summaries "
                "(conversation_id TEXT, title TEXT, workspace_uris TEXT, project_id TEXT, "
                "parent_conversation_id TEXT, nesting_depth INTEGER)"
            )
            conn.execute("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)", (cid, "1202｜插件配置", '["file:///e:/P"]', "p1", "", 0))
            conn.commit()
            conn.close()

            cfg_path = os.path.join(tmp, "rules.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump({"llm_mode": "auto"}, f)

            captured_payloads = []

            class FakeResp:
                status = 200
                def __enter__(self): return self
                def __exit__(self, *args): return False
                def read(self): return b"{}"

            class FakeOpener:
                def open(self, req, timeout=5):
                    captured_payloads.append(json.loads(req.data.decode("utf-8")))
                    return FakeResp()

            # 1) Full batch scan (target_cid=None) must NOT call LLM on healthy prefixed title
            with mock.patch.object(renamer, "build_local_opener", return_value=FakeOpener()), \
                 mock.patch.object(renamer, "probe_language_server", return_value=(123, "tok", "https://127.0.0.1:9999")), \
                 mock.patch.object(renamer, "_llm_summarize_theme_with_status") as llm_mock:
                renamed, skipped, ok = renamer.run_rename_pass(
                    config_path=cfg_path, db_path=db_path, pb_path=os.path.join(tmp, "missing.pb"),
                    annotations_dir=ann_dir, brain_dir=brain_dir, state_dir=state_dir,
                )
                self.assertTrue(ok)
                self.assertEqual((renamed, skipped), (0, 1))
                self.assertEqual(llm_mock.call_count, 0)

            # 2) Single-cid hook returning 'keep' persists fingerprint without RPC call
            with mock.patch.object(renamer, "build_local_opener", return_value=FakeOpener()), \
                 mock.patch.object(renamer, "probe_language_server", return_value=(123, "tok", "https://127.0.0.1:9999")), \
                 mock.patch.object(renamer, "_llm_summarize_theme_with_status", return_value=("keep", None)) as llm_mock:
                renamed, skipped, ok = renamer.run_rename_pass(
                    config_path=cfg_path, target_cid=cid, db_path=db_path, pb_path=os.path.join(tmp, "missing.pb"),
                    annotations_dir=ann_dir, brain_dir=brain_dir, state_dir=state_dir,
                )
                self.assertTrue(ok)
                self.assertEqual((renamed, skipped), (0, 1))
                self.assertEqual(llm_mock.call_count, 1)
                saved = renamer.read_thread_state(cid, state_dir)
                self.assertEqual(saved.get("last_turn_id"), "4")
                self.assertTrue(saved.get("last_fingerprint"))

            # 3) New turn shifting topic + 'rename' updates prefixed title
            with open(os.path.join(log_dir, "transcript.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "step_index": 8, "content": "Fix OpenDesign headless pipe"}) + "\n")
            with mock.patch.object(renamer, "build_local_opener", return_value=FakeOpener()), \
                 mock.patch.object(renamer, "probe_language_server", return_value=(123, "tok", "https://127.0.0.1:9999")), \
                 mock.patch.object(renamer, "_llm_summarize_theme_with_status", return_value=("rename", "MCP迁移修复")):
                renamed, skipped, ok = renamer.run_rename_pass(
                    config_path=cfg_path, target_cid=cid, db_path=db_path, pb_path=os.path.join(tmp, "missing.pb"),
                    annotations_dir=ann_dir, brain_dir=brain_dir, state_dir=state_dir,
                )
                self.assertTrue(ok)
                self.assertEqual((renamed, skipped), (1, 0))
                self.assertEqual(captured_payloads[-1]["annotations"]["title"], "1202｜MCP迁移修复")

    def test_find_agy_cli_prefers_exe_over_cmd_shim_and_parses_fenced_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmd_path = os.path.join(tmp, "agy.cmd")
            exe_path = os.path.join(tmp, "agy.exe")
            open(cmd_path, "w").close()
            open(exe_path, "w").close()
            with mock.patch.object(renamer.os.path, "expandvars", return_value=os.path.join(tmp, "missing.exe")), \
                 mock.patch.object(renamer.os.path, "expanduser", return_value=os.path.join(tmp, "missing2.exe")), \
                 mock.patch.object(renamer.shutil, "which", return_value=cmd_path):
                self.assertEqual(renamer._find_agy_cli(), exe_path)

        parsed = renamer._parse_llm_json_response('```json\n{"action":"rename","theme":"猪角色设计"}\n```')
        self.assertEqual(parsed["theme"], "猪角色设计")


if __name__ == "__main__":
    unittest.main()
