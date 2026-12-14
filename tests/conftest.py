"""Shared test configuration.

Rate limiting (R-1) is disabled for the whole suite unless a test module
opts in: the existing suites share a single opaque client key, so shared
buckets would otherwise accumulate between tests and turn unrelated requests
into 429s. Individual tests (tests/test_ratelimit.py) re-enable the limiter
on the mutable settings object.
"""

import os

# Must run before dpe.config builds its settings singleton (conftest is
# imported by pytest before any test module). The canonical nested env name
# for the `rate_limit` section is DPE_RATE_LIMIT__ENABLED ("__" is the
# nesting delimiter; the field's own underscore stays).
os.environ.setdefault("DPE_RATE_LIMIT__ENABLED", "false")
