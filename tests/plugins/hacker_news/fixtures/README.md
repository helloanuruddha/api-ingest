`recorded.json` holds responses recorded from the public Hacker News API on 2026-12-18: the head of
`topstories`, those items, user `pg`, and that user's latest submissions. Long `kids` lists were
removed and comment text was shortened. Tests replay them with `respx`, so the suite never calls the
network.
