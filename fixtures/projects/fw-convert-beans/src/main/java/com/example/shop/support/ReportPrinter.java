package com.example.shop.support;

/** Refers only to MaskingService (same package, no import), which uses the old framework. */
public class ReportPrinter {
    private final MaskingService masking = new MaskingService();

    public String print(String line) {
        return String.valueOf(masking.mask(line));
    }
}
