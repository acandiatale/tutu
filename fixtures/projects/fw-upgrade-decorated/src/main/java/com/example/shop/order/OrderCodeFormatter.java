package com.example.shop.order;

import com.example.fw.core.FwStrings;

/** Formats order numbers for the screens; configured in applicationContext.xml. */
public class OrderCodeFormatter {

    private String prefix = "";

    public String format(String orderNo) {
        return prefix + FwStrings.defaultIfBlank(orderNo, "0000");
    }

    public String getPrefix() {
        return prefix;
    }

    public void setPrefix(String prefix) {
        this.prefix = prefix == null ? "" : prefix;
    }
}
