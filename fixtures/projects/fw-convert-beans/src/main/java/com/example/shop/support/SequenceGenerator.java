package com.example.shop.support;

import java.util.concurrent.atomic.AtomicLong;

/** B-factory: static factory-method; init-method / destroy-method. */
public class SequenceGenerator {
    public static volatile boolean stopped;
    private final String prefix;
    private final AtomicLong next = new AtomicLong();
    private boolean started;

    private SequenceGenerator(String prefix) {
        this.prefix = prefix;
    }

    public static SequenceGenerator create(String prefix) {
        return new SequenceGenerator(prefix);
    }

    public void start() {
        next.set(1000);
        started = true;
    }

    public void stop() {
        stopped = true;
    }

    public boolean isStarted() { return started; }

    public String nextId() {
        return prefix + next.getAndIncrement();
    }
}
