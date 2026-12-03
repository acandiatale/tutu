# servlet-forward-pages — a servlet that builds the path of its JSPs from `"/WEB-INF/pages"`

Plain servlet webapp on Java 8, packaging `war` (`com.example:pagesite`), no Spring. The pages do not live in the
webapp folder: `maven-war-plugin` copies `VIEWS/**/*.jsp` and `VIEWS/**/*.jspf` to `WEB-INF/pages` of the WAR
(`<webResources>` with `<targetPath>WEB-INF/pages</targetPath>`). `WEB-INF/web.xml` (4.0) maps the project's own
`PageServlet` to `*.page` and `/source/*` and names `index.html` as the welcome file:

* `/<name>.page` forwards to `BASE + "/" + name + ".jsp"` with `BASE = "/WEB-INF/pages"`;
* `/source/<path>` checks `getServletContext().getResource("/WEB-INF/pages" + path)` (404 when it is missing) and
  writes the text of the file read through `getResourceAsStream` (a static preview: the JSP is not compiled).

`VIEWS/home.jsp` and `VIEWS/order/list.jsp` include `/WEB-INF/pages/common/header.jspf` by its absolute path.
`src/main/webapp/WEB-INF/other/about.jsp` is a second JSP folder that nothing points into (it stays too). `index.html` links the
pages.

As-is build, on JDK 8:

```bash
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home \
  mvn -q -DskipTests package
```

What it proves:

* The company layout moves the JSPs of `WEB-INF/<folder>` to `WEB-INF/jsp/<folder>`; nobody rewrites the string in
  the servlet, so with the code before this fixture the migrated WAR builds, starts and answers 404 on `/home.page`
  and `/source/home.jsp`.
* Now no JSP under `WEB-INF` moves: the servlet's literal `"/WEB-INF/pages"` (ending right after the folder's name)
  and the JSPs' absolute include point into `pages`, and one reason keeps every JSP of the front module where the
  as-is WAR had it (a folder kept and a folder moved would break relative includes and view prefixes). The folder is
  judged by the JSPs' WEB paths, so the `<targetPath>` root counts although no directory `WEB-INF/pages` exists in
  the tree. The JSPs land at `pagesite-front/src/main/resources/META-INF/resources/WEB-INF/pages/…` and
  `…/WEB-INF/other/about.jsp`. One hand-over line says that the JSPs kept their web paths and names the files that
  point under `WEB-INF`.

Checked by hand (not by `scripts/e2e.py`): the result's `pagesite-boot/target/pagesite.war`, started with
`java -jar`, answers `GET /home.page` and `GET /order/list.page` with 200 and the included `PAGESITE-HEADER`,
`GET /source/home.jsp` with 200 and the JSP's text, `GET /` and `GET /index.html` with the index page.
