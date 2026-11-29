package com.example.fw.query;

import javax.sql.DataSource;

import com.example.fw.cache.FwCacheManager;

/** Finds SQL statements by key; the statements come from the query loader. */
public class ExampleQueryManagerImpl {

    private FwCacheManager cacheManager;
    private FwQueryLoader queryLoader;
    private DataSource dataSource;

    public FwCacheManager getCacheManager() {
        return cacheManager;
    }

    public void setCacheManager(FwCacheManager cacheManager) {
        this.cacheManager = cacheManager;
    }

    public FwQueryLoader getQueryLoader() {
        return queryLoader;
    }

    public void setQueryLoader(FwQueryLoader queryLoader) {
        this.queryLoader = queryLoader;
    }

    public DataSource getDataSource() {
        return dataSource;
    }

    public void setDataSource(DataSource dataSource) {
        this.dataSource = dataSource;
    }
}
