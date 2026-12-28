"""The hand-over lines the restructure writes for a servlet / Spring / JSP project have Korean (sbmig/report/i18n.py).

`real_lines` runs the real restructure on legacy Spring MVC trees (company layout); `LINES` holds one realistic line
per remaining shape, written the way the code writes it (restructurer.py, legacy_apply.py, webxml_registrations.py,
source_encoding.py, scope_restore.py). Both are fed to tests/report/test_report_i18n.py, which checks that every
pattern matches one of them, that the Korean keeps the captured values and that it reads as polite Korean."""
from __future__ import annotations

from pathlib import Path

from sbmig.core.config import Config
from sbmig.report.i18n import tr_line
from sbmig.restructure.webxml_registrations import dispatcher_mapping_followup

# ---------------------------------------------------------------- the five lines seen in the company-eclipse-war guide
JSP_JASPER = ("JSPs under shop-front/src/main/resources/META-INF/resources/WEB-INF/jsp require tomcat-embed-jasper and "
              "may need relocation to src/main/resources/META-INF/resources to be served from an executable jar")
IMPORT_RESOURCE = ("XML bean configs imported via @ImportResource (classpath:legacy-config/context-root.xml, "
                   "classpath:legacy-config/action-servlet.xml) — the contexts web.xml declared; 1 file(s) they <import> "
                   "were copied next to them — verify bean overlaps with Spring Boot auto-configuration")
BEAN_RULES = ("Spring Boot refuses duplicate bean names and circular references that the as-is Spring context accepted; "
              "sbmig set spring.main.allow-bean-definition-overriding=true and spring.main.allow-circular-references=true "
              "in shop-boot/src/main/resources/application.properties so the merged context starts as before. Duplicate "
              "bean ids across the imported XML: messageSource: legacy-config/context-root.xml, "
              "legacy-config/action-servlet.xml. Remove the lines once they are resolved")
DISPATCHER = dispatcher_mapping_followup("action", ["*.do"])
WEB_XML_AT = ("web.xml at shop-back/src/main/webapp/WEB-INF/web.xml is not read by the embedded Tomcat; its declarations "
              "are provided by Spring Boot (DispatcherServlet, CharacterEncodingFilter, ContextLoaderListener: the XML "
              "contexts are imported into one Boot context) or listed in the other follow-ups")
# the line the restructure writes when it replaces a javax-era JSTL (journal jstl_superseded)
JSTL = ("javax-era JSTL replaced in `shop-back/pom.xml`: `javax.servlet:jstl`, `taglibs:standard` by "
        "`jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api` and `org.glassfish.web:jakarta.servlet.jsp.jstl`")
JSTL_LEFT = ("javax-era JSTL left in `shop-back/pom.xml`: `javax.servlet:jstl` (the parent chain does not manage the "
             "version of the Jakarta JSTL: replace it by hand)")
# the company layout's EAR and batch modules (finding 3 of the review)
EAR_WAR = ("EAR APP/EAR deployed tally-web at context root /tally: run tally-boot as an executable WAR (java -jar, embedded "
           "Tomcat) with server.servlet.context-path=/tally, or deploy it as tally.war on an external Tomcat")
EAR_JAR = ("EAR APP/EAR deployed portalWEB at context root /portalWEB (the maven-ear-plugin default): set "
           "server.servlet.context-path=/portalWEB for portal-boot (embedded Tomcat) so the URLs stay the same")
BATCH = ("module APP/BATCH had main class com.example.tally.batch.NightlyJob (a standalone batch?): merged into "
         "tally-back — run it from the boot WAR's classpath or keep it as its own module")
SUMMARY = ("web.xml (6.0) → WebXmlRegistrations: 0 servlet(s), 1 filter(s), 0 listener(s), 0 error page(s); skipped: "
           "DispatcherServlet (Spring Boot registers its own DispatcherServlet on /), ContextLoaderListener (Spring Boot "
           "creates the application context)")

