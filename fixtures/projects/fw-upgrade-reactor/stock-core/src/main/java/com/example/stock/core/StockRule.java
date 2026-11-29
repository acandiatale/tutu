package com.example.stock.core;

import com.example.fw.core.FwStrings;

/** Builds stock codes; configured in the web module's applicationContext.xml. */
public class StockRule {

    private String prefix = "";

    public String code(String item) {
        return prefix + FwStrings.defaultIfBlank(item, "NONE");
    }

    public String getPrefix() {
        return prefix;
    }

    public void setPrefix(String prefix) {
        this.prefix = prefix == null ? "" : prefix;
    }
}
