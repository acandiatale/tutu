package com.example.desk.support;

/** Plain class, carried by the conversion. Bean counterStore, which the bean invoiceNumberer refers to. */
public class CounterStore {
    private long current;

    public void setStart(long start) {
        this.current = start - 1;
    }

    public synchronized long next() {
        return ++current;
    }
}
