import shutil
import subprocess
import unittest
from pathlib import Path

PRODUCT_ROOT = Path(__file__).resolve().parent.parent
NODE_TEST_DIR = PRODUCT_ROOT / "extension" / "node_tests"


@unittest.skipUnless(shutil.which("node"), "node is not available")
class ExtensionNodeTests(unittest.TestCase):
    def test_extension_node_tests(self):
        test_files = sorted(NODE_TEST_DIR.glob("*.test.mjs"))
        self.assertTrue(test_files, f"no node tests found in {NODE_TEST_DIR}")
        result = subprocess.run(
            ["node", "--test", "--test-force-exit", *[str(path) for path in test_files]],
            cwd=str(PRODUCT_ROOT),
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(
            result.returncode,
            0,
            "node --test failed:\n" + result.stdout + result.stderr,
        )


if __name__ == "__main__":
    unittest.main()
