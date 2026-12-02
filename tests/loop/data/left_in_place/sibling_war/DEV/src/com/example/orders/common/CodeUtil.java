package com.example.orders.common;

import javax.xml.bind.DatatypeConverter;

/** Uses javax.xml.bind (removed from the JDK in 11; here from the jaxb-api jar). */
public final class CodeUtil {
    private CodeUtil() {
    }

    public static String encode(String raw) {
        return DatatypeConverter.printBase64Binary(raw.getBytes());
    }
}
