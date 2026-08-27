"""Vercel web integration contract checks."""

from web_contract.compatibility import CompatibilityIssue, compare_openapi
from web_contract.environment import BrowserEnvironment, validate_browser_environment

__all__ = [
    "BrowserEnvironment",
    "CompatibilityIssue",
    "compare_openapi",
    "validate_browser_environment",
]
