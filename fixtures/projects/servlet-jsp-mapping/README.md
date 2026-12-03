# servlet-jsp-mapping — the project's own servlet is mapped to `*.jsp`

Plain servlet webapp on Java 8, packaging `war` (`com.example:jspsite`), no Spring. `WEB-INF/web.xml` (4.0) holds ONE
servlet, `PreviewServlet`, mapped to `*.jsp`, and the welcome file `index.html`. For `/<dir>/<name>.jsp` the servlet
reads `getServletContext().getResourceAsStream("/WEB-INF/pages" + getServletPath())` and writes its text after the
marker `JSPSITE-PREVIEW` (a static preview: the page is never compiled); a missing file is its own 404. The pages
come from `VIEWS/` through `<webResources>` with `<targetPath>WEB-INF/pages</targetPath>`. `index.html` links
`home.jsp` and `order/list.jsp`.

As-is build, on JDK 8:

```bash
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home \
  mvn -q -DskipTests package
```

What it proves:

* Spring Boot's embedded Tomcat registers its own JSP servlet for `*.jsp` and does not let the application replace
  it, so the generated registration alone is ignored: with the code before, `java -jar` answered 404 for
  `/home.jsp`. The result now holds the generated `JspServletMappingForProject` (a `TomcatContextCustomizer` under
  `@ConditionalOnClass(name = …)`) that marks the embedded JSP servlet replaceable, as a plain Tomcat's global
  `web.xml` does; one hand-over line says so.
* The servlet's literal `"/WEB-INF/pages"` keeps every JSP under `WEB-INF` at its web path (v2.1z-dg).

Checked by hand (not by `scripts/e2e.py`): the result's `jspsite-boot/target/jspsite.war`, started with
`java -jar` three times, answers `/` and `/index.html` with the index page and `/home.jsp`, `/order/list.jsp` with
200 and the marker `JSPSITE-PREVIEW` from the project's servlet; `/nothere.jsp` is the servlet's own 404.
