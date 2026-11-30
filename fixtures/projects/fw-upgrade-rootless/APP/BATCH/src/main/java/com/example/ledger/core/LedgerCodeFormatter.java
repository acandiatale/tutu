package com.example.ledger.core;

import com.example.fw.core.FwStrings;

/** Formats ledger entry numbers; used by the nightly batch and, as a bean, by the web module. */
public class LedgerCodeFormatter {

    private String prefix = "";

    public String format(String entryNo) {
        return prefix + FwStrings.defaultIfBlank(entryNo, "0000");
    }

    public String getPrefix() {
        return prefix;
    }

    public void setPrefix(String prefix) {
        this.prefix = prefix == null ? "" : prefix;
    }
}
