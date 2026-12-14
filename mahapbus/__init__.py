"""MahaBus - polite scraper for bus routes touching Maharashtra.

Two route families are collected:

* ``govt``    - official state/municipal bus undertakings (MSRTC, BEST, PMPML,
                TMT, NMMT, Kadamba/KTCL, ...).
* ``private`` - private operators that publish their schedule.

Every record carries a deterministic ``uid`` derived from semantic identity
(operator + route ref + endpoints), so the same physical route discovered twice
- in the same run, in a later run, or by a different source - collapses to one
record.
"""

__version__ = "0.1.0"
SCHEMA_VERSION = 1
