package com.example.fw.cache;

/** The other cache manager ({@code example.cache.type=jcs}). */
public class ExampleJCSCacheManager extends AbstractFwCacheManager {

    @Override
    public String getType() {
        return "jcs";
    }
}
