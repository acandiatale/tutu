package com.example.monitor;

import org.apache.commons.lang3.StringUtils;

final class NameFormatter {

    private NameFormatter() {
    }

    static String format(String id, String name) {
        return id + " " + StringUtils.abbreviate(StringUtils.defaultString(name), 60);
    }
}
