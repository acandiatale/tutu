package com.example.parcel.support;

import java.io.InputStream;
import java.util.Properties;

/** Own class: reads codes.properties from the classpath by itself (no Spring placeholder). */
public class CodeTable {
    private final Properties codes = new Properties();

    public void init() throws Exception {
        try (InputStream in = CodeTable.class.getResourceAsStream("/codes.properties")) {
            if (in == null) {
                System.out.println("EXAMPLE-CODES codes.properties missing");
                return;
            }
            codes.load(in);
        }
        System.out.println("EXAMPLE-CODES loaded " + codes.size());
    }

    public String name(String code) {
        return codes.getProperty("code." + code);
    }
}
