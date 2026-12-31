"""
Tests for finding nvm's node on PATH: core.node_env follows nvm's alias files
(``default → lts/iron → 20.19.0``) to an installed version's bin dir, and
closes each file it reads.

HOME points at a throwaway directory, so the developer's own ~/.nvm is never
read.

Run from the repo root with:

    python -m unittest tests.test_node_env
"""

from __future__ import annotations

import os
import tempfile
import unittest
import warnings
from core import node_env
from unittest import mock


class TestNvmBinDirs(unittest.TestCase):
    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        env = mock.patch.dict(os.environ, {"HOME": self.home, "USERPROFILE": self.home})
        env.start()
        self.addCleanup(env.stop)

    def _alias(self, name: str, value: str) -> None:
        path = os.path.join(self.home, ".nvm", "alias", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(value + "\n")

    def _install(self, version: str) -> str:
        bin_dir = os.path.join(self.home, ".nvm", "versions", "node", version, "bin")
        os.makedirs(bin_dir)
        return bin_dir

    def test_follows_the_default_alias_to_an_installed_version(self) -> None:
        bin_dir = self._install("v20.19.0")
        self._alias("default", "lts/iron")
        self._alias("lts/iron", "20.19.0")
        # normpath: on Windows, expanduser("~/.nvm") keeps the "/" after the home directory.
        self.assertEqual([os.path.normpath(d) for d in node_env._nvm_bin_dirs()], [bin_dir])

    def test_closes_the_alias_files_it_reads(self) -> None:
        self._install("v20.19.0")
        self._alias("default", "lts/iron")
        self._alias("lts/iron", "20.19.0")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            node_env._nvm_bin_dirs()
        self.assertEqual([str(w.message) for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_without_nvm_adds_nothing(self) -> None:
        self.assertEqual(node_env._nvm_bin_dirs(), [])


if __name__ == "__main__":
    unittest.main()
