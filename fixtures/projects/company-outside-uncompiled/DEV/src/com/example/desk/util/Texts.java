package com.example.desk.util;

public final class Texts {
    private Texts() { }

    public static String nvl(String value, String fallback) {
        return value == null || value.isEmpty() ? fallback : value;
    }
}
