package com.example.fw.cache;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/** An in-memory cache shared by the two cache manager classes of the stand-in. */
public abstract class AbstractFwCacheManager implements FwCacheManager {

    private final Map<String, Object> entries = new ConcurrentHashMap<>();
    private String configLocation = "";

    @Override
    public Object get(String key) {
        return entries.get(key);
    }

    @Override
    public void put(String key, Object value) {
        if (value == null) {
            entries.remove(key);
        } else {
            entries.put(key, value);
        }
    }

    @Override
    public void clear() {
        entries.clear();
    }

    public int getSize() {
        return entries.size();
    }

    /** A cache configuration file; the stand-in only keeps the name. */
    public String getConfigLocation() {
        return configLocation;
    }

    public void setConfigLocation(String configLocation) {
        this.configLocation = configLocation == null ? "" : configLocation;
    }
}
