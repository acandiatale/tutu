package com.example.fw.service;

import java.util.ArrayList;
import java.util.List;

import javax.sql.DataSource;

/** The service loader that reads definitions from a table ({@code example.service.loader=db}). */
public class ExampleServiceDBLoader implements FwServiceLoader {

    private DataSource dataSource;
    private String rootPath = "service";

    @Override
    public String getSource() {
        return "db";
    }

    /** The stand-in reads no table: it returns no definition. */
    @Override
    public List<String> load() {
        return new ArrayList<>();
    }

    public DataSource getDataSource() {
        return dataSource;
    }

    public void setDataSource(DataSource dataSource) {
        this.dataSource = dataSource;
    }

    public String getRootPath() {
        return rootPath;
    }

    public void setRootPath(String rootPath) {
        this.rootPath = rootPath;
    }
}
