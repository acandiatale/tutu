package com.example.ledger.batch;

import com.example.fw.core.FwStrings;
import com.example.ledger.core.LedgerCodeFormatter;

/** The nightly closing batch: prints the entry numbers it would close (the scheduler starts it with java -jar). */
public final class LedgerBatchMain {

    private LedgerBatchMain() {
    }

    public static void main(String[] args) {
        LedgerCodeFormatter formatter = new LedgerCodeFormatter();
        formatter.setPrefix("LG-");
        String first = args.length > 0 ? args[0] : "";
        System.out.println("closing " + formatter.format(FwStrings.defaultIfBlank(first, "0001")));
    }
}
