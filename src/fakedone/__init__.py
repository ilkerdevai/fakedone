"""Audit what your coding agent claimed against what it actually ran."""

from .audit import Finding, Report, Verdict, audit_paths, audit_session

__version__ = "0.1.0"
__all__ = ["Finding", "Report", "Verdict", "__version__", "audit_paths", "audit_session"]