LINES = [
    JSP_JASPER, IMPORT_RESOURCE, BEAN_RULES, DISPATCHER, WEB_XML_AT, JSTL, JSTL_LEFT, EAR_WAR, EAR_JAR, BATCH, SUMMARY,
    ("module APP/TOOLS had main classes com.example.A, com.example.B (a standalone batch?): merged into tally-back — run "
     "it from the boot jar's classpath or keep it as its own module"),
    ("EAR module APP/EAR also packaged the web module com.example:legacy-web:1.0, which is not part of this project: not "
     "carried — deploy it separately (it is no dependency of any generated module)"),
    ("WAR module APP/ADMIN kept as-is (still packaged as a WAR, not a dependency of tally-boot); embedded deployment needs "
     "conversion (move its web layer to a jar module or convert it to the boot-jar)"),
    ("WAR overlay com.acme:shop-common-web:1.0 (shop-back/pom.xml) not carried: shop-boot is an executable jar "
     "(layout.jsp_boot_packaging: jar) — copy the overlay's web content into shop-front or set "
     "layout.jsp_boot_packaging: war"),
    ("WAR overlay com.acme:shop-common-web:1.0 must be resolvable from the configured repositories: install it into the "
     "company Nexus (build.settings_file mirror) — it is not on Maven Central"),
    ("module ../COMMON (APP/pom.xml) lives outside the project root and was not merged into tally-back: migrate it "
     "separately and install it into Nexus, or move it into the project — dependencies on it now resolve from the "
     "repository"),
    ("application.properties, logback.xml exist in both tally-boot (kept) and tally-back (merged modules): the boot-jar "
     "copy wins at runtime and the comp-jar settings are not read — merge them into the boot-jar file"),
    ("Spring Cloud is used but neither the parent chain nor the project manages "
     "org.springframework.cloud:spring-cloud-dependencies, and knowledge/config/spring_cloud_bom.yml pairs no train with "
     "Spring Boot 4.1.0: import the matching train in pom.xml"),
    ("XML bean configs imported via @ImportResource (classpath:applicationContext.xml) — verify bean overlaps with "
     "Spring Boot auto-configuration"),
    ("Spring Cloud BOM import org.springframework.cloud:spring-cloud-dependencies:2025.1.5 removed from "
     "shop-back/pom.xml: the parent com.example.corp:base-parent:4.0.0 manages Spring Cloud; property "
     "spring-cloud.version removed (only that import used it)"),
    ("Spring Cloud BOM import org.springframework.cloud:spring-cloud-dependencies:2025.1.5 removed from "
     "shop-back/pom.xml: the parent com.example.corp:base-parent:4.0.0 manages Spring Cloud"),
    ("Spring Cloud BOM import org.springframework.cloud:spring-cloud-dependencies:2025.1.5 removed from pom.xml, but "
     "the train of the parent com.example.corp:base-parent:4.0.0 can still be overridden by shop-back/pom.xml: "
     "spring-cloud.version (profile old-train): remove that definition"),
    ("the Spring Cloud train of the parent com.example.corp:base-parent:4.0.0 can be overridden by pom.xml: "
     "spring-cloud.version (profile old-train): the migration does not edit profiles; remove that definition"),
    ("the Spring Cloud BOM import in profile cloud of pom.xml keeps the train 2025.1.5, while 2026.0.0 is the train "
     "for this run's Spring Boot there: the migration does not edit profiles; align it before that profile is used"),
    ("the Spring Cloud train 2025.1.5 in shop-back/pom.xml was not made for Spring Boot 4.3.0, and "
     "knowledge/config/spring_cloud_bom.yml knows no released train for it: check the Spring Cloud compatibility "
     "before the first start"),
    ("the parent chain manages Spring Boot 5.0.0 (com.example.corp:base-parent:4.0.0) while the recipes of this sbmig "
     "migrate to Spring Boot 4: the result mixes the two; raise the parent to Spring Boot 4 (or update sbmig) before "
     "the result is used"),
    ("Spring Boot refuses duplicate bean names and circular references that the as-is Spring context accepted "
     "(layout.legacy_context.allow_bean_overriding / allow_circular_references: false) — set "
     "spring.main.allow-bean-definition-overriding / allow-circular-references if the start fails; duplicate bean ids "
     "across the imported XML: dataSource: legacy-config/a.xml, legacy-config/b.xml"),
    dispatcher_mapping_followup("app", ["/app/*"]),
    dispatcher_mapping_followup("api", ["/api"]),
    dispatcher_mapping_followup("both", ["*.do", "/svc/*"]),
    ("web.xml at shop-boot/src/main/resources/asis-webinf/web.xml is kept for reference only (not packaged as the WAR's "
     "WEB-INF/web.xml); its servlets / filters / listeners / error pages are registered by the generated "
     "com.acme.shop.WebXmlRegistrations — verify the mappings"),
    ("web.xml at shop-back/src/main/webapp/WEB-INF/web.xml is not read by the embedded Tomcat — register its servlets / "
     "filters / listeners as beans (layout.web_xml_registrations: followup); its @WebServlet / @WebFilter / "
     "@WebListener classes are registered by @ServletComponentScan on the generated Application"),
    ("web.xml (3.1) → WebXmlRegistrations: 1 servlet(s), 2 filter(s), 1 listener(s), 1 error page(s); skipped: "
     "DispatcherServlet (Spring Boot registers its own DispatcherServlet on /)"),
    # no as-is version recorded for this web.xml: the line names none
    "web.xml → WebXmlRegistrations: 0 servlet(s), 1 filter(s), 0 listener(s), 0 error page(s)",
    ("web.xml filter encodingFilter (org.springframework.web.filter.CharacterEncodingFilter) not registered in "
     "WebXmlRegistrations: Spring Boot's HttpEncodingAutoConfiguration registers its own CharacterEncodingFilter "
     "(spring.servlet.encoding.*) (property: spring.servlet.encoding.charset / spring.servlet.encoding.force; "
     "layout.legacy_context.filter_properties: false)"),
    ("web.xml servlet action (org.springframework.web.servlet.DispatcherServlet) not registered in WebXmlRegistrations: "
     "Spring Boot registers its own DispatcherServlet on / (property: spring.mvc.servlet.path (a path prefix such as "
     "/app; a *.do suffix mapping has no property))"),
    ("web.xml filter oemiv (org.springframework.orm.jpa.support.OpenEntityManagerInViewFilter) not registered: the "
     "project uses no JPA, and Spring Boot's open-in-view support exists only with spring-boot-starter-data-jpa (module "
     "spring-boot-jpa) — add it or drop the filter"),
    ("jsp-file servlet hello → /WEB-INF/jsp/hello.jsp (/hello.do): map it in a controller or link to the JSP "
     "directly"),
    ("web.xml servlet upload <multipart-config> is dropped with the servlet Spring Boot replaces — set "
     "spring.servlet.multipart.* (Boot's default is 1MB per file)"),
    "web.xml servlet legacy: class 'com.acme.web.Bad-Name' is not a valid Java class name — register it by hand",
    "web.xml filter trim: class 'com..Trim' is not a valid Java class name — register it by hand",
    ("`com.example.team:lib-auth` has the artifactId of the in-house artifact `com.example:lib-auth` under another group "
     "id and was left as declared: only 1 of its 4 classes are in the in-house jar — if it is the same library, declare "
     "`com.example:lib-auth` instead"),
    ("2 @WebServlet / @WebFilter / @WebListener class(es) not registered: Plain, Old — the default package cannot be "
     "scanned; move them below com.acme.shop or register them as beans"),
    ("1 @WebServlet / @WebFilter / @WebListener class(es) not registered: org.beta.C — the same package holds a servlet "
     "or filter annotated without a URL pattern, which a scan would map to /*; move them below com.acme.shop or "
     "register them as beans"),
    "web.xml listener 'com.acme.1Listener' is not a valid Java class name — register it by hand",
    ("web.xml filter audit is mapped to servlet action, which Spring Boot replaces (its DispatcherServlet is named "
     "dispatcherServlet) — check the filter mapping"),
    ("web.xml error-page 499 → /WEB-INF/jsp/error/499.jsp: status not generated (unknown to HttpStatus.valueOf) — "
     "register it in an ErrorPageRegistrar"),
    "web.xml error-page 'com..BadException' → /error.jsp: not a valid class name — register it by hand",
    ("web.xml <jsp-config> (1 jsp-property-group(s): page-encoding UTF-8) is not applied — the embedded Tomcat reads no "
     "web.xml; put the page encoding / include / taglib directives into the JSPs"),
    ("web.xml context-param spring.profiles.active=prod is written to shop-boot/src/main/resources/application.properties "
     "(spring.profiles.active=prod); the as-is servers may have set it per environment — override it with "
     "SPRING_PROFILES_ACTIVE / -Dspring.profiles.active=… at start"),
    ("META-INF/context.xml (shop-back/src/main/webapp/META-INF/context.xml) is Tomcat configuration and is not read by "
     "the embedded Tomcat (java -jar) — its <Resource> / <Environment> entries are listed under 'Properties to set'"),
    ("Spring Boot does not register Tomcat's default servlet; sbmig set server.servlet.register-default-servlet=true for "
     "<mvc:default-servlet-handler/> in legacy-config/action-servlet.xml"),
    ("<mvc:default-servlet-handler/> in legacy-config/action-servlet.xml needs Tomcat's default servlet, which Spring "
     "Boot does not register: set server.servlet.register-default-servlet=true "
     "(layout.legacy_context.default_servlet: false)"),
    ("JNDI DataSource dataSource (legacy-config/include/context-ds.xml) has no JNDI in embedded Tomcat: remove the bean "
     "and set spring.datasource.* (see application.properties; spring-boot-starter-jdbc present: no — add it to "
     "shop-boot, spring.datasource.* binds only with spring-boot-jdbc)"),
    ("JNDI DataSource ds (legacy-config/context-ds.xml) has no JNDI in embedded Tomcat: remove the bean and set "
     "spring.datasource.* (see application.properties; spring-boot-starter-jdbc present: yes)"),
    ("CommonsMultipartResolver bean(s) multipartResolver removed from the legacy-config copies — Spring 6 deleted the "
     "class; Spring Boot's multipart support replaces it with spring.servlet.multipart.max-request-size=5MB, "
     "spring.servlet.multipart.max-file-size=5MB"),
    ("CommonsMultipartResolver bean(s) removed from the legacy-config copies (Spring 6 deleted the class); Spring Boot's "
     "multipart defaults apply (1MB per file, 10MB per request) — set spring.servlet.multipart.* to the as-is limits"),
    ("legacy-config/action-servlet.xml: bean multipartResolver is a "
     "org.springframework.web.multipart.commons.CommonsMultipartResolver — Spring 6 deleted the class, startup fails: "
     "remove the bean and set spring.servlet.multipart.max-file-size / max-request-size "
     "(layout.legacy_context.multipart_resolver: false)"),
    ("com.acme.shop.config.WebConfig creates a CommonsMultipartResolver — Spring 6 deleted the class: delete the bean "
     "(Spring Boot registers StandardServletMultipartResolver) and move its limits to "
     "spring.servlet.multipart.max-file-size / max-request-size / file-size-threshold in the boot "
     "application.properties (Boot's default is 1MB per file)"),
    ('<mvc:resources mapping="/resources/**" location="/resources/"> (legacy-config/action-servlet.xml) names web-root '
     "files that are now in shop-front/src/main/resources/static/resources/ — add classpath:/static/resources/ to its "
     "location"),
    ("property locations under /WEB-INF are not on the Spring Boot classpath: legacy-config/context-root.xml: "
     "/WEB-INF/config/app.properties — use classpath:asis-webinf/… (layout.legacy_context.rewrite_webinf_locations: "
     "false)"),
    ("shop-back/src/main/java/com/acme/shop/config/AppConfig.java: @PropertySource reads /WEB-INF/config/app.properties; "
     "the file now lives at classpath:asis-webinf/config/app.properties in shop-boot — use that location (an embedded "
     "container has no ServletContext while property sources load)"),
    ("legacy-config/context-security.xml configure Spring Security in XML; the recipes migrate only Java configuration "
     '— check it against Spring Security 7 at the first start (intercept-url patterns with ** in the middle, '
     'access="ROLE_X" expressions, versioned spring-security-*.xsd, CSRF on by default)'),
    ("com.acme.shop.WebInit is a WebApplicationInitializer: java -jar never calls it — move its filters / servlets / "
     "multipart settings to WebXmlRegistrations (or @Bean registrations); on an external Tomcat it would run next to the "
     "generated SpringBootServletInitializer and create a second context, so delete it after porting"),
    ("com.acme.shop.config.MvcConfig carries @EnableWebMvc (or extends WebMvcConfigurationSupport): Spring Boot's MVC "
     "auto-configuration is off, so spring.mvc.* (no spring.mvc.view.* was written), the front module's "
     "classpath:/static files and the index.html welcome page are ignored — point its own view resolver / resource "
     "handlers at the moved locations (JSPs under /WEB-INF/jsp/ in shop-front, static files at classpath:/static/), or "
     "remove @EnableWebMvc"),
    ("view prefix /WEB-INF/views/ (shop-back/src/main/java/com/acme/shop/config/MvcConfig.java) maps to /WEB-INF/jsp/views/ "
     "after the JSP move: change it in that class — an InternalResourceViewResolver bean replaces Spring Boot's own view "
     "resolver, so spring.mvc.view.prefix does not apply to it"),
    ("view prefix /views/ (legacy-config/action-servlet.xml) maps to /WEB-INF/jsp/views/ after the JSP move: "
     "spring.mvc.view.prefix is set to it — update the as-is InternalResourceViewResolver bean if it is loaded (an XML "
     "/ Java resolver bean replaces Spring Boot's own view resolver)"),
    ("no InternalResourceViewResolver prefix / suffix found in the as-is configuration: set spring.mvc.view.prefix "
     "(JSPs are under /WEB-INF/jsp/ in shop-front) and spring.mvc.view.suffix=.jsp in "
     "shop-boot/src/main/resources/application.properties"),
    ("JSPs are in the front jar (shop-front/src/main/resources/META-INF/resources/WEB-INF/jsp) but shop-boot is an "
     "executable jar: Spring Boot does not serve JSPs from an executable jar — set layout.jsp_boot_packaging: war or "
     "replace the JSPs"),
    ("3 static web file(s) under a <resource> directory inside the web root stay classpath resources in shop-back "
     "(src/main/webapp/res/a.css, src/main/webapp/res/b.css, src/main/webapp/res/c.png); the as-is WAR also served them "
     "as web content — copy them into shop-front/src/main/resources/static if pages link them "
     "(layout.front_copy_resource_dirs: true does it)"),
    ("2 web file(s) not moved to shop-front: the target path was already taken (static/index.html, static/css/a.css) — "
     "merge them by hand"),
    ("web content not referenced by any pom left in place: DEV/ (1 JSP, 2 other files) — serve it as before (web server) "
     "or move it into shop-front"),
    ("boot module shop-boot packaged as an executable WAR (java -jar runs the embedded Tomcat; an external Tomcat works "
     "too): the WAR overlay(s) com.acme:shop-common-web:1.0 carry web content"),
    "WAR packaging converted to executable jar (shop-boot)",
    ("shop-boot is a WAR but com.acme.shop.Application does not extend SpringBootServletInitializer — needed only when "
     "the WAR is deployed to an external Tomcat (java -jar does not need it): extend it and override "
     "configure(SpringApplicationBuilder)"),
    ("no web evidence: batch-boot gets spring-boot-starter, not spring-boot-starter-webmvc — the converted application "
     "starts no embedded Tomcat (a CLI / batch Spring application); add the web starter only if it serves HTTP"),
    ("no web evidence (no web.xml, spring-webmvc, servlet-api, @Controller or JSP), yet batch-boot gets "
     "spring-boot-starter-webmvc (layout.legacy_context.web_starter_by_evidence: false) — the converted application "
     "starts an embedded Tomcat"),
    ("XML under src/test (src/test/resources/spring/context-test.xml) is imported into the Boot context too "
     "(layout.legacy_context.exclude_test_xml: false) — test-only beans now start with the application"),
    ("every XML bean config is imported into the one Boot context (layout.legacy_context.entry_xml_only: false) — XML "
     "the as-is web.xml never loaded (other environments, tools, tests) now creates beans too"),
    ("<import resource=`include/context-ds.xml`> in `legacy-config/context-root.xml` resolves to no file at the place "
     "web.xml declared its context: left as it is — provide that file next to the copy"),
    ("legacy-config/context-root.xml: classpath:config/${env}/app.properties chose its file by ${env}, which Spring Boot "
     "does not set; only config/prod/app.properties is packaged, so the copy reads classpath*:config/*/app.properties — "
     "for several environments use application-<profile>.properties and spring.profiles.active"),
    ("legacy-config/context-root.xml: classpath:config/${env}/app.properties chooses its file by ${env}; set env (-D…, "
     "environment, or shop-boot/src/main/resources/application.properties) — 2 packaged files match "
     "(config/dev/app.properties, config/prod/app.properties), loading them all would mix the environments; the Spring "
     "Boot convention is application-<profile>.properties + spring.profiles.active"),
    ("legacy-config/context-root.xml: classpath:${mode}.properties chooses its file by ${mode}; set mode (-D…, "
     "environment, or shop-boot/src/main/resources/application.properties) — no packaged file matches; the Spring Boot "
     "convention is application-<profile>.properties + spring.profiles.active"),
    ("existing main class(es) com.acme.shop.tool.Export kept in comp-jar; they are not invoked by the generated Spring "
     "Boot Application"),
    ("@SpringBootTest tests moved to shop-boot (2); test helpers they reference from comp-jar's src/test are wired "
     "through a comp test-jar dependency when detected, test resources outside the boot resource globs stay in comp-jar"),
    "JSP javax references not renamed (layout.jsp_jakarta_rename: false): 12 files",
    ("boot_pom: no boot module found (no module pom with spring-boot-maven-plugin or a @SpringBootApplication class) — "
     "every module got the comp parent"),
    ("shop-back/pom.xml: the sources mix MS949 and UTF-8 files ({'MS949': 12, 'UTF-8': 3}) — convert one side; sbmig "
     "wrote no project.build.sourceEncoding"),
    ("shop-back/pom.xml: the sources are MS949 but the parent com.acme:shop-parent:1.0 sets "
     "project.build.sourceEncoding=UTF-8 — set it to MS949 in shop-back/pom.xml; sbmig keeps the parent's value"),
    ("shop-back/pom.xml: the sources are MS949 but no project.build.sourceEncoding says so "
     "(layout.legacy_context.write_source_encoding: false) — set it to MS949"),
    ("shop-back/pom.xml: the sources are MS949 but maven-compiler-plugin <encoding> (shop-back/pom.xml) says UTF-8 — set "
     "it to MS949"),
    ("shop-back/pom.xml: jakarta.servlet:jakarta.servlet-api is compile although the as-is declaration was provided "
     "(layout.legacy_context.restore_asis_scopes: false) — the container provides it"),
    ("system-scoped dependency com.vendor:crypto (${basedir}/lib/crypto.jar) points outside the project or cannot be "
     "resolved; declaration kept — install the jar into Nexus (mvn install:install-file -Dfile=<jar> -DgroupId=com.vendor "
     "-DartifactId=crypto -Dversion=1.0 -Dpackaging=jar) and use a normal dependency"),
    ("system-scoped jar `crypto.jar` (com.vendor:crypto, systemPath ${basedir}/WebContent/WEB-INF/lib/crypto.jar) is "
     "missing from the project; declaration kept — install it into Nexus (mvn install:install-file -Dfile=crypto.jar "
     "-DgroupId=com.vendor -DartifactId=crypto -Dversion=1.0 -Dpackaging=jar) and use a normal dependency"),
    ("system-scoped jar `crypto.jar` (com.vendor:crypto) should be installed into Nexus (mvn install:install-file "
     "-Dfile=shop-back/lib/crypto.jar -DgroupId=com.vendor -DartifactId=crypto -Dversion=1.0 -Dpackaging=jar) and "
     "declared as a normal dependency"),
    ("merge conflicts: 2 file(s) existed in more than one module with different content; the copy from the first module "
     "in <modules> order was kept, the others are saved under out/run-1/merge-conflicts/ — review: "
     "src/main/resources/app.properties, src/main/resources/log4j.properties"),
    ("declare a version for com.vendor:report in shop-back/pom.xml or manage it in the parent — the as-is build did not "
     "resolve one"),
    ("confirm com.vendor:report 2.4.1 in shop-back/pom.xml: the as-is build did not resolve a version, so sbmig took the "
     "newest release the repository has"),
    # a project servlet mapped to *.jsp (restructurer.jsp_mapping_followup; the real lines are asserted in
    # tests/restructure/test_jsp_mapping.py)
    ("web.xml maps the servlet `preview` to `*.jsp`; Spring Boot's embedded Tomcat holds that pattern for its own JSP "
     "servlet and would silently ignore the project's mapping: sbmig added `com.example.JspServletMappingForProject` so "
     "that the project's servlet answers `*.jsp` as on Tomcat (the embedded JSP engine then compiles no page reached "
     "through that pattern, forwards included, as on the as-is server)"),
    ("web.xml maps the servlets `preview`, `raw` to `*.jsp`, `*.jspx`; Spring Boot's embedded Tomcat holds those "
     "patterns for its own JSP servlet and would silently ignore the project's mapping: sbmig added "
     "`com.example.JspServletMappingForProject` so that the project's servlets answer `*.jsp`, `*.jspx` as on Tomcat "
     "(the embedded JSP engine then compiles no page reached through those patterns, forwards included, as on the "
     "as-is server)"),
    ("web.xml maps the servlets `a`, `b` to `*.jsp`, `*.jspx`, but no class was added to let the project's servlets "
     "take those patterns from the embedded server's own JSP servlet (the embedded server is not Tomcat): under java -jar the "
     "project's mapping is ignored and the JSP servlet answers these addresses; mark the embedded JSP servlet replaceable "
     "(Tomcat: `setOverridable(true)` on the context's `jsp` wrapper) or deploy the WAR to an external Tomcat"),
    ("web.xml maps the servlet `a` to `*.jsp`, but no class was added to let the project's servlet take that pattern "
     "from the embedded server's own JSP servlet (the class names JspServletMappingForProject and "
     "SbmigJspServletMappingForProject are both taken in com.example): under java -jar the project's mapping is ignored "
     "and the JSP servlet answers these addresses; mark the embedded JSP servlet replaceable (Tomcat: "
     "`setOverridable(true)` on the context's `jsp` wrapper) or deploy the WAR to an external Tomcat"),
    # the JSPs under WEB-INF kept where they were (the exact strings are asserted from the real restructure in
    # tests/restructure/test_webinf_refs.py)
    ("3 JSP(s) under /WEB-INF/ keep the web paths they had in shop-front and were not moved to /WEB-INF/jsp/: the "
     "project's own code points into `/WEB-INF/pages` (`src/main/java/com/example/PageServlet.java`, "
     "`src/main/webapp/WEB-INF/pages/home.jsp`)"),
    ("7 JSP(s) under /WEB-INF/ keep the web paths they had in shop-front and were not moved to /WEB-INF/jsp/: the "
     "library configuration files `src/main/webapp/WEB-INF/decorators.xml`, `src/main/webapp/WEB-INF/tiles.xml` name "
     "a path there; the project's own code points into `/WEB-INF/main.jsp`, `/WEB-INF/views` (`a/A.java`, `a/B.java`, "
     "`src/main/webapp/WEB-INF/web.xml` and 2 more); the project's code builds a path under /WEB-INF/ at run time "
     "(`src/main/java/com/example/Paths.java`)"),
    # the framework conversion's LLM rewrite of the classes left for using the framework (sbmig/loop/convert.py)
    ("framework conversion: 3 class(es) that used the framework were rewritten by the LLM and 2 more were brought into "
     "shopApp-boot; the application was not started: check each class listed under \"Classes rewritten from the "
     "framework\""),
    ("framework conversion: the tree could not be put back to commit 0a1b2c3d4e5f after the LLM rewrite of the "
     "framework classes was rolled back; no build confirmed the delivered tree: compare it with that commit"),
    ("framework conversion: 1 class(es) that used the framework were rewritten by the LLM and brought into "
     "shopApp-boot; the application was not started: check each class listed under \"Classes rewritten from the "
     "framework\""),
    ("framework conversion: the record of the LLM rewrite of the framework classes is incomplete (it could not be "
     "written in full); the rewritten classes are in commit 0a1b2c3d4e5f: check them against that commit"),
]


