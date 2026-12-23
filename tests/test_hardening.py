import unittest
from apex_agent.cli import parser
from apex_agent.engine import onchain_config
from apex_agent.runtime import _exit_from_output, grok_session_commands
from apex_agent.storage import secret_name, secret_content

class HardeningTests(unittest.TestCase):
    def test_sandbox_default_workspace(self):
        self.assertEqual(parser().parse_args(["audit","x"]).sandbox,"workspace")
    def test_unknown_exit_not_success(self):
        self.assertEqual(_exit_from_output("boom"),1)
        self.assertEqual(_exit_from_output("exit: nope"),1)
    def test_session_traversal_rejected(self):
        self.assertEqual(grok_session_commands("/tmp","../../etc"),[])
    def test_secret_names_case_insensitive(self):
        self.assertTrue(secret_name(".ENV")); self.assertTrue(secret_name("cert.PEM")); self.assertTrue(secret_name("credentials.json"))
    def test_secret_content(self):
        self.assertTrue(secret_content(b"-----BEGIN PRIVATE KEY-----"))
        self.assertFalse(secret_content(b"hello world"))
    def test_onchain_rejects_bad(self):
        with self.assertRaises(ValueError): onchain_config("http://127.0.0.1:8545",0,None,[])
        with self.assertRaises(ValueError): onchain_config(None,1,None,[])
if __name__=="__main__": unittest.main()
