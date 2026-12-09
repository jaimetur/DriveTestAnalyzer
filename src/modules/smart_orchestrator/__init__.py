"""Smart Orchestrator connector: the read-only access of the tool to the SQL Server database of Smart Orchestrator.

It is a piece of its own, not a module with a page: ``settings`` keeps the connection profiles of each workspace (Workspace Config,
admins and super-admins) and ``connector`` opens read-only connections and diagnoses them step by step. The features
that read Smart Orchestrator (the enrichment of the CDRs first) use it through these two modules.
"""
