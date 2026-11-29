package com.example.fw.cache;

/** The default cache manager ({@code example.cache.type=ehcache}). */
public class ExampleEhCacheManager extends AbstractFwCacheManager {

    @Override
    public String getType() {
        return "ehcache";
    }
}
