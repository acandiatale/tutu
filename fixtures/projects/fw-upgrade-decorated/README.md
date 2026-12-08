# fw-upgrade-decorated fixture (framework project, the upgrade way, Tomcat safeguards)

`fw-upgrade-basic` (read its README first: the same pom, context, dispatchers, service and SQL files, JSP and
`sbmig.e2e.yml` apart from the names of the replay folder and the KB) plus two declarations in `web.xml`:

* the filter `pageDecorator` (`com.example.shop.web.PageDecoratorFilter`) on `*.mvc`: it lets the chain write the
  page into a buffer and writes the frame `<div class="shop-frame">SHOP-FRAME` + page + `</div>` to the real
  response AFTER the chain returned, as a page decorator does;
* the servlet `jspFront` (`com.example.shop.web.JspFrontServlet`) on `*.jsp`: a request a browser sends to a `.jsp`
  address gets the text `JSP-FRONT <path>`; a forward (a controller's view) goes on to the container's JSP servlet
  through `getNamedDispatcher("jsp")`.

As-is build, on JDK 8:

```bash
JAVA_HOME=/Users/acandiatale/Library/Java/JavaVirtualMachines/corretto-1.8.0_362/Contents/Home \
  mvn -q -DskipTests package
```

## What a correct run does (expected.json)

The run of `fw-upgrade-basic`; the registrations class registers four beans (the two project filters, the servlet,
the listener), and beside it the upgrade writes the two Tomcat safeguards of the ordinary flow
(`docs/INTERFACES.md` "v2.1z-di"): `KeepResponseOpenAfterForward` (web.xml registers filters and the result runs
the embedded Tomcat of Spring Boot 4), `JspServletMappingForProject` (a project servlet on `*.jsp`), and
`src/main/webapp/META-INF/context.xml` with `suspendWrappedResponseAfterForward="false"` for an external Tomcat 11.
The upgrade report has one item per file (`keep-open-written`, `context-xml-written`, `jsp-mapping-written`).

What it proves, by starting the result (`java -jar target/order-web.war`, checked by hand, not by
`scripts/e2e.py`): `/order/list.mvc` (the controller forwards to `/WEB-INF/jsp/order/list.jsp`) answers the JSTL
page inside the frame `SHOP-FRAME`, and `/any/page.jsp` answers `JSP-FRONT /any/page.jsp` from the project's
servlet. Without the two classes (the code before) the page answered `200` with `Content-Length: 0` and the
`.jsp` address was answered by the embedded JSP engine (`404`), never by the project's servlet.
