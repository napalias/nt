"""GET /api/system/disk: free space of the disk the backend writes to, and the warning flag."""

from collections import namedtuple
from unittest import mock

from django.test import Client

GB = 1024**3
Usage = namedtuple("Usage", "total used free")


def _get(free_gb: float, total_gb: float = 47.0) -> dict:
    usage = Usage(int(total_gb * GB), int((total_gb - free_gb) * GB), int(free_gb * GB))
    with mock.patch("apps.listings.system_api.shutil.disk_usage", return_value=usage) as reading:
        response = Client().get("/api/system/disk")
    assert response.status_code == 200
    assert reading.call_count == 1
    return response.json()


def test_plenty_of_space_is_no_warning(settings) -> None:
    settings.DISK_WARN_FREE_GB = 5
    body = _get(free_gb=12.34, total_gb=46.9)
    assert body == {"free_gb": 12.3, "total_gb": 46.9, "threshold_gb": 5, "warning": False}


def test_below_threshold_is_a_warning(settings) -> None:
    settings.DISK_WARN_FREE_GB = 5
    body = _get(free_gb=3.2)
    assert body["warning"] is True
    assert body["free_gb"] == 3.2
    assert body["threshold_gb"] == 5


def test_exactly_at_threshold_is_not_a_warning(settings) -> None:
    settings.DISK_WARN_FREE_GB = 5
    assert _get(free_gb=5.0)["warning"] is False


def test_threshold_comes_from_the_setting(settings) -> None:
    settings.DISK_WARN_FREE_GB = 20
    body = _get(free_gb=12)
    assert body["threshold_gb"] == 20
    assert body["warning"] is True


def test_warning_uses_the_unrounded_figure(settings) -> None:
    # 4.96 GB shows as "5.0" but is below a 5 GB threshold.
    settings.DISK_WARN_FREE_GB = 5
    body = _get(free_gb=4.96)
    assert body["free_gb"] == 5.0
    assert body["warning"] is True


def test_default_threshold_is_five(settings) -> None:
    assert settings.DISK_WARN_FREE_GB == 5


def test_unreadable_disk_is_a_503_not_a_crash() -> None:
    with mock.patch("apps.listings.system_api.shutil.disk_usage", side_effect=OSError("boom")):
        response = Client().get("/api/system/disk")
    assert response.status_code == 503


def test_the_endpoint_only_reads() -> None:
    assert Client().post("/api/system/disk").status_code == 405
