package com.example.desk.support;

import com.example.fw.core.FwStrings;

/** Uses the framework's string utility. Bean invoiceNumberer: property prefix, counter (ref counterStore). */
public class InvoiceNumberer {
    private String prefix = "INV";
    private CounterStore counter;

    public void setPrefix(String prefix) {
        this.prefix = prefix;
    }

    public void setCounter(CounterStore counter) {
        this.counter = counter;
    }

    public String next() {
        String p = FwStrings.defaultIfBlank(prefix, "INV");
        return p + "-" + String.format("%08d", counter.next());
    }
}
