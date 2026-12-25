"""Compute hourly carbon and water signals of data centers from a list of sites."""

from dcprofiler.pipeline import SIGNAL_COLUMNS, Sources, compute, hours, site_signals
from dcprofiler.sites import Site, read_sites

__all__ = ["SIGNAL_COLUMNS", "Site", "Sources", "compute", "hours", "read_sites", "site_signals"]
__version__ = "0.1.0"
