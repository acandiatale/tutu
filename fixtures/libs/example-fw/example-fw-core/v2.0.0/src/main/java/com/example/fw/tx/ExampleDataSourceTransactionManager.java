package com.example.fw.tx;

import javax.sql.DataSource;

import org.springframework.jdbc.datasource.DataSourceTransactionManager;

/** The framework's transaction manager (needs spring-jdbc). Never auto-configured. */
public class ExampleDataSourceTransactionManager extends DataSourceTransactionManager {

    public ExampleDataSourceTransactionManager() {
        super();
    }

    public ExampleDataSourceTransactionManager(DataSource dataSource) {
        super(dataSource);
    }
}
