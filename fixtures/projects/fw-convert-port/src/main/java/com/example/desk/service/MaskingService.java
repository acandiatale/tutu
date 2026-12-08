package com.example.desk.service;

import com.example.desk.support.GreetingFormatter;
import com.example.fw.core.FwStrings;

/** Uses the framework's string utility. Bean maskingService: property formatter (ref greetingFormatter), keep. */
public class MaskingService {
    private GreetingFormatter formatter;
    private int keep = 2;

    public void setFormatter(GreetingFormatter formatter) {
        this.formatter = formatter;
    }

    public void setKeep(int keep) {
        this.keep = keep;
    }

    public String mask(String text) {
        if (FwStrings.isBlank(text)) {
            return formatter.empty();
        }
        return formatter.wrap(FwStrings.mask(text.trim(), keep));
    }
}
