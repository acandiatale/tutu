package com.example.shop.support;

import java.util.concurrent.atomic.AtomicInteger;

/** B-lazy: lazy-init="true"; counts its instances. */
public class ReportBuilder {
    public static final AtomicInteger CREATED = new AtomicInteger();

    public ReportBuilder() {
        CREATED.incrementAndGet();
    }

    public String title() { return "report"; }
}
