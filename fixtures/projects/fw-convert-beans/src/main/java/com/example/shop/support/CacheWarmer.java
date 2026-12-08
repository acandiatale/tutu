package com.example.shop.support;

import javax.annotation.PostConstruct;

/** C4: javax.annotation.PostConstruct (jakarta successor exists). XML bean cacheWarmer. */
public class CacheWarmer {
    private boolean warmed;

    public CacheWarmer() {
        CacheWarmerProbe.ready = true;
    }

    @PostConstruct
    public void warm() {
        warmed = true;
    }

    public boolean isWarmed() {
        return warmed;
    }
}