def real_lines(root: Path, cfg: Config) -> list[str]:
    """The hand-over lines the real restructure writes for legacy Spring MVC trees on the company layout."""
    from sbmig.analyze.analyzer import analyze_project
    from sbmig.restructure import Restructurer
    from tests.restructure import test_v21x_legacy_context as lc
    from tests.restructure.helpers import make_ws
    from tests.restructure.test_restructurer import servlet_files
    c = cfg.model_copy(deep=True)
    L = c.layout
    L.module_dir, L.boot_module, L.comp_module, L.front_module = "", "{name}-boot", "{name}-back", "{name}-front"
    L.boot_as_is = "in-place"
    more = lc.files(**{
        "src/main/resources/log4j.properties": "log4j.rootLogger=INFO\n",
        "src/main/webapp/WEB-INF/web.xml": lc.WEB_XML.format(
            filters="", extra="    <jsp-config><jsp-property-group><url-pattern>*.jsp</url-pattern>"
            "<page-encoding>UTF-8</page-encoding></jsp-property-group></jsp-config>\n")})
    out: list[str] = []
    for name, tree in (("legacy", lc.files()), ("legacy-more", more), ("servlet", servlet_files())):
        ws = make_ws(root / name, tree, name)
        res = Restructurer(commit=False).apply(ws, analyze_project(ws, c), c, mode="layout")
        assert res.ok, res.error
        out += res.manual_followups
    # the javax JSTL lines of _drop_javax_jstl, from the trees of tests/restructure/test_javax_jstl_replaced.py:
    # without parent-chain facts the declaration is left (tests/conftest gives none), with them it is replaced
    from contextlib import nullcontext
    from unittest import mock

    from sbmig.build import parent_chain
    from sbmig.core.jstl import JAKARTA_JSTL
    from tests.restructure import test_javax_jstl_replaced as jr
    jc = jr._roles(c.model_copy(deep=True))
    jc.layout.comp_artifact_suffix = "-back"
    facts = parent_chain.ParentChainFacts(roots=["com.company.platform:base-parent:4.0.0"],
                                          managed={JAKARTA_JSTL[0]: "3.0.2", JAKARTA_JSTL[1]: "3.0.1"},
                                          properties={}, sources=["t"], poms=1, reaches_boot_bom=True)
    for name, patched in (("jstl-left", False), ("jstl-replaced", True)):
        ws = make_ws(root / name, jr._with_javax_jstl(jr._jsp_files(), profile=True), "jsp")
        with mock.patch.object(parent_chain, "load_parent_chain_facts", lambda cfg: facts) if patched else nullcontext():
            res = Restructurer(commit=False).apply(ws, jr._jsp_profile(ws), jc, mode="layout")
        assert res.ok, res.error
        want = "javax-era JSTL replaced in " if patched else "javax-era JSTL left in "
        assert any(x.startswith(want) for x in res.manual_followups), res.manual_followups
        out += [x for x in res.manual_followups if x not in out]
    return out


