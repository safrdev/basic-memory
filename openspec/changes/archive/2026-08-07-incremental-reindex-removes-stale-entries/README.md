# incremental-reindex-removes-stale-entries

Customization 4 of the BM fork: a bug fix. bm reindex (incremental, no --full) must remove entities, observations, relations, and search-index rows for files deleted from disk. Reproduce-first: the coordinator pipeline appears designed to do this, so root-cause where it actually breaks before fixing.
