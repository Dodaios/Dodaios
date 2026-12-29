"""What the Control key is after a restart: every start here is a fresh interpreter."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

_REPO = Path(__file__).resolve().parents[3]
OLD, NEW = "old-key-abcdefgh-00", "new-key-abcdefgh-01"

_KEYRING = '''
import json, os
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError, PasswordSetError
from dodaios.core import keychain_bundle

# On a Mac the app would go past this store to the keychain of whoever runs the test.
keychain_bundle._SECURITY_BIN = ""

class DiskKeyring(KeyringBackend):
    """An OS store that outlives the process and can refuse writes."""
    priority = 5
    path = os.environ["TEST_KEYRING_FILE"]
    def _all(self):
        return json.load(open(self.path, encoding="utf-8")) if os.path.exists(self.path) else {}
    def _save(self, data):
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    def get_password(self, service, name):
        return self._all().get(f"{service}|{name}")
    def set_password(self, service, name, value):
        if os.environ.get("TEST_KEYRING_READ_ONLY"):
            raise PasswordSetError("refused")
        self._save({**self._all(), f"{service}|{name}": value})
    def delete_password(self, service, name):
        data = self._all()
        if data.pop(f"{service}|{name}", None) is None:
            raise PasswordDeleteError("absent")
        self._save(data)
'''

_BLOCK_FILE_STORE = """
import os
_replace = os.replace
def replace(src, dst, **kw):
    if "credentials.json" in str(dst):
        raise PermissionError(13, "file in use")
    return _replace(src, dst, **kw)
os.replace = replace
"""
_REPLACE = f"""
from dodaios.core import control_key as k
k.ensure_control_key()
try:
    k.set_control_key('{NEW}')
except RuntimeError:
    print("reported")
else:
    print("replaced")
"""
_CHECK = f"""
from dodaios.core import control_key as k
k.ensure_control_key()
print(*[name for name, key in (("old", '{OLD}'), ("new", '{NEW}')) if k.verify_control_key(key)])
"""


@pytest.fixture
def start(tmp_path: Path) -> Callable[..., str]:
    """Run one app process on the same data folder, without an OS store by default."""
    (tmp_path / "disk_keyring.py").write_text(_KEYRING, encoding="utf-8")
    (tmp_path / "data").mkdir()

    def run(code: str, **extra: str) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JARVIS", "DODAIOS"))}
        env.update(
            HOME=str(tmp_path), JARVIS_CONFIG=str(tmp_path / "jarvis.toml"),
            JARVIS_DATA_DIR=str(tmp_path / "data"),
            PYTHONPATH=os.pathsep.join([str(_REPO), str(tmp_path)]),
            PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring",
            TEST_KEYRING_FILE=str(tmp_path / "keyring.json"),
        )
        done = subprocess.run(  # noqa: S603 - this test's own code
            [sys.executable, "-c", code], env=env | extra, cwd=_REPO, capture_output=True,
            encoding="utf-8", timeout=120, check=False, creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    return run


def test_a_key_set_in_the_app_outlives_the_operators_seed(start) -> None:
    seed = {"JARVIS_CONTROL_API_KEY": OLD}
    assert start(_CHECK, **seed) == "old"
    assert start(_REPLACE, **seed) == "replaced"
    assert start(_CHECK, **seed) == "new"


def test_only_the_replaced_seed_is_out_of_force(start) -> None:
    """A key the app only generated, or a new value, never locks the operator out."""
    base64, other = "q2Vb+7/Zt3k9Lw==AbCd", "another-key-abcdefgh"
    valid = "from dodaios.core.control_key import *; print(ensure_control_key() == '{}')".format
    assert start(_CHECK) == ""  # generates one
    assert start(valid(base64), JARVIS_CONTROL_API_KEY=base64) == "True"
    assert start(_REPLACE, JARVIS_CONTROL_API_KEY=base64) == "replaced"
    assert start(valid(base64), JARVIS_CONTROL_API_KEY=base64) == "False"
    assert start(valid(other), JARVIS_CONTROL_API_KEY=other) == "True"
    assert start(_REPLACE, JARVIS_CONTROL_API_KEY=other) == "replaced"
    for replaced in (base64, other):  # each of them, not the last one alone
        assert start(valid(replaced), JARVIS_CONTROL_API_KEY=replaced) == "False"


@pytest.mark.parametrize("os_store", [NEW, ""])
def test_an_entry_under_the_old_name_is_only_read_when_there_is_no_current_one(
    start, os_store: str
) -> None:
    """Left in the file from a time without an OS store, before the rename."""
    disk = {"PYTHON_KEYRING_BACKEND": "disk_keyring.DiskKeyring"}
    start(
        "from dodaios.core import config as c; slot = 'jarvis_control_api_key'\n"
        f"c._FileCredStore().set(c.LEGACY_KEYRING_SERVICES[0], slot, '{NEW}')\n"
        f"assert not '{os_store}' or c.set_secret(slot, '{os_store}')", **disk
    )
    expected = "new" if os_store else "old"  # the variable is before a value from the file
    assert start(_CHECK, **disk, JARVIS_CONTROL_API_KEY=OLD) == expected
    assert start(_CHECK, **disk) == "new"


@pytest.mark.parametrize(
    "key", ["~~.~~.~~.~~.", "____________", "~~jctl_change_me~~", "~~abc.~~.~~."]
)
def test_a_key_the_app_accepts_is_still_valid_after_a_restart(start, key: str) -> None:
    accepted = start(
        "from dodaios.core import control_key as k\n"
        f"try: print(k.set_control_key('{key}') == '{key}')\nexcept ValueError: print(False)"
    )
    valid = f"from dodaios.core import control_key as k; print(k.verify_control_key('{key}'))"
    assert accepted == start(valid) == str("abc" in key)


@pytest.mark.parametrize("broken", ["os-store", "file-store"])
def test_a_key_that_a_store_did_not_take_is_never_called_replaced(
    start, tmp_path: Path, broken: str
) -> None:
    disk = {"PYTHON_KEYRING_BACKEND": "disk_keyring.DiskKeyring"}
    if broken == "os-store":
        start(f"from dodaios.core import config as c; "
              f"assert c.set_secret('jarvis_control_api_key', '{OLD}')", **disk)
        # Nothing takes the new key but the file that is read last.
        outcome = start(_BLOCK_FILE_STORE + _REPLACE, **disk, TEST_KEYRING_READ_ONLY="1")
    else:
        start(f"from dodaios.core import config as c; "
              f"c._FileCredStore().set(c.KEYRING_SERVICE, 'jarvis_control_api_key', '{OLD}')")
        outcome = start(_BLOCK_FILE_STORE + _REPLACE, **disk)
    assert (outcome, start(_CHECK, **disk)) == ("reported", "old")


_SEEDED = f"""
import asyncio, os, subprocess, sys
from dodaios.core import control_key as k
k.ensure_control_key()
from dodaios.desktop_shell.relauncher import fresh_user_env
from dodaios.plugins.tool.run_shell import RunShellTool
name = ("$env:" if sys.platform == "win32" else "$") + "JARVIS_CONTROL_API_KEY"
shell = asyncio.run(RunShellTool().execute({{"command": "echo [" + name + "]"}}, None))
cli = "from dodaios.core import control_key as k; print(k.verify_control_key('{OLD}'))"
print(os.environ.get("JARVIS_CONTROL_API_KEY", "-"), shell.output["stdout"].strip(),
      k.verify_control_key('{OLD}'),
      subprocess.run([sys.executable, "-c", cli], capture_output=True, text=True).stdout.strip(),
      fresh_user_env().get("JARVIS_CONTROL_API_KEY") == '{OLD}')