def lines(root: Path, cfg: Config) -> list[str]:
    """Every line of this module (also fed to tests/report/test_report_i18n.py)."""
    return [*LINES, *real_lines(root, cfg)]


def test_every_real_restructure_line_of_a_legacy_spring_mvc_tree_reads_in_korean(tmp_path, cfg):
    untranslated = [x for x in real_lines(tmp_path, cfg) if tr_line("ko", x) == x]
    assert not untranslated, untranslated


def test_every_written_line_reads_in_korean():
    untranslated = [x for x in LINES if tr_line("ko", x) == x]
    assert not untranslated, untranslated
    assert all(tr_line("en", x) == x for x in LINES)


def test_the_five_lines_of_the_company_guide_read_in_korean():
    assert tr_line("ko", JSP_JASPER) == (
        "shop-front/src/main/resources/META-INF/resources/WEB-INF/jsp 아래의 JSP를 보여 주려면 tomcat-embed-jasper가 "
        "필요합니다. 실행 jar로 서비스하려면 JSP를 src/main/resources/META-INF/resources 아래로 옮겨야 할 수 있습니다.")
    assert tr_line("ko", IMPORT_RESOURCE) == (
        "XML 빈 설정을 @ImportResource로 가져왔습니다(classpath:legacy-config/context-root.xml, "
        "classpath:legacy-config/action-servlet.xml). web.xml이 선언한 컨텍스트입니다. 이 파일들이 <import>로 읽는 파일 "
        "1개도 옆에 복사했습니다. Spring Boot 자동 설정과 겹치는 빈이 없는지 확인해 주세요.")
    assert tr_line("ko", BEAN_RULES) == (
        "Spring Boot는 기존 Spring 컨텍스트가 허용하던 같은 이름의 빈과 순환 참조를 기본으로 거부합니다. 합친 컨텍스트가 "
        "전처럼 시작되도록 sbmig가 shop-boot/src/main/resources/application.properties에 다음 설정을 넣었습니다: "
        "spring.main.allow-bean-definition-overriding=true, spring.main.allow-circular-references=true. "
        "가져온 XML 사이에 id가 같은 빈: messageSource: legacy-config/context-root.xml, legacy-config/action-servlet.xml. "
        "문제를 정리한 뒤에는 이 설정 줄을 지워 주세요.")
    assert tr_line("ko", DISPATCHER) == (
        "web.xml의 DispatcherServlet(action)은 *.do에 매핑되어 있었습니다. Spring Boot의 DispatcherServlet은 /에 매핑되어 "
        "이 요청도 그대로 받습니다. .do 확장자로 끝나는 요청 매핑은 그대로 동작합니다. .do 확장자 없이 적은 매핑은 접미사 "
        "패턴 매칭으로 동작하던 것인데 Spring 6부터 이 기능이 없어졌으니 매핑에 .do 확장자를 붙여 주세요. spring.mvc.servlet.path에는 경로 "
        "앞부분만 설정할 수 있고 접미사는 설정할 수 없습니다.")
    assert tr_line("ko", WEB_XML_AT) == (
        "shop-back/src/main/webapp/WEB-INF/web.xml 파일은 내장 Tomcat이 읽지 않습니다. 이 파일의 선언은 Spring Boot가 "
        "대신하거나(DispatcherServlet, CharacterEncodingFilter, ContextLoaderListener: XML 컨텍스트는 하나의 Boot "
        "컨텍스트로 가져왔습니다) 이 목록의 다른 항목에 적었습니다.")


