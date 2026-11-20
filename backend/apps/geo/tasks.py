from celery import shared_task


@shared_task
def regeocode_listings(limit: int | None = None) -> dict[str, int]:
    """Daily: geocode again listings stuck on a city-centre point. Scheduled via celery-beat."""
    from apps.geo.management.commands.regeocode_listings import regeocode

    return regeocode(limit)
