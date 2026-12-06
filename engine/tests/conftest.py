import os
import sys
import tempfile
import warnings
from copy import deepcopy

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("GRIDFOLD_DATA", tempfile.mkdtemp(prefix="gf-test-"))
warnings.filterwarnings("ignore")

from gridfold_engine import core as E  # noqa: E402


def pytest_addoption(parser):
    parser.addoption("--nz", default=os.environ.get("GRIDFOLD_NZ_DIR"),
                     help="Folder with the cleaned NZ Electricity Authority RAW files (slow golden test).")


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: long-running test (NZ golden cases)")


@pytest.fixture
def practice():
    s = deepcopy(E.DEFAULT_SPEC)
    s["source"] = {"kind": "stock", "key": "practice"}
    return s


def inline_run(name, *args):
    """Stand-in for the process pool: run a worker function in this process."""
    from gridfold_engine import worker
    r = worker.call(name, *args)
    if "error" in r:
        raise E.StudyError(r["error"])
    return r["ok"]


@pytest.fixture
def run():
    return inline_run
