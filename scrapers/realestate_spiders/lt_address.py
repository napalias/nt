"""Lithuanian address helpers. The code lives in the backend (apps/geo/lt_address.py) so the
regeocode job can use it too; this module keeps the old import path working for the spiders
and the pipelines.
"""

import sys

try:
    from apps.geo import lt_address as _impl
except ImportError:  # the scrapers image has the backend mounted at /backend, not on the path
    sys.path.insert(0, "/backend")
    from apps.geo import lt_address as _impl

JUNK_WORDS = _impl.JUNK_WORDS
LOCATIVE_ENDINGS = _impl.LOCATIVE_ENDINGS
MIN_STEM = _impl.MIN_STEM
MUNICIPALITY_PATTERNS = _impl.MUNICIPALITY_PATTERNS
STREET_SUFFIXES = _impl.STREET_SUFFIXES
clean_address = _impl.clean_address
geocode_queries = _impl.geocode_queries
nominative_variants = _impl.nominative_variants
