# fw-convert-port — the classes left for using the framework are rewritten by the LLM (`convert.port`)

A small framework project handled the conversion way (`framework.mode: convert`): one service XML with a router, one
SQL file, an H2 datasource bean, and own classes of which some use the framework core stand-in
(`com.example.fw:example-fw-core:1.0.0`, `FwStrings` / `FwResult`). Intake converts it into `deskApp` (package
`com.example.desk.deskApp`, modules `deskApp-boot` / `-domain` / `-service` / `-store`) and carries what is not
entangled with the framework (docs/FW-CONVERT.md 3.8). After the run's last passing build the port step asks the
replayed LLM to rewrite each class left as `uses-framework`, recomputes the carry and puts back what became carriable
(docs/FW-CONVERT.md 3.9, docs/INTERFACES.md "v2.1z-dp"). `fw-convert-beans` is the same conversion without this step.
Made-up names only.

## The nine shapes (`src/main/java/com/example/desk/`)

The step asks five of the six candidates in name order (none refers to another; the sixth is row 9): MaskingService, AuditBridge,
InvoiceNumberer, StatusReporter, LoginCheckHook. `try` = the journal's `convert_port_try` rows (`n`, `status` = what the step did
with the answer: `taken`, `refused`, or the answer's own `blocked`; `why` = the check that refused it), measured on real Maven.

| # | class | as-is | replay entry and what happened | ends as |
|---|---|---|---|---|
| 1 | `service/MaskingService` | uses `FwStrings`; bean `maskingService` with `formatter` = `ref greetingFormatter` and `keep` | `llm-002`: the class plus ONE helper `service/TextMask`, two assumption lines, both setters kept; try 1 `taken` | `ported` + helper, bean back |
| 2 | `support/StatusReporter` | uses `FwResult`; bean `statusReporter` with one `constructor-arg` | `llm-003` still imports `FwResult`: try 1 `refused` / why `still-uses-framework`; `llm-004` (same `match`, served second) uses `Optional`, constructor kept: try 2 `taken` | `ported`, bean back |
| 3 | `support/InvoiceNumberer` | uses `FwStrings`; bean `invoiceNumberer` with `counter` = `ref counterStore` | `llm-005` calls `String.padStart(8, '0')`, which does not exist: try 1 `taken`, then build `port1` fails with one error, `InvoiceNumberer.java:[18,56] cannot find symbol`, blamed on this class; `llm-006`, asked with the compiler error, uses `String.format`: try 2 `taken`, build `port2` passes | `ported`, bean back |
| 4 | `support/AuditBridge` | uses `FwResult` (the framework wrote its result to a transaction log) | `llm-007`: `<blocked>` with a one-line reason; try 1 `blocked` / why `blocked`; not asked again | left `blocked`, bean `auditBridge` out |
| 5 | `web/LoginCheckHook` | uses `FwResult`, `FwStrings`; called by the framework itself; bean `loginCheckHook` with `headerName` | `llm-008`: a Spring MVC `HandlerInterceptor` with a `<registration>` line; try 1 `taken` | `ported` (not registered), bean back |
| 6 | `web/MaskedUserResolver` | no framework use; refers to MaskingService (`refers-to-left`); imports `javax.servlet.http.HttpServletRequest` | none: no LLM call | `renamed` (javax to jakarta), bean `maskedUserResolver` back |
| 7 | `support/AuditReport` | no framework use; refers to the blocked AuditBridge | none: no LLM call, not a candidate | stays `refers-to-left`, bean `auditReport` out |
| 8 | `support/GreetingFormatter`, `support/CounterStore` | plain classes | none | carried by the conversion (beans `greetingFormatter`, `counterStore`) |
| 9 | `support/FileDropClient` | uses `FwStrings`; its source holds a made-up `ftp` address on `files.example.invalid` with a user name and a password before the host | none: the prompt mask would change the source, so the class is never sent (no try row, no LLM call) | left `not-asked-masked`; the made-up password is in no file of the run folder |

`src/main/resources/applicationContext.xml` holds a bean of every state: carried by the conversion
(`greetingFormatter`, `counterStore`), put back by the port step (`maskingService`, `statusReporter`,
`invoiceNumberer`, `loginCheckHook`, `maskedUserResolver`), still left (`auditBridge`, `auditReport`), and the
datasource the conversion moves to `application.yml`. `jdbc.properties` has an empty password (nothing to mask).

## Building the as-is project

The as-is tree does not build here (the stand-in framework has no activity classes), as for `fw-convert-basic`; the
conversion never builds the as-is tree. The command a framework owner would use:

```bash
fixtures/libs/install.sh            # once: example-fw-core into the local repository
JAVA_HOME=<a JDK 8 home> mvn -q -DskipTests package
```

## Expected sbmig outcome (asserted by `scripts/e2e.py`, see `expected.json` → `expect`; measured on real Maven)

`SBMIG-RESULT … exit=0 build=ok unresolved=0 blocked=0 … llm=8 attn=tests-not-compiled review=ok`; flags
`framework-converted`, `own-code-carried`, `own-code-left`, `own-code-ported`. The conversion carries 2 classes and 1
bean file with 2 beans (`convert_carry`: 6 `class:uses-framework`, 2 `class:refers-to-left`, 7 `bean:class-left`,
left 18). The port step: 8 LLM calls in the run (the structure review, then 7 port asks), the tries in the order of
the table, builds `port1` (fails, 1 error) and `port2` (passes), `convert_port` status `applied` with counts
candidates 6, asked 5, ported 4, unlocked 1, left 2, builds 2, llm_calls 7, beans 5, context_files 1, helpers 1,
renamed 1, adapted 0; one commit `port: classes rewritten from the framework` (the four classes, `TextMask`,
`MaskedUserResolver`, `applicationContext.xml`); the hand-over line `framework conversion: 4 class(es) that used the
framework were rewritten by the LLM and 1 more were brought into deskApp-boot; …`; `convert/carry.json` gains the key
`port` (its `ported` rows carry `source`, the class's file in the upload); the report groups FileDropClient under
`not-asked-masked`; no `convert/port` or `convert/asis` folder stays in the run folder. The built `deskApp.war` starts
and creates the five restored beans (checked by hand with the bean factory's DEBUG log); `GET /api/desk/find` answers
500 because the embedded H2 database holds no `TB_TICKET` table, with the port step on and off.
