package com.example.ledger.dao;

import javax.sql.DataSource;

/** The project's own DAO; configured in applicationContext.xml with the pool ledgerDataSource. */
public class LedgerDao {

    private DataSource dataSource;
    private String tableName = "";

    public void setDataSource(DataSource dataSource) {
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
}
