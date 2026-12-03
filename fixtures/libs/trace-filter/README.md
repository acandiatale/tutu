# trace-filter — a filter library with no jakarta build

Stand-in for a filter library that a `web.xml` registers and that was only ever built on `javax.servlet`
(placeholder coordinates `com.example.tracefilter:trace-filter:1.0.0`, class `com.example.tracefilter.TraceFilter`).
Installed into the local repository by `fixtures/libs/install.sh` (JDK 8). No jakarta build exists under any
coordinates, so after the migration the generated `WebXmlRegistrations` bean of that filter cannot compile: sbmig
finds the library from the class on the failing line, its jakarta lookup finds nothing, and the bean is commented out
by the fix (a replayed answer); the report names the registration that is NOT registered in the result.
