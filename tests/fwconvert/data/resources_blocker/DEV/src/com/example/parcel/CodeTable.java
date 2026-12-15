package com.example.parcel;
import java.io.InputStream; import java.util.Properties;
public class CodeTable {
  public CodeTable() throws Exception {
    for (String n : new String[]{"/codes.properties", "/rules/parcel-rules.xml", "/ehcache.xml", "/logback.xml", "/application.properties", "/bin/blob.dat"}) {
      try (InputStream in = CodeTable.class.getResourceAsStream(n)) { System.out.println("EXAMPLE-READ " + n + " " + (in == null ? "missing" : ("bytes=" + in.readAllBytes().length))); }
    }
  }
}
