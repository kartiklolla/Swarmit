import importlib.util
from pathlib import Path

CHECK = Path(__file__).resolve().parents[3] / "data" / "check.py"


def test_dataset_passes_every_check():
    spec = importlib.util.spec_from_file_location("data_check", CHECK)
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    failed = [(name, detail) for name, passed, detail in check.checks(*check.load()) if not passed]
    assert not failed, failed
