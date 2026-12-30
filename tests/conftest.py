import shutil
import tempfile
from pathlib import Path

import pytest

REPO_RECORDS = Path(__file__).resolve().parents[1] / ".harvest_tools"


def _records():
    return {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in REPO_RECORDS.glob("*")} if REPO_RECORDS.is_dir() else {}


@pytest.fixture(autouse=True)
def _state_dir(tmp_path, monkeypatch):
    """Every test keeps the last-run records in its own temp folder (never the repo or the real home); a test that
    writes into the records of the repository fails, whatever way it found. The temporary folder is its own too: the tools
    keep copies of inputs there, and two test runs at the same time must not delete each other's."""
    d = tmp_path / "state"
    monkeypatch.setenv("HARVEST_TOOLS_STATE_DIR", str(d))
    temp = tempfile.mkdtemp(prefix="t")                  # (a short path: long ones are broken over two lines in the output)
    monkeypatch.setenv("TMPDIR", temp)
    monkeypatch.setattr(tempfile, "tempdir", temp)
    monkeypatch.setattr("preprocess_classified._NOTED", set(), raising=False)
    import preprocess_classified as pc
    real = pc._write_json

    def guarded(path, obj):
        assert Path(path).resolve().parent != REPO_RECORDS, f"a test tried to write the real record {path}"
        return real(path, obj)
    monkeypatch.setattr(pc, "_write_json", guarded)
    yield d
    shutil.rmtree(temp, ignore_errors=True)


@pytest.fixture(autouse=True, scope="session")
def _repo_records_untouched():
    """Also for tests that start a tool as a program of its own. A tool that is really used at the same time in this
    folder would show up here too: run the tests when it is not."""
    before = _records()
    yield
    assert _records() == before, f"a test changed {REPO_RECORDS}"
