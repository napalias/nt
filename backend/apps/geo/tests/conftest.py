from unittest.mock import patch

import pytest

from apps.geo import geocoder


@pytest.fixture(autouse=True)
def _quiet_geocoder():
    """No breaker left open by another test, no real pause between the two tries."""
    geocoder.reset_breaker()
    with patch.object(geocoder, "_sleep"):
        yield
    geocoder.reset_breaker()
