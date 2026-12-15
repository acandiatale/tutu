package com.example.parcel.support;

import java.io.InputStream;
import javax.xml.parsers.DocumentBuilderFactory;
import org.w3c.dom.Document;

/** Own class: loads rules/parcel-rules.xml from the classpath by name. */
public class RuleBook {
    private int rules;

    public void init() throws Exception {
        try (InputStream in = RuleBook.class.getClassLoader().getResourceAsStream("rules/parcel-rules.xml")) {
            if (in == null) {
                System.out.println("EXAMPLE-RULES rules/parcel-rules.xml missing");
                return;
            }
            Document doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(in);
            rules = doc.getElementsByTagName("rule").getLength();
        }
        System.out.println("EXAMPLE-RULES loaded " + rules);
    }

    public int size() {
        return rules;
    }
}
