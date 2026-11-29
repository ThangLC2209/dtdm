"""Kiểm thử script tạo dữ liệu mẫu (scripts/seed_demo.py) chạy hết kịch bản qua các trang web."""
import importlib.util
import os

import pytest

from app import create_app
from app import workflow as wf

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "seed_demo.py")
_spec = importlib.util.spec_from_file_location("seed_demo", _PATH)
seed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed)


@pytest.mark.parametrize("storage", ["json", "sql"])
def test_seed_demo_creates_documents_in_every_status(storage, tmp_path, monkeypatch):
    # main() đọc cấu hình từ biến môi trường như khi người dùng chạy script
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    if storage == "sql":
        monkeypatch.setenv("LOCAL_SQL_URL", f"sqlite:///{tmp_path / 'seed.db'}")
    else:
        monkeypatch.delenv("LOCAL_SQL_URL", raising=False)

    seed.main()

    docs = create_app({"BACKEND": "local", "AUTH_MODE": "demo"}).extensions["svc"].repo.list_documents()
    assert len(docs) == 6
    assert {d["status"] for d in docs} == {wf.APPROVED, wf.PENDING_L1, wf.PENDING_L2, wf.REJECTED}
