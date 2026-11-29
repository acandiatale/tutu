package com.example.fw.query;

import javax.sql.DataSource;

/** Keeps column metadata of the tables the queries read. */
public class ExampleColumnManager {

    private DataSource dataSource;

    public DataSource getDataSource() {
        return dataSource;
    }

    public void setDataSource(DataSource dataSource) {
        this.dataSource = dataSource;
    }
}
