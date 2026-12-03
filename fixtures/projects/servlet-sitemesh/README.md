# servlet-sitemesh — a web.xml filter from a javax-era library that has a Jakarta build

Plain servlet webapp on Java 8, packaging `war` (`com.example:gallery`), no Spring. `WEB-INF/web.xml` registers the
SiteMesh 2 filter `com.opensymphony.module.sitemesh.filter.PageFilter` on `/*` and two servlets (`HelloServlet` on
`/hello` writes its page; `ListingServlet` on `/listing` forwards to `WEB-INF/jsp/listing.jsp`); `opensymphony:sitemesh` **2.4.2** (built on `javax.servlet`) is declared in the pom. SiteMesh reads
`WEB-INF/decorators.xml` (`defaultdir="/WEB-INF/decorators"`, the common SiteMesh layout), which sends every page
through the decorator `WEB-INF/decorators/main.jsp`; `WEB-INF/jsp/decorators/main.jsp` is an old decorator nobody
names.

As-is build (SiteMesh 2.4.2 comes from Maven Central), on JDK 8:

```bash
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home \
  mvn -q -DskipTests package
```

What it proves:

* After the recipes the generated `WebXmlRegistrations` holds
  `new FilterRegistrationBean<>(new com.opensymphony.module.sitemesh.filter.PageFilter())`, and the build fails with
  `cannot access javax.servlet.Filter`: javac names no library. sbmig reads the class on the failing line, finds it in
  the jar of the declared `opensymphony:sitemesh:2.4.2` (journal `library_mapped`, `how: declared dependency jar`),
  looks its Jakarta build up (`library_lookup`: 2.6.0) and the zero-LLM pre-try `sbmig-jakarta` swaps 2.4.2 for 2.6.0
  (`jakarta_try`) before any fix call. The only LLM call is the structure review.
* `WEB-INF/decorators.xml` is no Spring bean file: besides the boot module's `asis-webinf/` copy it stays at its web
  path in the front jar (`META-INF/resources/WEB-INF/decorators.xml`), where SiteMesh reads it. Because it names a
  path under `WEB-INF`, no JSP under `WEB-INF` moves: the decorator keeps its web path
  (`META-INF/resources/WEB-INF/decorators/main.jsp`); the JSPs already under `WEB-INF/jsp/` stay there.
* The generated `KeepResponseOpenAfterForward` (a `TomcatContextCustomizer` bean under `@ConditionalOnClass(name =
  …)`) keeps the embedded Tomcat from finishing the response after a forward: Tomcat 11 would otherwise send
  `/listing` as an empty page, because SiteMesh writes the decorated page after the forward returned. The WAR's
  `META-INF/context.xml` (`gallery-boot/src/main/webapp/`) does the same on an external Tomcat 11. One hand-over line
  says both.
* The hand-over names the registration whose library version the run changed (`opensymphony:sitemesh:2.4.2` →
  `2.6.0`) and asks the owners to check its configuration and pages; the generated registration is still live, so
  no `webxml-registration-disabled`.

Checked by hand once (not by `scripts/e2e.py`): the result's `gallery-boot/target/gallery.war`, started with
`java -jar`, answers `GET /hello` with the page wrapped in the decorator (`GALLERY-DECORATOR-BANNER`, title
`Gallery | Hello page`), and `GET /listing` (a forward to a JSP) decorated the same way.
