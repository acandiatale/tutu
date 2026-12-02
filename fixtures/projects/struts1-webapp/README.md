# struts1-webapp — a small Struts 1 WAR: recognised, sized, refused

A made-up notice board on Struts 1.3.10 (`com.example.notice`): `NoticeListAction extends Action`,
`NoticeForm extends ActionForm`, `WEB-INF/struts-config.xml` (one form bean, one action mapping, message resources),
`web.xml` registering `org.apache.struts.action.ActionServlet` on `*.do`, `WEB-INF/jsp/list.jsp` with the Struts
`html:` / `bean:` tags, and a plain `index.jsp`. Dependencies: `struts-core` / `struts-taglib` 1.3.10,
`servlet-api` 2.5 and `jsp-api` 2.1 provided.

Company decision: **a Struts 1 project is not converted**. Struts 1 is compiled against `javax.servlet` and has no
Jakarta release, so a migrated build of it cannot be used. The run finds all three evidence families at intake —
`code` (the two classes import `org.apache.struts.action`, the JSP names `http://struts.apache.org/tags-html`),
`wiring` (`web.xml` registers `ActionServlet`, `struts-config.xml`) and `build` (the pom declares `struts-core` /
`struts-taglib`) — and stops before any Maven call (`intake.struts1_policy: stop`, the default):

* flags `struts1-project` + `aborted`, exit **3**, `SBMIG-RESULT … attn=aborted,struts1-project`;
* journal `struts1_project` (families, counts per family, up to 20 example paths, sizing: 1 action class, 1 form
  class, 1 of 2 JSPs with Struts tags, 1 action mapping and 1 form bean in 1 `struts-config` file, 2 of 2 java files);
  no `effective_pom`, no analysis, no build, no LLM call;
* the abort reason is `intake.struts1_message` ("Struts 1 프로젝트는 변환할 수 없습니다. Spring MVC로 전환한 뒤 신청
  부탁드립니다."), the Handover's first line names the evidence and the size, report section `## Struts 1 sizing` /
  `## Struts 1 규모`;
* nothing moved (no `notice-board-back`).

With `intake.struts1_policy: continue` the flag and the sizing stay and the run goes on (report only, not
recommended; the build then fails on the javax-only Struts API).

## Build as-is

```bash
JAVA_HOME=$(/usr/libexec/java_home -v 1.8) mvn -q -DskipTests package
```
