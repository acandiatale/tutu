# Working notes, long form

These files are the long form of `CLAUDE.md`: the notes on each increment (what the user decided, the rules that are
easy to break, measured facts and lessons) moved out of `CLAUDE.md` so that the file read on every request stays
short. `CLAUDE.md` keeps the constraints, the invariants, the flow, the rules for every task and an index by area
whose lines start with the bold title of an entry here; each entry is a `###` heading followed by the note as it
was written. Unlike the other documents under `docs/`, which state only what the code does now, these files are
working notes and therefore carry dates and increment tags (`v2.1z-…`). A new note goes into the file of its area,
and `CLAUDE.md` gets one index line for it. Each file stays under 50,000 bytes (`tests/docs/test_claude_notes.py`);
split a file that grows past that.

| file | content |
|---|---|
| `working-rules.md` | reading order and document rules, working mode, tests, disk walls, Korean comments, review lessons |
| `status-and-follow-ups.md` | the status of 2026-10-27 and the known follow-ups the user decides |
| `deploy.md` | image, Kubernetes manifests, Job dispatch, Main and Worker, image pulls |
| `web-ui.md` | run flows on the page, upload names, LangGraph engine and web UI, admin page, safe sweep, company SSO sign-on |
| `reports.md` | Korean guide, code-change view, the `build=` token, report and download names |
| `build-and-llm.md` | Maven settings and the HTTP blocker, the LLM client, recipe ladder, as-is JDK, pomless jars |
| `intake-checks.md` | Struts 1 refusal, bundled jars found by name |
| `libraries-and-versions.md` | version tidy, end-of-life libraries, JSTL, Boot target and Cloud train, library sentences |
| `restructure.md` | file accounting, packaging check, webResources, normalisation, web.xml libraries, WEB-INF JSPs, pom-only top poms |
| `framework-projects.md` | framework detection, reduced scope, the done label, the version floor |
| `fw-upgrade.md` | the framework upgraded in place, generated root pom, Tomcat safeguards, transactions |
| `fw-convert.md` | conversion into a generated Spring Boot project, carry, LLM port, forced conversion |
| `bean-java.md` | XML bean definitions rewritten as Java configuration by the LLM: gate, pins, record corrections |
| `remediation.md` | the remediation flow, IVAS, in-house artifacts, the Korean remediation report |
| `remediation-fix-and-versions.md` | remediation JDK, versions without a hint, the remediation fix loop and its rules |
