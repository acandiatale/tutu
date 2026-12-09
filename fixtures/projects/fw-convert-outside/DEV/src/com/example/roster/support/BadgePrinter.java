package com.example.roster.support;

import com.example.fw.core.FwStrings;

/** Uses the framework's string utility: left by the carry, rewritten by the port step. Bean badgePrinter: keep. */
public class BadgePrinter {
    private int keep = 2;

    public void setKeep(int keep) {
        this.keep = keep;
    }

    public String badge(String name) {
        return "[" + FwStrings.mask(FwStrings.defaultIfBlank(name, "guest"), keep) + "]";
    }
}
