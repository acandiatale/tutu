package com.example.claims.common;

import com.example.fw.core.FwStrings;

/** Formats claim numbers; a bean of the web application. */
public class ClaimsCodeFormatter {

    private String prefix = "";

    public String format(String claimNo) {
        return prefix + FwStrings.defaultIfBlank(claimNo, "0000");
    }

    public String getPrefix() {
        return prefix;
    }

    public void setPrefix(String prefix) {
        this.prefix = prefix == null ? "" : prefix;
    }
}
