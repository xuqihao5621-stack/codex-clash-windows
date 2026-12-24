"""Offline tests: python -B -m unittest discover -s tests"""
import json
import socket
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from files.auto import (Deployment, Stop, choose, environment, free_port, patched,
                        read, script, usable)

CONFIG = {"proxy-groups": [{"name":"Proxies"}], "rules":["MATCH,REJECT"]}
PROXIES = {
    "GLOBAL":{"type":"Selector", "now":"Proxies"},
    "Proxies":{"type":"Selector", "now":"test"},
    "test":{"type":"Http"},
}


class LocalFixture:
    def __init__(self):
        self.current = CONFIG
        self.fail = False

    def request(self, path):
        assert path == "/rules"
        return {"rules":[{"payload":"fixture"} for _ in self.current["rules"]]}

    def live(self, cfg):
        return "rule"

    def groups(self):
        return PROXIES

    def reload(self, cfg, mode, selections):
        self.current = cfg

    def verify(self, port, group, mode):
        if self.fail:
            raise Stop("test failure")


class TestDeployment(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root/"home"
        self.home.mkdir()
        (self.root/"clash-verge.yaml").write_text(json.dumps(CONFIG))
        (self.root/"profiles").mkdir()
        self.js = self.root/"profiles"/"Script.js"
        self.js.write_text("function main(config) { config.x = 1; return config; }")
        self.env = self.home/".env"
        self.client = LocalFixture()

    def run_action(self, action):
        Deployment(self.root, self.home, self.client).run(
            Namespace(action=action, group=None, port=None, replace_proxy=False))

    def test_dry_run_and_idempotence(self):
        before = read(self.js)
        self.run_action("plan")
        self.assertEqual(read(self.js), before)
        self.assertFalse(self.env.exists())
        self.run_action("apply")
        installed = read(self.js)
        self.assertIn(b"config.x = 1", installed)
        self.run_action("apply")
        self.assertEqual(read(self.js), installed)
        self.run_action("restore")
        self.assertEqual(read(self.js), before)
        self.assertFalse(self.env.exists())

    def test_rollback(self):
        self.env.write_bytes(b"OTHER=1\r\n")
        original = (read(self.js), read(self.env))
        self.client.fail = True
        with self.assertRaises(Stop):
            self.run_action("apply")
        self.assertEqual((read(self.js),read(self.env)),original)
        self.assertEqual(self.client.current,CONFIG)
        self.assertFalse((self.home/"codex-clash-backups"/"auto-v2.json").exists())

    def test_modified_config_is_not_clobbered(self):
        self.run_action("apply")
        self.env.write_bytes(b"NEW=42")
        with self.assertRaises(Stop):
            self.run_action("restore")
        self.assertEqual(read(self.env), b"NEW=42")

    def test_occupied_and_reserved_ports(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            sock.listen()
            with self.assertRaises(Stop):
                free_port(sock.getsockname()[1], {})
        self.assertNotIn(free_port(None,{"mixed-port":17897,"listeners":[{"port":17898}]}),
                         (17897,17898))

    def test_group_selection(self):
        self.assertTrue(usable("GLOBAL",PROXIES))
        self.assertEqual(choose(CONFIG,PROXIES),"Proxies")
        cfg = {"proxy-groups":[{"name":"A"},{"name":"B"}]}
        p = {**PROXIES,"A":{"type":"Selector","now":"test"},"B":{"type":"Selector","now":"test"}}
        with self.assertRaises(Stop):
            choose(cfg,p)
        self.assertEqual(choose(cfg,p,"B"),"B")
        for invalid in ("DIRECT","剩余流量","A"):
            p["A"]["now"]=invalid
            with self.assertRaises(Stop):
                choose(cfg,p,"A")

    def test_environment(self):
        src=b"KEY=1\r\nNO_PROXY=localhost,internal.test\r\n"
        after=environment(src,18999)
        self.assertIn(b"internal.test",after)
        self.assertTrue(after.startswith(b"KEY=1\r\n"))
        self.assertEqual(after.count(b":18999"),3)
        with self.assertRaises(Stop):
            environment(after,19000)
        self.assertEqual(environment(after,19000,True).count(b":19000"),3)
        with self.assertRaises(Stop):
            environment(b"NO_PROXY=*",19000)
        with self.assertRaises(Stop):
            environment(b"HTTPS_PROXY=https://proxy.invalid",19000,True)

    def test_unique_listener_and_plain_function(self):
        cfg = patched(CONFIG,"Proxies",19000)
        self.assertEqual(cfg["listeners"][0]["listen"],"127.0.0.1")
        with self.assertRaises(Stop):
            patched(cfg,"Proxies",19000)
        with self.assertRaises(Stop):
            script(b"const main = () => ({});","Proxies",19000)
        self.assertIn(b"port: 19000",script(b"","Proxies",19000))
