"""Quét mã độc: quyết định từ index tag, đọc tag ở Azure Blob và chặn xem/tải ở các route."""
import pytest

from app import scan
from app.backends.azure import AzureBlobStorage
from app.config import validate_config


@pytest.mark.parametrize("tags, expected", [
    ({"Malware Scanning scan result": "No threats found"}, scan.CLEAN),
    ({"malware scanning scan result": " no threats found "}, scan.CLEAN),   # không phân biệt hoa thường
    ({"Malware Scanning scan result": "Malicious"}, scan.BLOCKED),
    ({"Malware Scanning scan result": "Not scanned"}, scan.UNVERIFIED),
    ({"Malware Scanning scan result": "Error"}, scan.UNVERIFIED),
    ({"Malware Scanning scan result": "giá trị lạ"}, scan.UNVERIFIED),
    ({}, scan.PENDING),                                                      # chưa quét xong
    (None, scan.PENDING),
    ({"loai": "hoa-don"}, scan.PENDING),                                     # tag khác không đánh lừa được
])
def test_verdict_only_allows_no_threats_found(tags, expected):
    assert scan.verdict(tags) == expected


class FakeBlob:
    def __init__(self, tags=None, error=None):
        self.tags, self.error = tags, error

    def get_blob_tags(self):
        if self.error:
            raise self.error
        return self.tags


class FakeContainer:
    def __init__(self, blob):
        self.blob, self.asked = blob, []

    def get_blob_client(self, name):
        self.asked.append(name)
        return self.blob


def azure_storage(blob, malware_scan):
    storage = object.__new__(AzureBlobStorage)   # bỏ qua kết nối Azure thật
    storage._malware_scan, storage._container = malware_scan, FakeContainer(blob)
    return storage


def test_azure_storage_reads_tags_only_when_scanning_is_on():
    off = azure_storage(FakeBlob(error=RuntimeError("không được gọi")), malware_scan=False)
    assert off.scan_status("a.pdf") == scan.CLEAN and off._container.asked == []
    on = azure_storage(FakeBlob({"Malware Scanning scan result": "Malicious"}), malware_scan=True)
    assert on.scan_status("documents/x/a.pdf") == scan.BLOCKED
    assert on._container.asked == ["documents/x/a.pdf"]
    with pytest.raises(RuntimeError):            # lỗi được ném lên để route chặn theo nguyên tắc từ chối
        azure_storage(FakeBlob(error=RuntimeError("403")), malware_scan=True).scan_status("a.pdf")


def test_malware_scan_requires_the_azure_backend():
    with pytest.raises(RuntimeError, match="MALWARE_SCAN"):
        validate_config({"BACKEND": "local", "MALWARE_SCAN": True})
    validate_config({"BACKEND": "local", "MALWARE_SCAN": False})
