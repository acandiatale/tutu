package com.example.stock.web;

import java.io.IOException;

import javax.servlet.Filter;
import javax.servlet.FilterChain;
import javax.servlet.FilterConfig;
import javax.servlet.ServletException;
import javax.servlet.ServletRequest;
import javax.servlet.ServletResponse;
import javax.servlet.http.HttpServletResponse;

/** Marks the answers of the page dispatcher only (web.xml maps it by servlet name). */
public class MvcTraceFilter implements Filter {

    public static final String HEADER = "X-Stock-Mvc";

    @Override
    public void init(FilterConfig filterConfig) throws ServletException {
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain)
            throws IOException, ServletException {
        if (response instanceof HttpServletResponse) {
            ((HttpServletResponse) response).setHeader(HEADER, "on");
        }
        chain.doFilter(request, response);
    }

    @Override
    public void destroy() {
    }
}
