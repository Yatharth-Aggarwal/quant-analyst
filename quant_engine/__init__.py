"""Proprietary quant engine.

Pure, deterministic functions over pandas objects. This package must never import
database, HTTP or API code so that the API, scheduled jobs, backtests and ML pipelines
all share exactly the same calculations (doc §12).
"""
