import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server as SRV


class TestWatchFilesSignature(unittest.TestCase):
    def test_discover_watch_srv_files_covers_root_and_modular_subdirs(self):
        with tempfile.TemporaryDirectory() as td:
            for rel in (
                "server.py",
                "providers.py",
                "operation_permissions.json",
                "relay/transport.py",
                "services/colab_status.py",
                "routes/admin_quota.py",
                "v2/engine/git_ops.py",
                "v2/ledger/handoff.py",
                "v2/app/ignored.py",
                "notes.txt",
            ):
                fp = os.path.join(td, rel)
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                with open(fp, "w", encoding="utf-8") as f:
                    f.write("# test\n")

            discovered = SRV._discover_watch_srv_files(td)
            self.assertIn("server.py", discovered)
            self.assertIn("providers.py", discovered)
            self.assertIn("operation_permissions.json", discovered)
            self.assertIn("relay/transport.py", discovered)
            self.assertIn("services/colab_status.py", discovered)
            self.assertIn("routes/admin_quota.py", discovered)
            self.assertIn("v2/engine/git_ops.py", discovered)
            self.assertIn("v2/ledger/handoff.py", discovered)
            self.assertNotIn("v2/app/ignored.py", discovered)
            self.assertNotIn("notes.txt", discovered)

    def test_signature_detects_same_second_edit_and_non_latest_deletion(self):
        with tempfile.TemporaryDirectory() as td:
            a = os.path.join(td, "a.py")
            b = os.path.join(td, "b.py")
            with open(a, "w", encoding="utf-8") as f:
                f.write("x = 1\n")
            with open(b, "w", encoding="utf-8") as f:
                f.write("y = 2\n")
            os.utime(a, ns=(1_700_000_000_100_000_000, 1_700_000_000_100_000_000))
            os.utime(b, ns=(1_700_000_005_000_000_000, 1_700_000_005_000_000_000))

            sig0 = SRV._files_signature(SRV._discover_watch_srv_files(td), td)

            # Same integer second modification on older file (sub-second mtime_ns + size change)
            with open(a, "w", encoding="utf-8") as f:
                f.write("x = 12345\n")
            os.utime(a, ns=(1_700_000_000_900_000_000, 1_700_000_000_900_000_000))
            sig1 = SRV._files_signature(SRV._discover_watch_srv_files(td), td)
            self.assertNotEqual(sig0, sig1)

            # Deleting older file must also change signature even though newer file b.py is unchanged
            os.unlink(a)
            sig2 = SRV._files_signature(SRV._discover_watch_srv_files(td), td)
            self.assertNotEqual(sig1, sig2)

            # Adding a new file under relay/ changes discovered set & signature
            os.makedirs(os.path.join(td, "relay"), exist_ok=True)
            with open(os.path.join(td, "relay", "wire.py"), "w", encoding="utf-8") as f:
                f.write("z = 3\n")
            sig3 = SRV._files_signature(SRV._discover_watch_srv_files(td), td)
            self.assertNotEqual(sig2, sig3)


if __name__ == "__main__":
    unittest.main()
