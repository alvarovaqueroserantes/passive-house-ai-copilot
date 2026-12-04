"""PHPP Multi-Agent Optimization Platform.

A self-contained platform that ingests the Passive House Planning Package
(PHPP v10.6) workbook, compiles its formula dependency graph, classifies cells
into a three-tier taxonomy, and drives a physics-backed optimization loop
against BodyE (BODYE) certification limits.

Architecture (per docs/):
  Phase 1  ingestion + dependency graph compilation   -> graph_engine.py
  Phase 2  schema generation + agent instantiation    -> schema_gen.py, agents.py
  Phase 3  web integration + runtime orchestration    -> orchestrator.py, api.py
  Phase 4  autonomous calculation + optimization loop -> physics.py, optimizer.py
"""

__version__ = "0.1.0"
