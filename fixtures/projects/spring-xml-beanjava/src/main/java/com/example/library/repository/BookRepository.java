package com.example.library.repository;

import javax.sql.DataSource;

/** Reads books; configured in repositories.xml (constructor, setter, init method). */
public class BookRepository {

    private final DataSource dataSource;
    private String tableName = "";
    private boolean ready;

    public BookRepository(DataSource dataSource) {
        this.dataSource = dataSource;
    }

    public DataSource getDataSource() {
        return dataSource;
    }

    public void setTableName(String tableName) {
        this.tableName = tableName;
    }

    public String getTableName() {
        return tableName;
    }

    public void init() {
        ready = true;
    }

    public String getReady() {
        return String.valueOf(ready);
    }
}
