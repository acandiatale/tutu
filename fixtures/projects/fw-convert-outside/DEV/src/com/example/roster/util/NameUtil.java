package com.example.roster.util;

/** Plain utility: carried. The copy under DEV/backup/src is an older version that must lose. */
public final class NameUtil {

    private NameUtil() {
    }

    public static String display(String name) {
        if (name == null || name.trim().isEmpty()) {
            return "guest";
        }
        return name.trim();
    }
}
