package com.example.fw.service;

import java.util.ArrayList;
import java.util.List;

import com.example.fw.cache.FwCacheManager;

import org.springframework.beans.factory.InitializingBean;

/** Runs services by name; the definitions come from the service loader and are kept in the cache manager. */
public class ExampleServiceManagerImpl implements InitializingBean {

    private FwCacheManager cacheManager;
    private FwServiceLoader serviceLoader;
    private boolean preloading;
    private List<String> loaded = new ArrayList<>();

    @Override
    public void afterPropertiesSet() {
        if (preloading && serviceLoader != null) {
            loaded = serviceLoader.load();
            if (cacheManager != null) {
                cacheManager.put("services", loaded);
            }
        }
    }

    public FwCacheManager getCacheManager() {
        return cacheManager;
    }

    public void setCacheManager(FwCacheManager cacheManager) {
        this.cacheManager = cacheManager;
    }

    public FwServiceLoader getServiceLoader() {
        return serviceLoader;
    }

    public void setServiceLoader(FwServiceLoader serviceLoader) {
        this.serviceLoader = serviceLoader;
    }

    public boolean isPreloading() {
        return preloading;
    }

    public void setPreloading(boolean preloading) {
        this.preloading = preloading;
    }

    /** How many definitions were loaded at start (0 without preloading). */
    public int getLoadedCount() {
        return loaded.size();
    }
}
