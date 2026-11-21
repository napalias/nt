"""System health for the /scans page. Read-only: nothing here writes, prunes or deletes."""

from __future__ import annotations

import shutil

from django.conf import settings
from ninja import Router, Schema
from ninja.errors import HttpError

router = Router(tags=["system"])

# The container's own root filesystem. It sits on the same Docker disk as the Postgres volume
# (the disk that filled up once and made Postgres refuse writes), whereas `/app` is a bind mount
# of the Mac's folder and would report the Mac's disk instead.
DISK_PATH = "/"

_GB = 1024**3


class DiskOut(Schema):
    free_gb: float  # gigabytes (1024^3), one decimal
    total_gb: float
    threshold_gb: float  # settings.DISK_WARN_FREE_GB
    warning: bool  # free space is below the threshold


@router.get("/disk", response=DiskOut)
def disk(request) -> DiskOut:
    """Free and total space of the disk the backend container writes to."""
    try:
        usage = shutil.disk_usage(DISK_PATH)
    except OSError as exc:
        raise HttpError(503, f"Nepavyko nuskaityti disko: {exc}") from exc
    threshold = float(settings.DISK_WARN_FREE_GB)
    return DiskOut(
        free_gb=round(usage.free / _GB, 1),
        total_gb=round(usage.total / _GB, 1),
        threshold_gb=threshold,
        # Compared unrounded: 4.96 GB shows as "5.0" and is still below a 5 GB threshold.
        warning=usage.free / _GB < threshold,
    )
