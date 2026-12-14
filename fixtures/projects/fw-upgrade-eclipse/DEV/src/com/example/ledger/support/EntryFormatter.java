package com.example.ledger.support;

import com.example.fw.core.FwStrings;

/** Formats ledger entry numbers; configured in applicationContext.xml (constructor, setter, init method). */
public class EntryFormatter {

    private final String prefix;
    private int width = 6;
    private boolean ready;

    public EntryFormatter(String prefix) {
        this.prefix = prefix;
    }

    public void setWidth(int width) {
        this.width = width;
    }

    public String getWidth() {
        return String.valueOf(width);
    }

    public String getPrefix() {
        return prefix;
    }

    public void init() {
        ready = true;
    }

    public String getReady() {
        return String.valueOf(ready);
    }

    public String format(String entryNo) {
        String no = FwStrings.defaultIfBlank(entryNo, "0");
        StringBuilder sb = new StringBuilder(prefix);
        for (int i = no.length(); i < width; i++) {
            sb.append('0');
        }
        return sb.append(no).toString();
    }
}
