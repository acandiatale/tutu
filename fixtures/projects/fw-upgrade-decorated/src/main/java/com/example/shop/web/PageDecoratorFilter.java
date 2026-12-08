package com.example.shop.web;

import java.io.CharArrayWriter;
import java.io.IOException;
import java.io.PrintWriter;

import javax.servlet.Filter;
import javax.servlet.FilterChain;
import javax.servlet.FilterConfig;
import javax.servlet.ServletException;
import javax.servlet.ServletRequest;
import javax.servlet.ServletResponse;
import javax.servlet.http.HttpServletResponse;
import javax.servlet.http.HttpServletResponseWrapper;

/**
 * Puts every page into the shop's frame, as a page decorator does: the page is written into a buffer, and the
 * frame with the page inside is written to the real response AFTER the chain returned.
 */
public class PageDecoratorFilter implements Filter {

    public static final String FRAME_START = "<div class=\"shop-frame\">SHOP-FRAME";
    public static final String FRAME_END = "</div>";

    @Override
    public void init(FilterConfig filterConfig) throws ServletException {
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain)
            throws IOException, ServletException {
        if (!(response instanceof HttpServletResponse)) {
            chain.doFilter(request, response);
            return;
        }
        final CharArrayWriter page = new CharArrayWriter();
        HttpServletResponseWrapper buffered = new HttpServletResponseWrapper((HttpServletResponse) response) {
            private final PrintWriter writer = new PrintWriter(page);

            @Override
            public PrintWriter getWriter() {
                return writer;
            }
        };
        chain.doFilter(request, buffered);
        buffered.getWriter().flush();
        PrintWriter out = response.getWriter();
        out.write(FRAME_START);
        out.write(page.toString());
        out.write(FRAME_END);
        out.flush();
    }

    @Override
    public void destroy() {
    }
}
