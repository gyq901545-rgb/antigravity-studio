"""Backend service modules for Antigravity Web (Phase 3a).

All modules under ``services/`` follow three strict invariants:
1. Zero import-time side effects (no threads, subprocesses, directory writes, or DB opens on import).
2. Single canonical ownership of state per domain.
3. Strictly unidirectional dependencies (never ``import server``).
"""
