package com.example.dup.tools;

import javax.servlet.http.HttpServletRequest;

/** Operations helper of a program that is built on its own: no aggregator lists its pom, its parent is APP/pom.xml. */
public class Tool {
    public String name(HttpServletRequest request) {
        return "tool " + request.getContextPath();
    }
}