"""


def test_the_seed_leaves_the_environment_and_still_reaches_the_cli_and_a_restart(start) -> None:
    """No child inherits it; this account's CLI and the app's own next start still have it."""
    assert start(_SEEDED, JARVIS_CONTROL_API_KEY=OLD) == "- [] True True True"


_SECOND_APP = f"""
import subprocess, sys
from dodaios.core import control_key as k
k.ensure_control_key()
def run(call):
    code = "from dodaios.core import control_key as k; print(k." + call + ")"
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout
print(run("ensure_control_key()").strip() == run("get_control_key()").strip() == '{OLD}')
"""


def test_a_second_app_on_the_folder_leaves_the_seed_to_the_first(start) -> None:
    assert start(_SECOND_APP, JARVIS_CONTROL_API_KEY=OLD) == "True"


_OVERLAP = f"""
import subprocess, sys
from dodaios.core import control_key as k
code = "print(1, flush=True); input()"
earlier = subprocess.Popen([sys.executable, "-c", code], stdin=-1, stdout=-1, text=True)
earlier.stdout.readline()
k._write_file_key('{OLD}' + chr(10) + str(earlier.pid), k._seed_file())
k.ensure_control_key()
print(k.verify_control_key('{OLD}'), end=" ")
earlier.communicate("")
print(k.verify_control_key('{OLD}'), k._seed_file().exists(), bool(k.get_control_key()))
"""


def test_a_removed_seed_ends_with_the_server_that_still_shuts_down(start) -> None:
    assert start(_OVERLAP) == "True False False True"


def test_a_start_with_another_seed_or_none_drops_the_earlier_one(start) -> None:
    assert start(_CHECK, JARVIS_CONTROL_API_KEY=OLD) == "old"
    assert start(_CHECK, JARVIS_CONTROL_API_KEY=NEW) == "new"
    assert start(_CHECK) == ""