def test_jstl_lines_read_in_korean():
    assert tr_line("ko", JSTL) == (
        "`shop-back/pom.xml` 파일에서 javax 시절 JSTL(`javax.servlet:jstl`, `taglibs:standard`)을 Jakarta JSTL"
        "(`jakarta.servlet.jsp.jstl:jakarta.servlet.jsp.jstl-api`, `org.glassfish.web:jakarta.servlet.jsp.jstl`)로 "
        "바꿨습니다.")
    assert tr_line("ko", JSTL_LEFT) == (
        "`shop-back/pom.xml` 파일의 javax 시절 JSTL(`javax.servlet:jstl`)은 그대로 두었습니다. 부모 pom 체인이 Jakarta "
        "JSTL의 버전을 관리하지 않으니 직접 바꿔 주세요.")


def test_company_layout_ear_and_batch_lines_read_in_korean():
    assert tr_line("ko", EAR_WAR) == (
        "EAR 모듈(APP/EAR)은 웹 모듈(tally-web)을 context root /tally 경로에 배포했습니다. tally-boot 모듈을 실행 가능한 "
        "WAR로 실행한다면(java -jar, 내장 Tomcat) server.servlet.context-path=/tally 설정을 넣고, 외부 Tomcat에 배포한다면 "
        "파일 이름을 tally.war로 바꿔 배포해 주세요.")
    assert tr_line("ko", EAR_JAR) == (
        "EAR 모듈(APP/EAR)은 웹 모듈(portalWEB)을 context root /portalWEB 경로에 배포했습니다(maven-ear-plugin 기본값). "
        "URL이 바뀌지 않도록 portal-boot 모듈(내장 Tomcat)에 server.servlet.context-path=/portalWEB 설정을 넣어 주세요.")
    assert tr_line("ko", BATCH) == (
        "APP/BATCH 모듈에 main 클래스(com.example.tally.batch.NightlyJob)가 있었습니다(따로 실행하는 배치일 수 있습니다). "
        "이 모듈은 tally-back 모듈에 합쳤으니, boot WAR의 클래스패스로 실행하거나 별도 모듈로 남겨 주세요.")


