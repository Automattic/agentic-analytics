import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "db", "lib"))
import lake  # noqa: E402


class LakeTest(unittest.TestCase):
    def test_data_root_env_override(self):
        os.environ["AGENTIC_ANALYTICS_DATA_DIR"] = "/tmp/lake-test"
        try:
            self.assertEqual(lake.data_root(), Path("/tmp/lake-test"))
        finally:
            del os.environ["AGENTIC_ANALYTICS_DATA_DIR"]

    def test_data_root_default(self):
        os.environ.pop("AGENTIC_ANALYTICS_DATA_DIR", None)
        self.assertEqual(lake.data_root(), Path(os.path.expanduser("~/.local/share/agentic-analytics")))

    def test_source_dir_and_catalog_path(self):
        root = Path("/tmp/lk")
        self.assertEqual(lake.source_dir("dpl", "events", root), Path("/tmp/lk/dpl/events"))
        self.assertEqual(lake.catalog_path(root), Path("/tmp/lk/catalog.duckdb"))


if __name__ == "__main__":
    unittest.main()
