package com.example.ledger.support;

/** The business day's clock; made by a static factory method in context-extra.xml. */
public final class LedgerClock {

    private final String zone;

    private LedgerClock(String zone) {
        this.zone = zone;
    }

    public static LedgerClock create(String zone) {
        return new LedgerClock(zone == null || zone.isEmpty() ? "UTC" : zone);
    }

    public String getZone() {
        return zone;
    }
}