def test_skipped_reasons_of_the_web_xml_summary_read_in_korean():
    assert tr_line("ko", SUMMARY) == (
        "web.xml(6.0)의 등록을 WebXmlRegistrations 클래스로 옮겼습니다: 서블릿 0개, 필터 1개, 리스너 0개, 오류 페이지 0개. "
        "옮기지 않은 항목: DispatcherServlet (Spring Boot가 자체 DispatcherServlet을 /에 등록합니다), ContextLoaderListener "
        "(Spring Boot가 애플리케이션 컨텍스트를 만듭니다).")


def test_every_rule_reason_has_korean():
    import yaml

    from sbmig.report.i18n import _WEB_RULE_REASON_KO
    rules = yaml.safe_load((Path(__file__).resolve().parents[2] / "knowledge/config/web_xml_rules.yml").read_text())
    reasons = {r["reason"] for r in rules["skip"] if r.get("reason")}
    assert reasons <= set(_WEB_RULE_REASON_KO), reasons - set(_WEB_RULE_REASON_KO)


def test_dispatcher_prefix_and_no_rule_shapes():
    prefix = tr_line("ko", dispatcher_mapping_followup("app", ["/app/*"]))
    assert ("경로 앞부분 /app/*에 맞춰 boot 모듈의 application.properties에 spring.mvc.servlet.path=/app 값을 설정하거나"
            in prefix)
    plain = tr_line("ko", dispatcher_mapping_followup("api", ["/api"]))
    assert plain.endswith("spring.mvc.servlet.path를 설정하거나 요청 매핑을 고쳐 주세요.")
    both = tr_line("ko", dispatcher_mapping_followup("both", ["*.do", "/svc/*"]))
    assert ".do 확장자를 붙여 주세요" in both and "spring.mvc.servlet.path=/svc 값을" in both


