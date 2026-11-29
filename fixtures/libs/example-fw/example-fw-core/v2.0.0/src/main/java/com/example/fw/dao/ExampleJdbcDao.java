package com.example.fw.dao;

import javax.sql.DataSource;

import com.example.fw.query.ExampleQueryManagerImpl;

/** The framework's DAO: runs the statements of the query manager on a datasource. Never auto-configured. */
public class ExampleJdbcDao {

    private DataSource dataSource;
    private ExampleQueryManagerImpl queryManager;

    public DataSource getDataSource() {
        return dataSource;
    }

    public void setDataSource(DataSource dataSource) {
        this.dataSource = dataSource;
    }

    public ExampleQueryManagerImpl getQueryManager() {
        return queryManager;
    }

    public void setQueryManager(ExampleQueryManagerImpl queryManager) {
        this.queryManager = queryManager;
    }
}
