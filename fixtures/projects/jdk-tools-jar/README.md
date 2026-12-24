# jdk-tools-jar — the JDK's own `tools.jar` as a system-scope dependency (v2.1z-fi)

A plain Java project that uses the attach API (`com.sun.tools.attach`) and declares the JDK's `tools.jar` with
`<scope>system</scope>` and the fixed path of a developer PC (`D:/dev/jdk1.7.0_80/lib/tools.jar`). On Linux and macOS
that path is not absolute, so Maven refuses to read the pom; on Windows the file is missing.

As uploaded it builds nowhere but on that PC (`tests/fixtures` asserts the failure):

```bash
JAVA_HOME=<JDK 8> mvn -q -DskipTests package      # fails: 'dependencies.dependency.systemPath' ... must specify an absolute path
```

Migration: the intake removes the declaration before the first Maven call (flag `jdk-tools-jar-removed`, journal
`jdk_tools_jar`, one Handover line). JDK 21 has the classes in the module `jdk.attach`, so the code compiles unchanged.
Nobody is told to put `tools.jar` into Nexus. With `build.asis_java_home` set to a JDK 8 the as-is copy gets the
declaration back as `${java.home}/../lib/tools.jar`.
