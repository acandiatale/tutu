package com.example.fw.cache;

/** The cache the service and query managers keep their parsed definitions in. */
public interface FwCacheManager {

    /** The kind of cache behind this manager: {@code ehcache} or {@code jcs}. */
    String getType();

    Object get(String key);

    void put(String key, Object value);

    void clear();
}
