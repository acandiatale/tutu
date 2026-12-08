package com.example.shop.support;

/** Records that the depends-on target was created before the dependent bean. */
public final class CacheWarmerProbe {
    public static volatile boolean ready;

    private CacheWarmerProbe() {
    }
}
