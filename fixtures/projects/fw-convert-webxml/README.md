# fw-convert-webxml — the conversion way with a `web.xml` that declares things

A copy of `fw-convert-basic` (same framework project, same conversion, same expected generated project) whose
`WebContent/WEB-INF/web.xml` declares what a classic web application declares there. The generated Spring Boot
project has no `web.xml` and none of its declarations is carried, registered or generated: the run only tells
them (docs/INTERFACES.md "v2.1z-dm"). The two classes of the project that the file names are ordinary own
classes: the carry of own code brings them into the boot module, moved to the `jakarta.servlet` names by the
recipes and registered nowhere (docs/INTERFACES.md "v2.1z-do").

What the `web.xml` declares (made-up names under `com.example`):

* filter `encodingFilter`: a library class (`org.springframework.web.filter.CharacterEncodingFilter`) on `/*`, with
  an init-param;
* filter `loginCheckFilter`: the project's own `com.example.shop.web.LoginCheckFilter` (source in
  `src/main/java/com/example/shop/web/`) on `/SH1/*` and `/api/*`, init-param `apiKey` whose VALUE is the marker
  `FIXTURE-INIT-VALUE-5d0e`;
* listener `org.springframework.web.context.ContextLoaderListener` (the one class, beside `DispatcherServlet`, that
  gets the note that Spring Boot starts its own);
* servlet `excelDownload`: the project's own `com.example.shop.web.ExcelDownloadServlet` on `/download/excel`;
* session timeout 30 minutes, error page 404 (`/WEB-INF/jsp/common/notFound.jsp`);
* context-params `contextConfigLocation` and `shop.partnerToken`, the second one's VALUE the marker
  `FIXTURE-CONTEXT-VALUE-91c2`.

The as-is tree does not build here, as `fw-convert-basic`'s does not (the stand-in framework has no activity classes;
the conversion never builds the as-is tree). The command a framework owner would use:

```bash
fixtures/libs/install.sh            # once: example-fw-core into the local repository
JAVA_HOME=<a JDK 8 home> mvn -q -DskipTests package
```

## Expected sbmig outcome (asserted by `scripts/e2e.py`, see `expected.json` → `expect`)

Everything `fw-convert-basic` expects (success, exit 0, one replayed LLM call, the WAR with the generated classes),
plus: flag `webxml-not-carried` (not an attention code: `attn=` is unchanged), journal `convert_web_xml` with one file
and 8 rows (filter 2, servlet 1, listener 1, error-page 1, session-timeout 1, context-param 2),
the hand-over line `framework conversion: the generated project has no web.xml; …`, no `web.xml` in the result;
`LoginCheckFilter` and `ExcelDownloadServlet` in `shopApp-boot/src/main/java/com/example/shop/web/` and in the WAR's
classes, on `jakarta.servlet` (flags `own-code-carried` / `own-code-left`, journal `convert_carry` with 2 classes).
The two markers appear in no file the run writes (checked by reading the run folder after the run;
`scripts/e2e.py` checks files of the project only).

Run alone:

```bash
python scripts/e2e.py --only fw-convert-webxml --out out/e2e
```
