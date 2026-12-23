package com.example.shop.common.util;

public final class Strings {
    private Strings() { }

    public static String nvl(String value, String fallback) {
        return value == null || value.isEmpty() ? fallback : value;
    }
}