def test_values_stay_verbatim_and_no_english_frame_is_left():
    for x in LINES:
        ko = tr_line("ko", x)
        for frame in (" — verify", "Spring Boot refuses", "is not read by", "was mapped to", "require tomcat",
                      "set it to", "register it by hand", "not registered"):
            assert frame not in ko, (x, ko)


def test_the_real_jstl_lines_of_the_restructure_read_in_korean(tmp_path, cfg):
    """The lines `_drop_javax_jstl` writes, not a typed copy: each one matches the JSTL pattern."""
    real = [x for x in real_lines(tmp_path, cfg) if x.startswith("javax-era JSTL ")]
    assert real
    for x in real:
        ko = tr_line("ko", x)
        assert "javax 시절 JSTL(" in ko and ko != x, (x, ko)


def test_web_xml_registration_line_reads_with_and_without_the_as_is_version():
    base = "WebXmlRegistrations: 0 servlet(s), 1 filter(s), 0 listener(s), 0 error page(s)"
    tail = "의 등록을 WebXmlRegistrations 클래스로 옮겼습니다: 서블릿 0개, 필터 1개, 리스너 0개, 오류 페이지 0개."
    assert tr_line("ko", f"web.xml (3.1) → {base}") == "web.xml(3.1)" + tail
    assert tr_line("ko", f"web.xml → {base}") == "web.xml" + tail
