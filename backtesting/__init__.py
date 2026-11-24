"""Quant strategy research framework (Phase 4).

Pure, deterministic code over pandas objects, like quant_engine: no DB and no HTTP.
  strategies/  versioned strategy specs + signal construction
  portfolio/   position sizing, caps, Indian transaction-cost model
  engine/      daily execution simulator
  metrics/     performance and risk statistics
  research/    factor IC, quintiles, attribution, walk-forward validation
"""
