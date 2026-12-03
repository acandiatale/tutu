package com.example.tracefilter;

import java.io.IOException;

import javax.servlet.Filter;
import javax.servlet.FilterChain;
import javax.servlet.FilterConfig;
import javax.servlet.ServletException;
import javax.servlet.ServletRequest;
import javax.servlet.ServletResponse;
import javax.servlet.http.HttpServletResponse;

/** Adds an X-Trace header to every response (javax.servlet only). */
public class TraceFilter implements Filter {

    @Override
    public void init(FilterConfig config) {
    }

    @Override
    public void doFilter(ServletRequest req, ServletResponse resp, FilterChain chain) throws IOException, ServletException {
        if (resp instanceof HttpServletResponse) {
            ((HttpServletResponse) resp).setHeader("X-Trace", "on");
        }
        chain.doFilter(req, resp);
    }

    @Override
    public void destroy() {
    }
}
