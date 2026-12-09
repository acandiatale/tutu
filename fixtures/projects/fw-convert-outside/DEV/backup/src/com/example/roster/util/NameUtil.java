package com.example.roster.util;

/** Backup copy of an older version, outside the folder the pom compiles: it must not reach the result. */
public final class NameUtil {

    private NameUtil() {
    }

    public static String display(String name) {
        return "OLD-BACKUP:" + name;
    }
}
