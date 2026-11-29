package com.example.stock.core;

/** A named list of the stock screens; defined in the jar module's own context file. */
public class StockCatalog {

    private String name = "";

    public String getName() {
        return name;
    }

    public void setName(String name) {
        this.name = name == null ? "" : name;
    }
}
