# struts1-wired — Struts 1 run by web.xml, with no Struts code of the project: recognised, refused

A made-up order desk (`com.example.order`), a reactor of two WARs. `order-web/.../WEB-INF/web.xml` registers
Spring's `DispatcherServlet` and `org.apache.struts.action.ActionServlet` on `*.do`, whose `config` init-param names
two struts-config files under `WEB-INF/config/struts/` (two action mappings and one form bean each, all mapped to
`com.example.fw.web.ExampleAction` / `ExampleForm`, classes of a library the tree does not hold).
`order-api/.../WEB-INF/web.xml` registers only `DispatcherServlet`. No java file imports Struts 1, no JSP uses a Struts
tag library and no pom declares Struts: the only Struts 1 evidence is the `wiring` family.

Company decision: **a Struts 1 project is not converted**, also when its own code does not use Struts 1. The
registered `ActionServlet` serves the mapped requests, and Struts 1 has no Jakarta release, so those requests cannot
work after the migration. The intake check calls a tree a Struts 1 project when a `web.xml` registers the Struts 1
servlet AND the struts-config files that servlet reads hold at least one action mapping (v2.1z-ee), and stops before any Maven call
(`intake.struts1_policy: stop`, the default):

* flags `struts1-project` + `aborted`, exit **3**;
* journal `struts1_project` (families `wiring`; 0 action classes, 0 form classes, 0 of 1 JSPs with Struts tags,
  4 action mappings and 2 form beans in 2 struts-config files, 0 of 2 java files); no `effective_pom`, no analysis,
  no build, no LLM call;
* the abort reason is `intake.struts1_message`; the Handover's first line says that `web.xml` registers the servlet
  and the struts-config files it reads map 4 actions to it, though no code of the project uses Struts 1;
* nothing moved (no `order-desk-back`).

Without the `ActionServlet` registration, or with no action mapping, the same tree is only `struts1-traces`.
No replay file: the run stops at intake.

## Build as-is

```bash
JAVA_HOME=$(/usr/libexec/java_home -v 1.8) mvn -q -DskipTests package
```
