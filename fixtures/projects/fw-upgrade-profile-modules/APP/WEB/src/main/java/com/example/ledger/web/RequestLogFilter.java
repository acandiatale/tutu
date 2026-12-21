package com.example.ledger.web;

import java.io.IOException;

import javax.servlet.Filter;
import javax.servlet.FilterChain;
import javax.servlet.FilterConfig;
import javax.servlet.ServletException;
import javax.servlet.ServletRequest;
import javax.servlet.ServletResponse;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

/** Marks every page answer so that a request shows which filter chain served it. */
public class RequestLogFilter implements Filter {

    public static final String HEADER = "X-Ledger-Web";

    @Override
    public void init(FilterConfig filterConfig) throws ServletException {
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain)
            throws IOException, ServletException {
        if (request instanceof HttpServletRequest && response instanceof HttpServletResponse) {
            ((HttpServletResponse) response).setHeader(HEADER, ((HttpServletRequest) request).getServletPath());
        }
        chain.doFilter(request, response);
    }

    @Override
    public void destroy() {
    }
}
