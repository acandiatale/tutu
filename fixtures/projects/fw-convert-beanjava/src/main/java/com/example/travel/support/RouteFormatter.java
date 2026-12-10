package com.example.travel.support;

/** Writes a route; bean routeFormatter of context-common.xml. */
public class RouteFormatter {

    private String separator = "-";

    public void setSeparator(String separator) {
        this.separator = separator;
    }

    public String getSeparator() {
        return separator;
    }

    public String route(String from, String to) {
        return from + separator + to;
    }
}
