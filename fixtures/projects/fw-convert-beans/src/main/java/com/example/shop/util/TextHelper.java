package com.example.shop.util;

import org.apache.commons.lang3.StringUtils;

/** C3: helper on a third-party library declared in the as-is pom (commons-lang3). */
public final class TextHelper {
    private TextHelper() {
    }

    public static String label(String s) {
        return StringUtils.capitalize(StringUtils.defaultIfBlank(s, "none"));
    }
}
