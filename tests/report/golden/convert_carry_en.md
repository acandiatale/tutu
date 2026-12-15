### Own code carried over

Carried as written (no rewrite at carry time; later stages treat them like any other file of the result). `convert.carry_own: false` turns this off.

- Classes: 17, into `shopApp-boot` under `src/main/java`, in their original packages
- Libraries: 2, into the pom of `shopApp-boot`: `org.apache.commons:commons-lang3`, `org.apache.commons:commons-dbcp2`
- Spring bean files: 2 with 11 beans, on the classpath of `shopApp-boot`
- Imported by the application class (`@ImportResource`): `classpath:applicationContext.xml`; `spring.main.allow-bean-definition-overriding: true` is set as in a classic XML context
- Aliases written for removed beans: 1
- Properties files: 2

Values written in the carried bean definition and properties files, passwords included, are in the result as they were in the upload: handle the result like the upload.

- `class:not-scanned` (1): carried, but no carried component scan covers its package: it is not registered as a bean (file = its place in the result)
  - `com.example.shop.web.LegacyController` (file `shopApp-boot/src/main/java/com/example/shop/web/LegacyController.java`, ref `@Controller`)

A file a carried class reads from a folder that is not one of the project's classpath folders, or by a path on the server, was not carried and is in no list; it is in the original project.

Start-up was not tried. When a bean fails at start, the usual causes are a library missing from the result, a class that no longer exists on the target line, a value the application used to get from its server (JNDI, a system property, a file outside the project), and a carried class that takes (`@Autowired`, `@Qualifier`, `@Resource`) a bean listed below.

### Own code not carried over (25)

Grouped by `kind:why`; names only, never a value. The full list is `convert/carry.json` in the run directory.

- `class:uses-framework` (1): refers to a type of the old framework, so it does not compile in the result
  - `com.example.shop.util.MaskingService` (file `src/MaskingService.java`, ref `com.example.fw.core.FwStrings`)
- `class:refers-to-left` (1): refers to an own class that was left out (the closure)
  - `com.example.shop.web.FwAwareReporter` (file `src/FwAwareReporter.java`, ref `com.example.shop.util.MaskingService`)
- `class:duplicate` (1): another file declares the same fully qualified type; only the file named under ref was carried
  - `com.example.shop.domain.ProductVO` (file `backup/ProductVO.java`)
- `class:collision` (1): a generated file stands at the same path; the generated file was kept
  - `com.example.shop.shopApp.ShopAppApplication` (file `src/ShopAppApplication.java`)
- `class:unreadable` (1): the file could not be read, or no package and type could be found in it
  - `src/main/java/Broken.java`
- `bean:replaced` (1): the generated project provides this bean itself; removed from the copy; if the carried bean files still hold a bean whose class is the project's own datasource class (a routing datasource that picks one of several databases, for example), Spring Boot creates no datasource from `spring.datasource` and start-up stops with an error that names the bean `dataSource`: define the datasource that bean wrapped in the project by hand, or remove the wrapper bean when it wrapped only one
  - `dataSource` (class `org.apache.commons.dbcp2.BasicDataSource`, file `src/main/resources/applicationContext.xml`, ref `application.yml`)
- `bean:other-datasource` (1): a second datasource: the result keeps exactly one (with two, Spring Boot builds no transaction manager or MyBatis setup); removed, set a second connection up by hand
  - `batchDs` (class `org.apache.commons.dbcp2.BasicDataSource`, file `src/main/resources/applicationContext.xml`)
- `bean:web-layer` (1): web infrastructure (view resolver, handler mapping / adapter, multipart resolver); removed
  - `viewResolver` (class `org.springframework.web.servlet.view.InternalResourceViewResolver`, file `src/main/resources/applicationContext.xml`)
- `bean:framework-class` (1): its class, or a class one of its values names, belongs to the old framework; removed
  - `okResult` (class `com.example.fw.core.FwResult`, file `src/main/resources/applicationContext.xml`)
- `bean:class-left` (1): its class, or a class one of its values names, was left out; removed
  - `maskingService` (class `com.example.shop.util.MaskingService`, file `src/main/resources/applicationContext.xml`)
- `bean:refers-to-left` (1): refers to a bean that is not in the result (a removed definition, or a name that a left-out class appears to have registered by annotation); removed too
  - `fwAwareReporter` (class `com.example.shop.web.FwAwareReporter`, file `src/main/resources/applicationContext.xml`, ref `okResult`)
- `element:not-carried` (1): an element the copy does not keep (tx, aop, task, mvc, other namespaces); removed
  - `tx:annotation-driven` (file `src/main/resources/applicationContext.xml`)
- `context:web-layer` (1): a servlet's context or an MVC infrastructure file; not carried
  - `WebContent/WEB-INF/dispatcher-servlet.xml`
- `context:not-declared` (1): a Spring bean file no declared location reaches; not carried
  - `src/main/resources/old-context.xml`
- `context:unresolved` (1): a declared location that names no file here, or holds a pattern / `${…}` that cannot be resolved; not imported
  - `classpath*:conf/${env}/*.xml` (file `WebContent/WEB-INF/web.xml`)
- `context:unreadable` (1): the file could not be parsed; not carried
  - `src/main/resources/broken.xml`
- `context:collision` (1): a generated file stands at the target path; not carried
  - `WebContent/WEB-INF/applicationContext.xml`
- `library:framework` (1): an artifact of the old framework
  - `com.example.fw:example-fw-core` (file `pom.xml`)
- `library:container` (1): a container API (servlet, JSP, EL); the embedded server provides it
  - `javax.servlet:javax.servlet-api` (file `pom.xml`)
- `library:test` (1): scope test
  - `junit:junit` (file `pom.xml`)
- `library:system` (1): scope system (a file path)
  - `com.vendor:crypto` (file `pom.xml`)
- `library:unreadable` (1): the pom (or a jar of the project) could not be read
  - `sub/pom.xml`
- `library:collision` (1): a jar of the project whose name is already taken in the result's lib folder; not copied
  - `WebContent/WEB-INF/lib/crypto.jar` (ref `lib/crypto.jar`)
- `property:file-missing` (1): a bean file names this properties file and the tree does not hold it
  - `classpath:features.properties` (file `src/main/resources/applicationContext.xml`)
- `property:collision` (1): a generated file stands at the target path; not carried
  - `src/main/resources/application.properties`

