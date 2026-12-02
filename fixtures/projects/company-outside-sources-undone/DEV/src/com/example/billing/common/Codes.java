package com.example.billing.common;

import javax.xml.bind.DatatypeConverter;

public final class Codes {
    private Codes() {
    }

    public static String encode(String raw) {
        return DatatypeConverter.printHexBinary(raw.getBytes());
    }
}
